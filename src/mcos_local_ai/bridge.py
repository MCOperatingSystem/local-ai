# SPDX-License-Identifier: GPL-3.0-or-later
"""Local API for games (the Minecraft AI control mod), on http://127.0.0.1:11450.

Zero setup: a user service starts it at login, and it also writes bridge.json in Local AI's
folder. The game declares its actions, sends what it sees, gets actions back and reports
points (rewards). Every step is logged under training/<game>/ and turned into short
"lessons" (which actions led to winning or losing points) that go into later prompts, so the
AI gets better the more it plays or watches.

  GET  /v1/status                                   -> {api, ready, model, reason}
  POST /v1/session {game, mode: play|watch, goal, actions:[{name, description, params}],
                    chat: true if the AI may write in the game chat}
                                                    -> {session}
  POST /v1/act     {session, observation}           -> {actions:[{name, args}], thought,
                                                        skill, say}
  POST /v1/observe {session, observation, actions, actor}  -> {}   (watch and learn)
  POST /v1/reward  {session, points, event}         -> {score}
  POST /v1/end     {session}                        -> {}

The Minecraft AI (node setup, modes, start/stop) lives in Local AI itself: the game mod only
links keyboard, mouse and what the game shows, over POST /v2/link (see mc_link.py).
"""

import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import block, config, mc_link, mc_team, ollama, paths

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
        self.can_talk = bool(body.get("chat"))
        self.brain = body.get("engine") == "brain"     # the Minecraft AI: always the brain
        self.trainer = None             # the playing bot's learner (Minecraft brain)
        self.skill = "general"          # the bot playing now (the leader picks it)
        self.wanted = None              # the bot the leader picked, taken at the next step
        self.reports = {"general": mc_team.Report()}
        self.leader = None
        self.score = 0.0
        self.steps = []                 # recent (observation, actions)
        self.last_actions = []
        self.lessons = Lessons(self.game)
        self.lock = threading.Lock()
        os.makedirs(training_dir(self.game), exist_ok=True)
        self.log = os.path.join(training_dir(self.game), time.strftime("%Y-%m-%d") + ".jsonl")

    def switch(self, bot):
        """Called by the leader (its own thread): the game step takes it over."""
        self.wanted = bot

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
    def __init__(self, chat=ollama.chat, start=ollama.start, leader_opts=None):
        self.sessions = {}
        self.chat, self.start = chat, start
        self.bots = mc_team.Cache()   # loaded bots, shared by the sessions using them
        self.leader_opts = leader_opts or {}
        self.lock = threading.Lock()
        self.hub = mc_link.Hub(self)

    def model(self):
        p = config.game_profile() or {}
        if p.get("engine") == "brain":
            return "brain", BRAIN_LABEL
        return p.get("ollama_name"), p.get("model_label") or p.get("ollama_name")

    def uses_brain(self):
        return self.model()[0] == "brain"

    def trainer(self, s, features):
        """The playing bot's learner. Bots are loaded from the disk only when they play."""
        from . import brain
        bot = s.wanted
        if bot and bot != s.skill:
            if s.trainer is not None:
                s.trainer.flush()          # saves what the old bot learned
                s.trainer = None
            s.skill = bot
            s.reports.pop(bot, None)
            s.reports[bot] = mc_team.Report()
            while len(s.reports) > 4:
                s.reports.pop(next(iter(s.reports)))
            s.write({"bot": bot, "reason": s.leader.reason if s.leader else ""})
        s.wanted = None
        if s.trainer is not None:
            return s.trainer
        path = mc_team.bot_file(brain.brain_path(training_dir(s.game).rsplit(os.sep, 1)[-1]),
                                s.skill)
        in_use = [x.trainer.path for x in list(self.sessions.values()) if x.trainer is not None]
        b = self.bots.get(path, len(features), s.names_ordered, in_use)
        s.trainer = brain.Trainer(b, s.names_ordered, path)
        return s.trainer

    def leader(self, s):
        """The session's leader (Qwen), when it is wanted and can run."""
        from . import brain
        if self.chat is None or not brain.leader_on():
            return None
        if s.leader is None or s.leader.stopped and not s.leader.status:
            s.leader = mc_team.Leader(s, self.chat, self.start, can_talk=s.can_talk,
                                      **self.leader_opts)
        return s.leader

    def write_team(self, s, l):
        """What the window shows: which bot plays and what the leader is up to."""
        now = time.time()
        if now - getattr(s, "_team_at", 0) < 1:
            return
        s._team_at = now
        try:
            with open(os.path.join(training_dir(s.game), "team.json"), "w") as f:
                json.dump({"t": now, "bot": s.skill, "reason": l.reason if l else "",
                           "leader": (l.model if l else None),
                           "status": (l.status if l else "")}, f)
        except OSError:
            pass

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
        if path == "/v2/link":
            return self.hub.packet(body)
        if path == "/v1/session":
            s = Session(body)
            self.sessions[s.id] = s
            return 200, {"session": s.id}
        s = self.sessions.get(str(body.get("session")))
        if s is None:
            return 404, {"error": "unknown session"}
        if path in ("/v1/act", "/v1/observe") and (s.brain or self.uses_brain()) and s.names:
            obs = body.get("observation")
            feats = obs.get("features") if isinstance(obs, dict) else None
            if not isinstance(feats, list) or not feats:
                return 400, {"error": "The Minecraft brain needs observation.features "
                                      "(a list of numbers)."}
            try:
                with s.lock:
                    tr = self.trainer(s, feats)
                l = self.leader(s)
                if l is not None:
                    l.see(obs)
                self.write_team(s, l)
                if path == "/v1/act":
                    name = tr.act(feats)
                    acts = [{"name": name, "args": {}}]
                    s.record(obs, acts, "ai")
                    thought = f"{s.skill} bot" + (f": {l.reason}" if l and l.reason else "")
                    if l and l.status:
                        thought += f" ({l.status})"
                    return 200, {"actions": acts, "thought": thought, "skill": s.skill,
                                 "say": l.take_say() if l else ""}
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
            s.reports[s.skill].add(points, str(body.get("event") or ""))
            return 200, {"score": s.reward(points, str(body.get("event") or ""))}
        if path == "/v1/end":
            if s.leader is not None:
                s.leader.stop()
            with s.lock:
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
    print(f"Local AI bridge on http://127.0.0.1:{port}", flush=True)
    httpd.serve_forever()
