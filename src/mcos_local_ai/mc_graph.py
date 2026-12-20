# SPDX-License-Identifier: GPL-3.0-or-later
"""The Minecraft AI's node setup (made in Local AI's Minecraft AI page, not in the game).

Inputs (what the AI sees) are wired into the AI node's See port, point nodes into its Score
port, and its Do port is wired to the keys and mouse buttons it may use. Only what is wired
counts. The setup, the mode and the start/stop switch are kept in minecraft/setup.json, which
the window writes and the bridge reads (the game mod only links keyboard, mouse and what the
game shows).
"""

import json
import os
import time

from . import paths

INPUT, AI, OUTPUT, REWARD = "input", "ai", "output", "reward"
PORT_SEE, PORT_SCORE = 0, 1


class NodeType:
    def __init__(self, tid, kind, key, label, description="", points=0):
        self.id, self.kind, self.key, self.label = tid, kind, key, label
        self.description = description or (
            "Gives points when the player does this" if points >= 0
            else "Takes points when this happens")
        self.points = points


# id (saved in setup.json), kind, key (the game's sense, action group or event), label
TYPES = [NodeType(*t) for t in (
    ("player", INPUT, "player", "Player stats", "Position, view angle, health, hunger, XP, biome, time of day"),
    ("looking_at", INPUT, "looking_at", "Crosshair", "The block or mob under the crosshair and how far it is"),
    ("entities", INPUT, "entities", "Nearby mobs", "Mobs, animals and players around, with where they are"),
    ("blocks", INPUT, "blocks", "Blocks around", "Blocks next to the player and notable blocks nearby"),
    ("inventory", INPUT, "inventory", "Inventory", "Hotbar, held item, armor and what's in the inventory"),
    ("screen", INPUT, "screen", "Screen", "A small picture of the game screen"),
    ("sounds", INPUT, "sounds", "Sounds", "Sounds heard recently and where they came from"),
    ("chat", INPUT, "chat", "Chat", "Chat messages (the leader reads them)"),
    ("ai", AI, "ai", "Local AI", "The Minecraft brain picked below"),
    ("move", OUTPUT, "move", "Key: walk (WASD)", "W A S D for half a second"),
    ("jump", OUTPUT, "jump", "Key: jump", "Space"),
    ("sneak", OUTPUT, "sneak", "Key: sneak", "Shift on or off"),
    ("sprint", OUTPUT, "sprint", "Key: sprint", "Sprint on or off"),
    ("look", OUTPUT, "look", "Mouse: turn", "Move the mouse 15 degrees"),
    ("snap_view", OUTPUT, "snap_view", "Mouse: snap angle", "Turn instantly to north, east, south, west or down"),
    ("attack", OUTPUT, "attack", "Mouse: left click", "Hit, or hold to mine"),
    ("use", OUTPUT, "use", "Mouse: right click", "Place, use, eat, open; hold to keep using"),
    ("hotbar", OUTPUT, "hotbar", "Key: hotbar 1-9", "Pick a hotbar slot"),
    ("talk", OUTPUT, "chat", "Chat: talk", "Lets the leader write in chat, like a normal player"),
    ("hit_entity", REWARD, "hit_entity", "Hit a mob", "", 1),
    ("kill_entity", REWARD, "kill_entity", "Kill a mob", "", 5),
    ("take_damage", REWARD, "take_damage", "Get hurt", "", -1),
    ("die", REWARD, "die", "Die", "", -10),
    ("break_block", REWARD, "break_block", "Break a block", "", 1),
    ("place_block", REWARD, "place_block", "Place a block", "", 1),
    ("pick_up_item", REWARD, "pick_up_item", "Get items", "", 1),
    ("eat", REWARD, "eat", "Eat", "", 1),
    ("heal", REWARD, "heal", "Heal", "", 1),
    ("gain_xp", REWARD, "gain_xp", "Gain XP", "", 1),
    ("explore_chunk", REWARD, "explore_chunk", "Enter a new chunk", "", 1),
    ("survive_minute", REWARD, "survive_minute", "Stay alive 1 minute", "", 1),
    ("stand_still", REWARD, "stand_still", "Stand still 10 s", "", -1),
)]
BY_ID = {t.id: t for t in TYPES}

MODES = {"take_over": "Take over me", "bot": "Own bot player", "watch": "Watch & learn"}

MOVE_TICKS = 10      # one walking action: half a second
TURN_DEGREES = 15    # one turning action


def actions_for(outputs):
    """The simple choices (no arguments) the brain may pick, for the wired outputs."""
    names = []
    for key in outputs:
        names += {
            "move": ["move_forward", "move_back", "strafe_left", "strafe_right"],
            "jump": ["jump"],
            "sneak": ["sneak_on", "sneak_off"],
            "sprint": ["sprint_on", "sprint_off"],
            "look": ["look_left", "look_right", "look_up", "look_down"],
            "snap_view": ["face_north", "face_east", "face_south", "face_west", "face_down"],
            "attack": ["attack", "mine"],
            "use": ["use", "use_hold"],
            "hotbar": [f"hotbar_{i}" for i in range(1, 10)],
        }.get(key, [])
    return names + ["stop"]


class Node:
    def __init__(self, nid, tid, x, y, points=None):
        self.id, self.type, self.x, self.y = nid, BY_ID[tid], x, y
        self.points = self.type.points if points is None else int(points)


