# SPDX-License-Identifier: GPL-3.0-or-later
"""The Minecraft team: one leader that decides, and many small bots that play.

The leader is a ready-made language model (Qwen, through Local AI's own Ollama). It reads the
game chat and short reports from the bots, decides which bot plays now ("fight", "farm",
"fight/mace_elytra"...), and may say something in chat. It doesn't press keys itself.

Each bot is an empty brain (brain.Brain) that learns only from the points earned while it was
the one playing, so the fight bot gets good at fighting and the farm bot at farming. Bots live
as files on the disk and are loaded only when the leader calls them; at most KEEP_LOADED stay in
memory besides the ones playing, so the farming weights aren't in memory in the middle of a
fight. Until the leader has decided (or when it can't run), the general bot plays: the brain
file the window has always shown.

Files: training/minecraft/<brain id>.npz (general bot) and <brain id>.bots/<bot>.npz.
"""

import collections
import json
import os
import threading
import time

from . import brain, hardware

# bot -> what it is for (shown to the leader). "a/b" is a smaller bot under "a".
BOTS = collections.OrderedDict([
    ("general", "anything, when nothing else fits"),
    ("explore", "walk around, find new places, villages, caves and resources"),
    ("fight", "fight hostile mobs or players up close"),
    ("fight/sword", "sword fighting, blocking with a shield"),
    ("fight/bow", "shooting from a distance with a bow or crossbow"),
    ("fight/mace_elytra", "flying up with an elytra and smashing down with a mace"),
    ("flee", "run away when health is low or the fight can't be won"),
    ("farm", "plant, grow and harvest crops, breed animals"),
    ("fish", "fishing with a rod"),
    ("mine", "dig down, mine ores and stone"),
    ("build", "place blocks to build shelters and structures"),
    ("eat_heal", "eat food and get health back"),
    ("travel", "go somewhere far"),
    ("travel/minecart", "ride minecarts on rails"),
    ("travel/boat", "go over water in a boat"),
    ("travel/elytra", "fly with an elytra and fireworks"),
])

KEEP_LOADED = 2            # bots kept in memory besides the ones playing
LEADER_EVERY = 6.0         # seconds between the leader's looks at the game
CHAT_KEEP = 20             # chat lines the leader remembers
SAY_GAP = 8.0              # seconds between two things the leader says
SAY_MAX = 120              # characters per chat message
IDLE_STOP = 300.0          # the leader stops when the game sent nothing for this long

LEADER_RULES = """You lead a team of small Minecraft bots for one player. You don't press keys: every few \
seconds you pick which bot plays now, from the list below. The bots learn from points, so pick the bot \
whose job fits what is happening (a fight bot in a fight, the farm bot on a farm, flee when health is low \
and things look bad). Keep a bot for a while unless something changes; switching all the time teaches \
nobody anything.

You read the game chat. You may also say something in chat ("say"), but most of the time say nothing \
(empty string). When you do talk, talk like a normal person playing: short, casual, lowercase is fine, \
no lists, no emoji spam, no long explanations. Never flatter or praise people (no "great question", \
"you're so smart", "amazing idea", "love that"); you're not a cheerleader or a customer service \
assistant. Be a bit dry, disagree when you disagree, joke sometimes. Answer when someone talks to you \
or asks for help, ignore spam, and don't reply to every message. Don't pretend to be someone you \
aren't: if someone sincerely asks whether you're an AI, say yes. Never share personal information, \
and never ask anyone for theirs.

Lines in capitals (DANGER) come first: staying alive matters more than anything else.

Answer only with JSON, in this order: {"reason": "at most 8 words", "bot": the bot name that \
fits that reason, "say": "" or a short chat message}."""

# (it writes them in this order: a small model that names the bot first makes up a reason for it
# afterwards, and "better to flee" came with the farm bot)
SCHEMA = {"type": "object", "required": ["reason", "bot", "say"], "properties": {
    "reason": {"type": "string", "maxLength": 200},
    "bot": {"type": "string", "enum": list(BOTS)},
    "say": {"type": "string"}}}


def leader_model():
    """A Qwen that fits this computer: 4B with a graphics card of 6 GB or more, else 1.7B."""
    try:
        vram = hardware.detect(local=True).vram
    except Exception:          # noqa: BLE001 - an unreadable computer gets the small one
        vram = 0
    return "qwen3:4b" if vram >= 6 * hardware.GB else "qwen3:1.7b"


def bot_file(general_path, bot):
    if bot == "general":
        return general_path
    return os.path.join(brain.bots_dir(general_path), bot.replace("/", "--") + ".npz")


def bots_on_disk(general_path):
    """Bots of this brain that have learned something (have a file)."""
    out = ["general"] if os.path.exists(general_path) else []
    d = brain.bots_dir(general_path)
    if os.path.isdir(d):
        found = [f[:-4].replace("--", "/") for f in os.listdir(d)
                 if f.endswith(".npz") and not f.endswith(".tmp.npz") and "-old-" not in f]
        order = list(BOTS)
        out += sorted(found, key=lambda b: (order.index(b) if b in order else len(order), b))
    return out


