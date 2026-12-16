# SPDX-License-Identifier: GPL-3.0-or-later
"""Local API for games (the Minecraft AI control mod), on http://127.0.0.1:11450.

Zero setup: a user service starts it at login, and it also writes bridge.json in Local AI's
folder. The game declares its actions, sends what it sees, gets actions back and reports
points (rewards). Every step is logged under training/<game>/ and turned into short
"lessons" (which actions led to winning or losing points) that go into later prompts, so the
AI gets better the more it plays or watches.

  GET  /v1/status                                   -> {api, ready, model, reason}
  POST /v1/session {game, mode: play|watch, goal, actions:[{name, description, params}]}
                                                    -> {session}
  POST /v1/act     {session, observation}           -> {actions:[{name, args}], thought}
  POST /v1/observe {session, observation, actions, actor}  -> {}   (watch and learn)
  POST /v1/reward  {session, points, event}         -> {score}
  POST /v1/end     {session}                        -> {}
"""

import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import block, config, hardware, ollama, paths

PORT = int(os.environ.get("MCOS_LOCAL_AI_BRIDGE_PORT", "11450"))
API = 1
HISTORY = 6          # recent steps the model sees
MAX_LESSONS = 12


def training_dir(game):
    return os.path.join(paths.root(), "training", re.sub(r"[^a-z0-9_-]", "_", game.lower()))


class Lessons:
    """Points per (action, event): what tends to win or lose points in a game."""

    def __init__(self, game):
        self.path = os.path.join(training_dir(game), "lessons.json")
        try:
            with open(self.path) as f:
                self.table = json.load(f)
        except (OSError, ValueError):
            self.table = {}

    def add(self, actions, points, event):
        for a in actions or [{"name": "(nothing)"}]:
            key = f"{a.get('name', '?')}|{event or 'points'}"
            row = self.table.setdefault(key, [0.0, 0])
            row[0] += points
            row[1] += 1

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.table, f)
        os.replace(tmp, self.path)

    def text(self):
        rows = sorted(self.table.items(), key=lambda kv: -abs(kv[1][0]))[:MAX_LESSONS]
        lines = []
        for key, (pts, n) in rows:
            action, event = key.split("|", 1)
            sign = "gained" if pts > 0 else "lost"
            lines.append(f"- after '{action}': {event} ({sign} {abs(pts):g} points over {n} times)")
        return "\n".join(lines)


class Session:
    def __init__(self, body):
        self.id = uuid.uuid4().hex[:12]
        self.game = str(body.get("game") or "game")
        self.mode = "watch" if body.get("mode") == "watch" else "play"
        self.goal = str(body.get("goal") or "")
        self.actions = [a for a in body.get("actions") or [] if isinstance(a, dict) and a.get("name")]
        self.names = {a["name"] for a in self.actions}
        self.names_ordered = list(dict.fromkeys(a["name"] for a in self.actions))
        self.trainer = None
        self.score = 0.0
        self.steps = []                 # recent (observation, actions)
        self.last_actions = []
        self.lessons = Lessons(self.game)
        self.lock = threading.Lock()
        os.makedirs(training_dir(self.game), exist_ok=True)
        self.log = os.path.join(training_dir(self.game), time.strftime("%Y-%m-%d") + ".jsonl")

    def write(self, entry):
        entry = {"t": round(time.time(), 3), "session": self.id, "mode": self.mode, **entry}
        with open(self.log, "a") as f:
            f.write(json.dumps(entry) + "\n")

    def record(self, observation, actions, actor):
        with self.lock:
            self.steps = (self.steps + [(observation, actions)])[-HISTORY:]
            self.last_actions = actions
            self.write({"actor": actor, "observation": observation, "actions": actions})

    def reward(self, points, event):
        with self.lock:
            self.score += points
            self.lessons.add(self.last_actions, points, event)
            self.lessons.save()
            self.write({"reward": points, "event": event, "after": self.last_actions})
            return self.score

    def prompt(self, observation):
        actions = "\n".join(f"- {a['name']}: {a.get('description', '')}"
                            + (f" args: {json.dumps(a['params'])}" if a.get("params") else "")
                            for a in self.actions)
        system = (f"You are playing {self.game}. You control a player by choosing actions. "
                  "You earn and lose points for what happens; get as many points as you can.\n"
                  + (f"Goal: {self.goal}\n" if self.goal else "")
                  + f"Actions you can use:\n{actions}\n"
                  "Answer only with JSON: {\"thought\": \"a few words\", \"actions\": "
                  "[{\"name\": ..., \"args\": {...}}]} using 1 to 3 actions.")
        lessons = self.lessons.text()
        if lessons:
            system += ("\nWhat you learned from earlier play (including watching others; "
                       "repeat what gained points, avoid what lost points):\n" + lessons)
        history = "\n".join(f"Saw: {json.dumps(o)[:600]}\nDid: {json.dumps(a)}"
                            for o, a in self.steps[-HISTORY:])
        user = ((f"Recent steps:\n{history}\n\n" if history else "")
                + f"Score so far: {self.score:g}\nNow you see: {json.dumps(observation)[:2000]}")
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]


SCHEMA = {"type": "object", "required": ["actions"], "properties": {
    "thought": {"type": "string"},
    "actions": {"type": "array", "items": {"type": "object", "required": ["name"], "properties": {
        "name": {"type": "string"}, "args": {"type": "object"}}}}}}


def parse_actions(message, names):
    text = message.get("content") or ""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    acts = []
    for a in data.get("actions") or []:
        if isinstance(a, dict) and a.get("name") in names:
            args = a.get("args") if isinstance(a.get("args"), dict) else {}
            acts.append({"name": a["name"], "args": args})
    return acts[:3], str(data.get("thought") or "")[:200]


