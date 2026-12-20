# SPDX-License-Identifier: GPL-3.0-or-later
"""The Minecraft AI, run by the bridge. The game mod is only a link: every game tick it sends
what the game shows (only the parts asked for), what happened (events) and the keys and mouse
of the person playing, and it presses the keys and moves the mouse this sends back.

Everything else is here: the node setup (which senses the AI gets, which keys it may press,
how many points each event is worth), the modes, start and stop, turning the brain's choices
into keys held over several ticks, and turning the person's keys into the same choices for
watch and learn.

  POST /v2/link  {link, mc, world, can_bot, ticks, screen_open, hotkey, problem,
                  human: {keys:[...], turn:[yaw, pitch], hotbar},
                  events: [{event, detail}], chat: [lines], state: {...}}
              -> {control: off|take_over|bot|watch, want: [senses], bot_name,
                  input: {keys:[...], turn:[yaw, pitch], snap:[yaw|null, pitch]|null,
                          clicks:[attack|use], hotbar}, say, overlay}

Keys are forward, back, left, right, jump, sneak, sprint, attack, use (held this tick).
"""

import json
import os
import threading
import time

from . import block, brain, mc_graph

API = 2
KEYS = ("forward", "back", "left", "right", "jump", "sneak", "sprint", "attack", "use")
GONE_AFTER = 5          # seconds without a packet: the game went away


def idle_controls():
    return {"keys": [], "turn": [0.0, 0.0], "snap": None, "clicks": [], "hotbar": -1}