class Cache:
    """Loaded bots, shared by sessions. The least recently used ones that nobody is playing
    with are dropped from memory (they were saved to the disk when they stopped playing)."""

    def __init__(self):
        self.loaded = collections.OrderedDict()     # path -> Brain
        self.lock = threading.Lock()

    def get(self, path, n_in, actions, in_use=()):
        with self.lock:
            b = self.loaded.pop(path, None)
            if b is None:
                if os.path.exists(path):
                    try:
                        b = brain.Brain.load(path)
                    except brain.BadBrain:
                        b = None
                if b is not None and b.n_in != n_in:
                    # the game now sends different numbers: keep the old bot, start a new one
                    os.replace(path, path.replace(".npz", f"-old-{int(time.time())}.npz"))
                    b = None
                if b is None:
                    b = brain.Brain(n_in, actions, brain.hidden_for(hardware.meminfo()[0] or 8 << 30))
            self.loaded[path] = b
            for p in list(self.loaded):
                if len(self.loaded) <= KEEP_LOADED + len(set(in_use) | {path}):
                    break
                if p not in in_use and p != path:
                    del self.loaded[p]
            return b

    def is_loaded(self, path):
        with self.lock:
            return path in self.loaded


class Report:
    """What one bot did while it played, for the leader."""

    def __init__(self):
        self.since = time.time()
        self.points = 0.0
        self.events = collections.Counter()
        self.last_points = time.time()

    def add(self, points, event):
        self.points += points
        if points:
            self.last_points = time.time()
        if event:
            self.events[event] += 1

    def text(self, bot):
        now = time.time()
        ev = ", ".join(f"{e} x{n}" if n > 1 else e for e, n in self.events.most_common(5))
        quiet = now - self.last_points
        return (f"{bot} bot, playing for {now - self.since:.0f} s: {self.points:+g} points"
                + (f" ({ev})" if ev else "")
                + (f"; no points for {quiet:.0f} s" if quiet > 30 else ""))


def describe(observation):
    """A few words about the game for the leader, from what the mod sent."""
    if not isinstance(observation, dict):
        return ""
    parts = []
    p = observation.get("player")
    if isinstance(p, dict):
        parts.append(f"health {p.get('health')}/{p.get('max_health')}, food {p.get('food')}/20, "
                     f"{p.get('dimension', '?')}, {p.get('biome', '?')}, "
                     f"{'day' if p.get('daytime') else 'night'}"
                     + (", in water" if p.get("in_water") else "")
                     + (", on fire" if p.get("on_fire") else ""))
    else:
        f = observation.get("features")
        if isinstance(f, list) and len(f) >= 44:     # features_version 1 (see the mod's README)
            parts.append(f"health {f[0] * 100:.0f}%, food {f[1] * 100:.0f}%, "
                         f"{'day' if f[14] > 0.5 else 'night'}"
                         + (f", hostile mob {f[27] * 24:.0f} blocks away" if f[23] > 0.5 else "")
                         + (f", animal {f[32] * 24:.0f} blocks away" if f[28] > 0.5 else ""))
    mobs = observation.get("entities")
    if isinstance(mobs, list) and mobs:
        parts.append("near: " + ", ".join(f"{m.get('id')} {m.get('distance')}m" for m in mobs[:5]
                                          if isinstance(m, dict)))
    look = observation.get("looking_at")
    if isinstance(look, dict) and look.get("type") not in (None, "nothing"):
        parts.append(f"looking at {look.get('id')}")
    inv = observation.get("inventory")
    if isinstance(inv, dict) and inv.get("held"):
        parts.append(f"holding {inv.get('held')}")
    return "; ".join(parts)


def hints(observation):
    """Plain hints for small leader models, which miss the obvious (a zombie next to a player
    with 6 health while the farm bot keeps farming)."""
    if not isinstance(observation, dict):
        return []
    health, food, hostile = None, None, None
    p = observation.get("player")
    if isinstance(p, dict):
        try:
            health = float(p.get("health")) / float(p.get("max_health") or 20)
            food = float(p.get("food")) / 20
        except (TypeError, ValueError):
            pass
    f = observation.get("features")
    if isinstance(f, list) and len(f) >= 44:
        health = f[0] if health is None else health
        food = f[1] if food is None else food
        if f[23] > 0.5:
            hostile = f[27] * 24
    hostile_ids = ("zombie", "skeleton", "creeper", "spider", "enderman", "witch", "pillager",
                   "vindicator", "drowned", "husk", "stray", "slime", "phantom", "blaze",
                   "ghast", "piglin_brute", "hoglin", "wither_skeleton", "warden", "ravager",
                   "evoker", "silverfish", "magma_cube", "guardian", "breeze", "bogged")
    for m in observation.get("entities") or []:
        if isinstance(m, dict) and str(m.get("id", "")).split(":")[-1] in hostile_ids:
            try:
                d = float(m.get("distance"))
            except (TypeError, ValueError):
                continue
            hostile = d if hostile is None else min(hostile, d)
    out = []
    if hostile is not None and hostile <= 8:
        if health is not None and health < 0.4:
            out.append(f"DANGER: a hostile mob is {hostile:.0f} blocks away and health is low: "
                       "pick flee (or fight if it can't get away).")
        else:
            out.append(f"A hostile mob is {hostile:.0f} blocks away: a fight bot fits.")
    elif health is not None and health < 0.4:
        out.append("Health is low and nothing is attacking: eat_heal fits.")
    if food is not None and food < 0.3:
        out.append("Food is low: eat_heal fits (or farm/fish to get food).")
    return out