BRAIN_LABEL = "Minecraft brain (learns from points)"


class Bridge:
    def __init__(self, chat=ollama.chat, start=ollama.start):
        self.sessions = {}
        self.chat, self.start = chat, start
        self.brains = {}          # brain file -> brain.Brain shared by the sessions using it
        self.lock = threading.Lock()

    def model(self):
        p = config.game_profile() or {}
        if p.get("engine") == "brain":
            return "brain", BRAIN_LABEL
        return p.get("ollama_name"), p.get("model_label") or p.get("ollama_name")

    def uses_brain(self):
        return self.model()[0] == "brain"

    def trainer(self, s, features):
        """The session's learner, made when its first features arrive."""
        from . import brain
        if s.trainer is not None:
            return s.trainer
        with self.lock:
            path = brain.brain_path(training_dir(s.game).rsplit(os.sep, 1)[-1])
            active = any(x.trainer is not None and x.trainer.path == path
                         for x in self.sessions.values())
            b = self.brains.get(path) if active else None
            if b is None:
                b = None
                if os.path.exists(path):
                    try:
                        b = brain.Brain.load(path)
                    except brain.BadBrain:
                        b = None
                n = len(features)
                if b is not None and b.n_in != n:
                    # the game now sends different numbers: keep the old brain, start a new one
                    os.replace(path, path.replace(".npz", f"-old-{int(time.time())}.npz"))
                    b = None
                if b is None:
                    b = brain.Brain(n, s.names_ordered,
                                    brain.hidden_for(hardware.meminfo()[0] or 8 << 30))
                self.brains[path] = b
            s.trainer = brain.Trainer(b, s.names_ordered, path)
            return s.trainer

    def status(self):
        name, label = self.model()
        if block.blocked():
            return {"api": API, "ready": False, "model": None,
                    "reason": "Local AI was removed from this computer."}
        if not name:
            return {"api": API, "ready": False, "model": None,
                    "reason": "Open Local AI and let it pick a model first."}
        return {"api": API, "ready": True, "model": label, "reason": ""}

    def handle(self, path, body):
        if path == "/v1/status":
            return 200, self.status()
        if path == "/v1/session":
            s = Session(body)
            self.sessions[s.id] = s
            return 200, {"session": s.id}
        s = self.sessions.get(str(body.get("session")))
        if s is None:
            return 404, {"error": "unknown session"}
        if path in ("/v1/act", "/v1/observe") and self.uses_brain() and s.names:
            obs = body.get("observation")
            feats = obs.get("features") if isinstance(obs, dict) else None
            if not isinstance(feats, list) or not feats:
                return 400, {"error": "The Minecraft brain needs observation.features "
                                      "(a list of numbers)."}
            try:
                tr = self.trainer(s, feats)
                if path == "/v1/act":
                    name = tr.act(feats)
                    acts = [{"name": name, "args": {}}]
                    s.record(obs, acts, "ai")
                    return 200, {"actions": acts, "thought": ""}
                for a in body.get("actions") or []:
                    if isinstance(a, dict) and a.get("name"):
                        tr.observe(feats, a["name"])
                s.record(obs, [a for a in body.get("actions") or [] if isinstance(a, dict)],
                         str(body.get("actor") or "human"))
                return 200, {}
            except ValueError as e:
                return 400, {"error": str(e)}
        if path == "/v1/act":
            st = self.status()
            if not st["ready"]:
                return 503, {"error": st["reason"]}
            name, _ = self.model()
            if time.time() - getattr(self, "_touched", 0) > 3600:
                self._touched = time.time()
                config.touch_model(name)
            try:
                self.start()
                msg = self.chat(name, s.prompt(body.get("observation")), fmt=SCHEMA,
                                ctx=8192, timeout=120)
            except ollama.OllamaError as e:
                return 503, {"error": str(e)}
            acts, thought = parse_actions(msg, s.names)
            s.record(body.get("observation"), acts, "ai")
            return 200, {"actions": acts, "thought": thought}
        if path == "/v1/observe":
            acts = [a for a in body.get("actions") or [] if isinstance(a, dict)]
            s.record(body.get("observation"), acts, str(body.get("actor") or "human"))
            return 200, {}
        if path == "/v1/reward":
            try:
                points = float(body.get("points", 0))
            except (TypeError, ValueError):
                return 400, {"error": "points must be a number"}
            if s.trainer is not None:
                s.trainer.reward(points)
            return 200, {"score": s.reward(points, str(body.get("event") or ""))}
        if path == "/v1/end":
            if s.trainer is not None:
                s.trainer.flush()
            self.sessions.pop(s.id, None)
            return 200, {}
        return 404, {"error": "unknown path"}


def make_handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, data):
            raw = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._send(*bridge.handle(self.path.split("?")[0], {}))

        def do_POST(self):
            # browsers can't be used to drive the game from a web page
            if self.headers.get("Origin"):
                return self._send(403, {"error": "not for web pages"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "send a JSON object"})
            self._send(*bridge.handle(self.path.split("?")[0], body))

        def log_message(self, *a):
            pass

    return Handler


def write_discovery(port):
    os.makedirs(paths.root(), exist_ok=True)
    with open(os.path.join(paths.root(), "bridge.json"), "w") as f:
        json.dump({"port": port, "api": API, "url": f"http://127.0.0.1:{port}"}, f)


def serve(port=PORT):
    if block.blocked():
        return 0
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(Bridge()))
    except OSError as e:
        print(f"Can't listen on port {port}: {e}")
        return 1
    write_discovery(port)
    from . import diagnostics
    threading.Thread(target=diagnostics.watch, daemon=True).start()   # off until turned on
    print(f"Local AI bridge on http://127.0.0.1:{port}", flush=True)
    httpd.serve_forever()