class Graph:
    def __init__(self):
        self.nodes = []
        self.links = []          # (from id, to id, port)
        self.next_id = 1

    def add(self, tid, x=0, y=0, points=None):
        if tid == "ai" and self.ai():
            return self.ai()
        n = Node(self.next_id, tid, x, y, points)
        self.next_id += 1
        self.nodes.append(n)
        return n

    def remove(self, n):
        if n.type.kind == AI:
            return                  # the AI node always stays
        self.nodes.remove(n)
        self.links = [ln for ln in self.links if n.id not in ln[:2]]

    def get(self, nid):
        return next((n for n in self.nodes if n.id == nid), None)

    def ai(self):
        return next((n for n in self.nodes if n.type.kind == AI), None)

    @staticmethod
    def port_for(a, b):
        """Where a wire from a lands on b, or -1 if they can't be wired."""
        if a.type.kind == INPUT and b.type.kind == AI:
            return PORT_SEE
        if a.type.kind == REWARD and b.type.kind == AI:
            return PORT_SCORE
        if a.type.kind == AI and b.type.kind == OUTPUT:
            return 0
        return -1

    def connect(self, a, b):
        port = self.port_for(a, b)
        if port < 0 and self.port_for(b, a) >= 0:      # dragged the other way round
            a, b, port = b, a, self.port_for(b, a)
        if port < 0 or (a.id, b.id, port) in self.links:
            return False
        self.links.append((a.id, b.id, port))
        return True

    def unlink(self, link):
        if link in self.links:
            self.links.remove(link)

    def _wired(self, kind, into_ai):
        for f, t, _ in self.links:
            a, b = self.get(f), self.get(t)
            if a and b:
                n = a if into_ai else b
                if n.type.kind == kind and (b if into_ai else a).type.kind == AI:
                    yield n

    def inputs(self):
        return list(dict.fromkeys(n.type.key for n in self._wired(INPUT, True)))

    def outputs(self):
        return list(dict.fromkeys(n.type.key for n in self._wired(OUTPUT, False)))

    def rewards(self):
        """Points per game event (several nodes of one kind add up)."""
        out = {}
        for n in self._wired(REWARD, True):
            out[n.type.key] = out.get(n.type.key, 0) + n.points
        return out

    def to_json(self):
        return {"nodes": [{"id": n.id, "type": n.type.id, "x": n.x, "y": n.y,
                           **({"points": n.points} if n.type.kind == REWARD else {})}
                          for n in self.nodes],
                "links": [{"from": f, "to": t, "port": p} for f, t, p in self.links]}

    @classmethod
    def from_json(cls, o):
        g = cls()
        for j in o.get("nodes") or []:
            try:
                if j["type"] not in BY_ID or (j["type"] == "ai" and g.ai()):
                    continue
                n = Node(int(j["id"]), j["type"], int(j.get("x", 0)), int(j.get("y", 0)),
                         j.get("points"))
            except (KeyError, TypeError, ValueError):
                continue
            g.nodes.append(n)
            g.next_id = max(g.next_id, n.id + 1)
        if not g.ai():
            g.add("ai")
        for j in o.get("links") or []:
            try:
                a, b = g.get(int(j["from"])), g.get(int(j["to"]))
            except (KeyError, TypeError, ValueError):
                continue
            if a and b:
                g.connect(a, b)
        return g

    @classmethod
    def defaults(cls):
        """What a new player starts with (the same setup the game mod used to have)."""
        g = cls()
        ai = g.add("ai", 0, 0)
        for i, t in enumerate(("player", "looking_at", "entities", "blocks", "inventory", "chat")):
            g.connect(g.add(t, -230, -140 + i * 46), ai)
        for i, t in enumerate(("move", "jump", "sneak", "sprint", "look", "attack", "use",
                               "hotbar", "talk")):
            g.connect(ai, g.add(t, 200, -190 + i * 42))
        for i, t in enumerate(("hit_entity", "kill_entity", "take_damage", "die", "break_block",
                               "place_block")):
            g.connect(g.add(t, -230, 150 + i * 46), ai)
        return g


# --- setup.json: written by the window, read by the bridge --------------------------------

def folder():
    return os.path.join(paths.root(), "minecraft")


def setup_file():
    return os.path.join(folder(), "setup.json")


def state_file():
    return os.path.join(folder(), "state.json")


DEFAULTS = {"mode": "take_over", "running": False, "goal": "", "bot_name": "AI",
            "step_ticks": 20}


def load_setup():
    try:
        with open(setup_file()) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        data = {}
    s = {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}
    if s["mode"] not in MODES:
        s["mode"] = "take_over"
    try:
        s["step_ticks"] = max(5, min(200, int(s["step_ticks"])))
    except (TypeError, ValueError):
        s["step_ticks"] = 20
    s["graph"] = Graph.from_json(data["graph"]) if isinstance(data.get("graph"), dict) \
        else Graph.defaults()
    return s


def save_setup(**changes):
    """Changes some settings (graph= a Graph) and keeps the rest."""
    s = load_setup()
    s.update(changes)
    out = {k: s[k] for k in DEFAULTS}
    out["graph"] = s["graph"].to_json()
    out["changed"] = time.time()
    os.makedirs(folder(), exist_ok=True)
    tmp = setup_file() + f".{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, indent=1)
    os.replace(tmp, setup_file())
    return s


def problems(s):
    """Why the AI can't start with this setup, or "" if it can."""
    g = s["graph"]
    if s["mode"] != "watch" and not [o for o in g.outputs() if o != "chat"]:
        return "The AI has nothing it may do: wire the Local AI node's Do port to a key or a mouse button."
    if not g.rewards():
        return "No point nodes are wired into Score, so the AI can't learn."
    return ""


def read_state():
    """What the bridge last said about the game (None when it never ran)."""
    try:
        with open(state_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