class Runner:
    """Turns the brain's choices into keys and mouse, tick by tick (walking lasts half a
    second, turning is spread over a few ticks like a real mouse)."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.queue, self.current, self.left = [], None, 0
        self.sneak = self.sprint = False
        self.yaw_left = self.pitch_left = 0.0
        self.jump_ticks = 0

    def replace(self, names):
        self.queue, self.current, self.left = list(names), None, 0

    def idle(self):
        return self.current is None and not self.queue

    def _start(self, step, ticks):
        self.current, self.left = step, max(1, ticks)

    def tick(self):
        c = idle_controls()
        keys = set()
        guard = 0
        T = mc_graph.TURN_DEGREES
        while self.current is None and self.queue and guard < 32:
            guard += 1
            name = self.queue.pop(0)
            if name.startswith("hotbar_"):
                c["hotbar"] = int(name[7:]) - 1
            elif name == "jump":
                self.jump_ticks = 3
            elif name in ("sneak_on", "sneak_off"):
                self.sneak = name == "sneak_on"
            elif name in ("sprint_on", "sprint_off"):
                self.sprint = name == "sprint_on"
            elif name.startswith("look_"):
                dy, dp = {"look_left": (-T, 0), "look_right": (T, 0), "look_up": (0, -T),
                          "look_down": (0, T)}[name]
                self.yaw_left += dy
                self.pitch_left += dp
            elif name.startswith("face_"):
                c["snap"] = {"face_north": [180, 0], "face_east": [-90, 0],
                             "face_south": [0, 0], "face_west": [90, 0],
                             "face_down": [None, 90]}[name]
                self.yaw_left = self.pitch_left = 0.0
            elif name == "attack":
                c["clicks"].append("attack")
            elif name == "use":
                c["clicks"].append("use")
            elif name == "mine":
                self._start(("attack",), 20)
            elif name == "use_hold":
                self._start(("use",), 32)
            elif name in ("move_forward", "move_back", "strafe_left", "strafe_right"):
                self._start(({"move_forward": "forward", "move_back": "back",
                              "strafe_left": "left", "strafe_right": "right"}[name],),
                            mc_graph.MOVE_TICKS)
            else:                                   # stop: wait half a second
                self._start((), mc_graph.MOVE_TICKS)
        if self.current is not None:
            keys.update(self.current)
            self.left -= 1
            if self.left <= 0:
                self.current = None
        if self.yaw_left or self.pitch_left:
            y = max(-20.0, min(20.0, self.yaw_left))
            p = max(-20.0, min(20.0, self.pitch_left))
            c["turn"] = [y, p]
            self.yaw_left -= y
            self.pitch_left -= p
        if self.jump_ticks > 0:
            keys.add("jump")
            self.jump_ticks -= 1
        if self.sneak:
            keys.add("sneak")
        if self.sprint:
            keys.add("sprint")
        c["keys"] = [k for k in KEYS if k in keys]
        return c

    def ticks(self, n):
        """Several ticks in one go (when the game sent fewer packets than ticks)."""
        out = idle_controls()
        for _ in range(max(1, min(5, n))):
            c = self.tick()
            out["keys"] = c["keys"]
            out["turn"] = [out["turn"][0] + c["turn"][0], out["turn"][1] + c["turn"][1]]
            out["clicks"] += [k for k in c["clicks"] if k not in out["clicks"]]
            out["snap"] = c["snap"] or out["snap"]
            out["hotbar"] = c["hotbar"] if c["hotbar"] >= 0 else out["hotbar"]
        return out


class Watcher:
    """Watch and learn: the person's keys and mouse, written down as the brain's own choices."""

    def __init__(self):
        self.out = []
        self.move = (0, 0)
        self.move_ticks = 0
        self.yaw = self.pitch = 0.0
        self.held = set()
        self.hold_ticks = {"attack": 0, "use": 0}
        self.slot = None

    def _repeat(self, name, times, most):
        self.out += [name] * min(times, most)

    def _flush_look(self):
        T = mc_graph.TURN_DEGREES
        self._repeat("look_right" if self.yaw > 0 else "look_left", round(abs(self.yaw) / T), 12)
        self._repeat("look_down" if self.pitch > 0 else "look_up", round(abs(self.pitch) / T), 6)
        self.yaw = self.pitch = 0.0

    def _flush_move(self):
        self._flush_look()
        if self.move_ticks > 0:
            f, s = self.move
            name = ("move_forward" if f > 0 else "move_back" if f < 0 else
                    "strafe_left" if s < 0 else "strafe_right" if s > 0 else "stop")
            self._repeat(name, max(1, round(self.move_ticks / mc_graph.MOVE_TICKS)), 6)
        self.move_ticks = 0

    def tick(self, human, ticks=1):
        keys = set(human.get("keys") or [])
        f = ("forward" in keys) - ("back" in keys)
        s = ("right" in keys) - ("left" in keys)
        if (f, s) != self.move:
            self._flush_move()
            self.move = (f, s)
        self.move_ticks += ticks
        turn = human.get("turn") or [0, 0]
        try:
            self.yaw += float(turn[0])
            self.pitch += float(turn[1])
        except (TypeError, ValueError, IndexError):
            pass
        if "jump" in keys and "jump" not in self.held:
            self._flush_look()
            self.out.append("jump")
        for k in ("sneak", "sprint"):
            if (k in keys) != (k in self.held):
                self.out.append(f"{k}_{'on' if k in keys else 'off'}")
        for k, short, long_ in (("attack", "attack", "mine"), ("use", "use", "use_hold")):
            if k in keys:
                self.hold_ticks[k] += ticks
            elif k in self.held:
                self._flush_look()
                self.out.append(short if self.hold_ticks[k] <= 3 else long_)
                self.hold_ticks[k] = 0
        slot = human.get("hotbar")
        if isinstance(slot, int) and 0 <= slot <= 8:
            if self.slot is not None and slot != self.slot:
                self.out.append(f"hotbar_{slot + 1}")
            self.slot = slot
        self.held = keys

    def take(self):
        self._flush_move()
        out, self.out = self.out, []
        return out


def _setup_mtime():
    try:
        return os.path.getmtime(mc_graph.setup_file())
    except OSError:
        return None


class Hub:
    """The one game linked to this PC and the AI session it runs."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.lock = threading.Lock()
        self.setup, self.setup_at = None, -1
        self.link_id = None
        self.control = "off"
        self.sid = None
        self.runner, self.watcher = Runner(), Watcher()
        self.since = 0
        self.waiting = False            # asked the game for what it sees
        self.prev_obs = None
        self.held = []                  # watch mode: points of the step being watched
        self.recent = []                # points since the last step (shown to the AI)
        self.score = 0.0
        self.skill = ""
        self.overlay = ""
        self.problem = ""
        self.info = {}
        self.last_packet = 0.0
        self.state_at = 0.0

    # --- settings from the window -------------------------------------------------------

    def settings(self):
        m = _setup_mtime()
        if self.setup is None or m != self.setup_at:
            self.setup, self.setup_at = mc_graph.load_setup(), m
        return self.setup

    def set_running(self, on):
        self.setup = mc_graph.save_setup(running=bool(on))
        self.setup_at = _setup_mtime()

    # --- the session --------------------------------------------------------------------

    def end(self):
        if self.sid:
            if self.control == "watch":
                self._watch_step(None)          # what was watched so far still counts
            self.bridge.handle("/v1/end", {"session": self.sid})
        self.sid = None
        self.control = "off"
        self.runner.clear()
        self.watcher = Watcher()
        self.waiting, self.prev_obs, self.held, self.recent = False, None, [], []
        self.since = 0
        self.skill = ""

    def start(self, s, mode):
        g = s["graph"]
        outputs = g.outputs()
        can_talk = mode != "watch" and "chat" in outputs
        goal = (s["goal"].strip() + " " if s["goal"].strip() else "") + (
            "You are watching a human play Minecraft." if mode == "watch"
            else "You control a Minecraft player. Get as many points as you can.")
        code, r = self.bridge.handle("/v1/session", {
            "game": "minecraft", "mode": "watch" if mode == "watch" else "play",
            "engine": "brain", "goal": goal, "chat": can_talk,
            "actions": [{"name": n, "description": ""} for n in mc_graph.actions_for(outputs)]})
        self.sid = r.get("session") if code == 200 else None
        self.control = mode
        self.score = 0.0
        self.problem = ""
        self.overlay = ("AI is watching you" if mode == "watch" else "AI is playing") + \
            f" ({self.brain_name()})"

    @staticmethod
    def brain_name():
        return dict(brain.brains()).get(brain.active(), "Minecraft brain")

    def stop_with(self, why):
        self.end()
        self.problem = why
        self.overlay = "AI stopped: " + why
        if self.settings()["running"]:
            self.set_running(False)

    # --- one packet from the game ---------------------------------------------------------

    def packet(self, body):
        with self.lock:
            try:
                return self._packet(body)
            finally:
                self.write_state(body)

    def _packet(self, body):
        now = time.time()
        if body.get("link") != self.link_id or now - self.last_packet > GONE_AFTER:
            self.end()                          # a new game (or the old one came back)
            self.link_id = body.get("link")
        self.last_packet = now
        self.info = {"mc": str(body.get("mc") or ""), "world": bool(body.get("world"))}
        self.overlay = ""
        s = self.settings()
        if block.blocked():
            self.end()
            return self.reply(s, [], idle_controls(), "")
        if body.get("hotkey") == "toggle":
            self.set_running(not s["running"])
            s = self.settings()
            if not s["running"]:
                self.end()
                self.overlay = f"AI stopped. Score: {round(self.score)}"
        if not body.get("world"):
            self.end()
            return self.reply(s, [], idle_controls(), "")
        want_mode = s["mode"] if s["running"] else "off"
        if want_mode != "off":
            why = mc_graph.problems(s)
            if not why and want_mode == "bot" and not body.get("can_bot"):
                why = "A bot player needs a world you host (singleplayer or Open to LAN)."
            if not why and body.get("problem"):
                why = str(body["problem"])[:200]
            if why:
                self.stop_with(why)
                return self.reply(s, [], idle_controls(), "")
        if want_mode != self.control:
            self.end()
            if want_mode != "off":
                self.start(s, want_mode)
                if not self.sid:
                    self.stop_with("Local AI couldn't start the Minecraft brain.")
        if self.control == "off":
            return self.reply(s, [], idle_controls(), "")

        try:
            ticks = max(1, min(20, int(body.get("ticks") or 1)))
        except (TypeError, ValueError):
            ticks = 1
        rewards = s["graph"].rewards()
        for e in body.get("events") or []:
            if isinstance(e, dict):
                self.event(rewards, str(e.get("event") or ""), str(e.get("detail") or ""))
        if not self.sid:                        # died in event(): nothing else to do
            return self.reply(s, [], idle_controls(), "")

        session = self.bridge.sessions.get(self.sid)
        lines = [str(x)[:256] for x in body.get("chat") or [] if isinstance(x, str)]
        if (lines and "chat" in s["graph"].inputs() and session is not None
                and session.leader is not None):
            session.leader.see({**(session.leader.observation or {}), "chat": lines})

        state = body.get("state") if isinstance(body.get("state"), dict) else None
        if body.get("screen_open"):
            # a menu is open: the AI waits and lets go of every key
            return self.reply(s, [], idle_controls(), "")
        self.since += ticks
        want, say = [], ""
        if self.control == "watch":
            self.watcher.tick(body.get("human") or {}, ticks)
            if state is not None and self.waiting:
                self.waiting = False
                self._watch_step(self.observation(s, state))
            if self.since >= s["step_ticks"] and not self.waiting:
                self.waiting, self.since = True, 0
            controls = idle_controls()
        else:
            if state is not None and self.waiting:
                self.waiting = False
                say = self.decide(s, state)
                self.since = 0
            elif not self.waiting and (self.runner.idle() or self.since >= s["step_ticks"] * 3):
                self.waiting = True
            controls = self.runner.ticks(ticks)
        if self.waiting:
            want = [k for k in s["graph"].inputs() if k != "chat"] + ["features"]
        return self.reply(s, want, controls, say)

    def reply(self, s, want, controls, say):
        return 200, {"api": API, "control": self.control, "want": want, "input": controls,
                     "say": say, "overlay": self.overlay, "bot_name": s["bot_name"]}

    def observation(self, s, state):
        obs = {k: v for k, v in state.items()
               if k in s["graph"].inputs() or k in ("features", "features_version")}
        obs["score"] = round(self.score, 1)
        if self.recent:
            obs["points_since_last_step"] = self.recent[-20:]
            self.recent = []
        return obs

    def decide(self, s, state):
        code, r = self.bridge.handle("/v1/act", {"session": self.sid,
                                                 "observation": self.observation(s, state)})
        if code != 200:
            self.stop_with(r.get("error") or "the Minecraft brain had a problem")
            return ""
        self.runner.replace([a["name"] for a in r.get("actions") or []])
        skill = r.get("skill") or ""
        if skill and skill != self.skill:
            if self.skill:
                self.overlay = f"AI: {skill.replace('/', ' ').replace('_', ' ')} bot now"
            self.skill = skill
        line = " ".join(str(r.get("say") or "").split())
        while line.startswith("/"):
            line = line[1:].strip()
        return line[:200] if "chat" in s["graph"].outputs() else ""

    def _watch_step(self, obs):
        """Watch mode: the last step (what the game showed and what the person did), then
        the points that came during it."""
        if self.prev_obs is not None and self.sid:
            acts = [{"name": n, "args": {}} for n in self.watcher.take()]
            code, r = self.bridge.handle("/v1/observe", {"session": self.sid, "actor": "human",
                                                         "observation": self.prev_obs,
                                                         "actions": acts})
            if code != 200:
                self.held = []
                return self.stop_with(r.get("error") or "the Minecraft brain had a problem")
            for points, text in self.held:
                self.bridge.handle("/v1/reward", {"session": self.sid, "points": points,
                                                  "event": text})
        else:
            self.watcher.take()
        self.held = []
        self.prev_obs = obs

    def event(self, rewards, key, detail):
        points = rewards.get(key, 0)
        if not points:
            return
        self.score += points
        label = next((t.label for t in mc_graph.TYPES if t.key == key and t.kind == mc_graph.REWARD),
                     key)
        text = label.lower() + (f" ({detail})" if detail else "")
        self.recent.append({"points": points, "event": text})
        self.overlay = f"{'+' if points > 0 else ''}{points} {text}  ·  score {round(self.score)}"
        if self.control == "watch":
            self.held.append((points, text))
        else:
            self.bridge.handle("/v1/reward", {"session": self.sid, "points": points, "event": text})

    # --- what the window shows ------------------------------------------------------------

    def write_state(self, body):
        now = time.time()
        if now - self.state_at < 1 and not self.overlay and not self.problem:
            return
        self.state_at = now
        team = {}
        session = self.bridge.sessions.get(self.sid) if self.sid else None
        if session is not None and session.leader is not None:
            team = {"reason": session.leader.reason, "status": session.leader.status}
        data = {"t": now, "mc": self.info.get("mc", ""), "world": self.info.get("world", False),
                "control": self.control, "score": self.score, "skill": self.skill,
                "problem": self.problem, **team}
        try:
            os.makedirs(mc_graph.folder(), exist_ok=True)
            tmp = mc_graph.state_file() + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, mc_graph.state_file())
        except OSError:
            pass