class Leader:
    """One session's leader: a thread that looks at the game every few seconds (or right away
    when someone writes in chat) and picks the bot."""

    def __init__(self, session, chat, start, model=None, can_talk=True, every=LEADER_EVERY,
                 has=None, pull=None):
        self.s = session
        self.chat_fn, self.start_fn = chat, start
        self.has_fn, self.pull_fn = has, pull
        self.seen_at = time.time()
        self.model = model or leader_model()
        self.can_talk = can_talk
        self.every = every
        self.chat = collections.deque(maxlen=CHAT_KEEP)
        self.new_chat = False
        self.observation = None
        self.status = "starting the leader"
        self.reason = ""
        self.said_at = 0.0
        self.say_queue = []
        self.history = collections.deque(maxlen=6)
        self.wake = threading.Event()
        self.stopped = False
        self.thread = threading.Thread(target=self.run, daemon=True, name="minecraft leader")
        self.thread.start()

    def see(self, observation):
        self.observation = observation
        self.seen_at = time.time()
        lines = observation.get("chat") if isinstance(observation, dict) else None
        if isinstance(lines, list):
            for line in lines:
                if isinstance(line, str) and line.strip():
                    self.chat.append(line.strip()[:256])
                    self.new_chat = True
            if self.new_chat:
                self.wake.set()

    def stop(self):
        self.stopped = True
        self.wake.set()

    def ready(self):
        """Makes sure Ollama runs and has the leader model (downloads it the first time)."""
        from . import ollama
        has, pull = self.has_fn or ollama.has, self.pull_fn or ollama.pull
        if self.start_fn:
            self.start_fn()
        if not has(self.model):
            def progress(done, total, status):
                self.status = (f"getting the leader ({self.model}) {done * 100 // total}%"
                               if total else f"getting the leader ({self.model})")
            pull(self.model, progress, cancelled=lambda: self.stopped)

    def run(self):
        try:
            self.ready()
            self.status = ""
        except Exception as e:          # noqa: BLE001 - no leader: the general bot keeps playing
            self.status = f"the leader can't run ({e}), so the general bot plays"
            return
        while not self.stopped:
            self.wake.wait(self.every)
            self.wake.clear()
            if self.stopped:
                break
            if time.time() - self.seen_at > IDLE_STOP:    # the game went away without saying
                self.stopped = True
                break
            if self.observation is None:
                continue
            try:
                self.decide()
                self.status = ""
            except Exception as e:      # noqa: BLE001 - tries again next time
                self.status = f"the leader had a problem ({e})"

    def prompt(self):
        s = self.s
        bots = "\n".join(f"- {b}: {d}" for b, d in BOTS.items())
        reports = [s.reports[b].text(b) for b in list(s.reports)[-4:]]
        user = (f"Now playing: {s.skill} bot.\n"
                f"Game: {describe(self.observation) or 'unknown'}\n"
                + "".join(f"{h}\n" for h in hints(self.observation))
                + ("Bot reports:\n" + "\n".join(f"- {r}" for r in reports) + "\n" if reports else "")
                + ("Your last choices: " + "; ".join(self.history) + "\n" if self.history else "")
                + ("Chat (oldest first):\n" + "\n".join(self.chat) + "\n" if self.chat else "Chat: (quiet)\n")
                + ("" if self.can_talk else "You can't talk in this game: always say \"\".\n")
                + (f"Goal from the player: {s.goal}\n" if s.goal else ""))
        return [{"role": "system", "content": LEADER_RULES + "\n\nBots:\n" + bots},
                {"role": "user", "content": user}]

    def decide(self):
        msg = self.chat_fn(self.model, self.prompt(), fmt=SCHEMA, ctx=4096, timeout=60, think=False)
        text = (msg or {}).get("content") or ""
        try:
            data = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except ValueError:
            return
        self.new_chat = False
        bot = data.get("bot") if data.get("bot") in BOTS else self.s.skill
        if any(h.startswith("DANGER") for h in hints(self.observation)) and not bot.startswith(("flee", "fight")):
            bot = "flee"                 # (small models say they have to flee, and then pick what they did before)
        self.reason = " ".join(str(data.get("reason") or "").split())[:120]
        self.history.append(f"{bot} ({self.reason})")
        if bot != self.s.skill:
            self.s.switch(bot)
        say = " ".join(str(data.get("say") or "").split())[:SAY_MAX]
        if say and self.can_talk and time.time() - self.said_at >= SAY_GAP:
            self.said_at = time.time()
            self.say_queue.append(say)

    def take_say(self):
        if not self.say_queue:
            return ""
        return self.say_queue.pop(0)
