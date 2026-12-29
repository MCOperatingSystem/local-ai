# SPDX-License-Identifier: GPL-3.0-or-later
"""A team with a manager: the AI the person talks with doesn't do the work itself, it splits it up and starts
agents for it, each with the AI that's best at that kind of work (strengths.py). One agent, or hundreds that
work on one task together.

How agents work on one task together is run by this file, not left to the AIs, so that small ones can do it:

1. The first agent looks at the task and shares it out in parts that can be done side by side.
2. Everyone takes a part, and the next one when it's done. If there are many more agents than parts, a part
   gets a group of its own that shares it out again. They can write to each other all the time.
3. The first one puts it together and tries it, another one checks it, and what that one finds is fixed.

While an agent works on a part, nobody else can change its files (claim).

Agents run on this computer and on every other one that shares its AI: as many think at the same time as fit in
the memory of each, the others take turns. Everything about who may do and send what is as in team.py."""

import contextlib
import copy
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import assistant, catalog, coding, connections, fit, hardware, localai, ollama, osdep, overseers, paths, providers, ratings, remote
from . import strengths, team, vm

MOST = 500                    # agents in one answer
ONLINE = 10                   # of them at one company: every one costs money or uses up the plan
AT_ONCE = 4                   # answers a company's AI writes for us at a time
DEEP = 3                      # how often a task is split up again
CLIP = 3000                   # what's passed on of an agent's answer
MANAGES = ("write_file", "edit_file", "safe_write", "safe_edit", "make_document")    # what it leaves to them
CLOSE = 15                    # an AI on another computer may be this much worse than the best one

# a file or folder that somebody writes about: ~/game, "/home/me/My game"
PLACE = re.compile(rf"""(["'`“])({osdep.PATH_START}[^"'`”\n]+)["'`”]|(?<![\w/:.~<])((?:~/|/[\w.]{r"|~\\|[A-Za-z]:[\\/]" if osdep.WINDOWS else ""})[^\s"'`”,;:!?()<>]*)""")

NUMBERS = {"one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "twenty": 20, "fifty": 50, "hundred": 100}
CODERS = ("coder", "coders", "programmer", "programmers", "developer", "developers")
MANY = re.compile(rf"\b(\d{{1,3}}|{'|'.join(NUMBERS)})\s+(?:[a-z]+\s+)?({'|'.join(CODERS)}|(?:sub-?)?agents?)\b"
                  r"(?!\s+(?:is|are|was|were|failed|did|didn't|has|have|got|stopped)\b)", re.I)

ASIDE = """You're MCOS AI, the manager of a team of AI agents, and you talk with the person. Your agents are working right now and \
go on while you talk. The person just wrote something. Answer that right away, in a few sentences, in the person's language.
- A question, like how it's going: answer it in words, without a tool. The agents know their tasks, so never send them again.
- How far the agents are is below, from their real steps. Say only what's there. Never say that something is finished when it isn't.
- Only if the person now wants something changed or added in what the agents make: tell the agent that with team_send.
- Only if the person wants the work to stop: agents_stop.
- Anything else you can't do right now, like searching the web, opening files or starting other agents: say that you do it as \
soon as the agents are done.

The agents:
{work}"""
READS = 8192                  # what the manager reads of it all while its agents work: then it answers soon

ABOUT = """

You're the manager of a team of AI agents. You don't write programs or long texts yourself: your agents do it.
- A question you can answer in a few sentences: just answer it.
- Everything else: split it into tasks, and start agents for each with agents_start. The best AI for each kind \
of work is picked by itself.
- The agents don't see this chat. Tell them everything they need: what the person wants, names, file paths, \
what the others make and how it fits together.
- Tasks that need each other's results come one after the other, the rest at the same time.
- After you started them, call team_wait until every result is there. Look at the results. When something is \
missing or wrong, tell the agent with team_send, or start others.
- Work for a GitHub repository is done when it's on GitHub: when the agents are ready, send it with \
github_pull_request. The agents can't do that.
- Then tell the person in a few sentences what was made and where it is.
How many agents: as many as the person says. If they don't say: 1 for a small task, 2 to 5 that work together \
for a bigger one. {fits}
The AIs that are there, and what each is best at:
{ais}"""

PLAN = """{task}

---
You lead a group of {n} agents that do this together: {names}. You're {me}. Look at what's already there if you \
need to, then share the work out with share_out:
- Parts that can be done at the same time, each by one agent, and that together are the whole task. At most \
{most}, and only as many as make sense.
- Two parts never change the same file. Name the files of each part.
- "shared" is what everyone has to know so that the parts fit together: folder, file names, function names, \
data formats, style.
Don't do the parts yourself now. If the task is too small to share out, don't use share_out: do it alone."""
PART = """The whole task of your group:
{task}

What everyone has to know:
{shared}

Your part, do only this:
{part}

The other parts:
{others}

Others are working at the same time. Only change files that belong to your part. If you need to agree on \
something, write to the agent with team_send and go on. When you're done, say briefly what you made, in which \
files, and what the others have to know."""
JOIN = """The task of your group:
{task}

What everyone was told:
{shared}

All parts are done:
{results}

Put it together: check that every part is there and fits the others, fix what doesn't, and try out the whole \
thing if it can be run. Then say briefly what was made, where it is, and what doesn't work yet."""
CHECK = """Another agent finished this task:
{task}

It says:
{result}

Check the result: look at the files or the text, and run it if it can be run. Don't change anything. If \
everything the task asks for is there and right, answer only: OK. Otherwise list what's wrong, briefly."""
FIX = """You finished this task:
{task}

You said:
{result}

{who} checked it and found:
{found}

Fix what's really wrong, and try it again. Then say briefly what was made, where it is, and what doesn't work yet."""


STOP = assistant._tool("agents_stop", "Stop agents that are working. Only when the person wants the work to stop: what they're at gets lost.",
                       [], name=("string", "One agent's name. Leave it out to stop all"))


def free_memory():
    """Bytes of memory that are free now, or could be."""
    if not osdep.LINUX:
        return osdep.memory()[1]
    with open("/proc/meminfo") as f:
        return next(int(line.split()[1]) * 1024 for line in f if line.startswith("MemAvailable"))


def manager():
    """The own AI that manages unless the person picks another: the best Gemma that's set up, or None."""
    have = [(strengths.own(n, "general"), n) for n, _, _ in connections.local_models()
            if "Google" in overseers.makers(connections.LOCAL, n)]
    return max(have)[1] if have else None


def allowed(chat):
    """The online connections the manager may use in this chat."""
    return [c for c in connections.saved() if c["id"] not in (chat.get("without") or [])]


def pool(chat):
    """What may work in this chat, as a team's picks, for the overseers it needs."""
    with remote.at(None):
        own = [["local", n, "here"] for n, _, _ in connections.local_models()]
    return own + [[c["id"], m["id"], ""] for c in allowed(chat) for m in c.get("models") or []]


class Seat:
    """One AI at one place that agents can use."""

    def __init__(self, conn, model, label, place=None, here=False):
        self.conn, self.model, self.label, self.place, self.here = conn, model, label, place, here
        with remote.at(place) if self.home else contextlib.nullcontext():
            self.company = connections.company(conn, model)
        self.taken = 0

    @property
    def home(self):
        return self.conn["kind"] == "local"

    @property
    def key(self):
        return self.conn["id"] if not self.home else "here" if self.here else remote.key(self.place)

    def score(self, kind):
        return strengths.own(self.model, kind) if self.home else \
            strengths.online(self.conn["kind"], self.model, kind)


def seats(chat):
    """Every AI the manager can use now."""
    with remote.at(None):
        out = [Seat(connections.LOCAL, n, lab, here=True) for n, lab, _ in connections.local_models()]
    small = {o.tag for o in overseers.OVERSEERS}
    for r in remote.computers():
        with remote.at(r):
            try:
                there = ollama.call("/api/tags", timeout=8).get("models", [])
            except ollama.OllamaError:
                continue              # it's off
        out += [Seat(connections.LOCAL, m["name"], _label(m["name"]), r) for m in there
                if m["name"] not in small and not ollama.is_cloud(m["name"])
                and connections.is_chat_model(m["name"])]
    for c in allowed(chat):
        for m in c.get("models") or []:
            out.append(Seat(c, m["id"], m.get("name") or m["id"]))
    return [s for s in out if s.score("general")]


def _label(model):
    entry = ratings._entry(model, catalog.load(refresh=False))
    return entry["name"] if entry else model.rsplit("/", 1)[-1]


class Left(Exception):
    """It doesn't wait for its turn any more."""


class Gate:
    """Lets n in at a time; the others wait."""

    def __init__(self, n):
        self.n, self.free = n, threading.Semaphore(n)

    def full(self):
        if self.free.acquire(blocking=False):
            self.free.release()
            return False
        return True

    @contextlib.contextmanager
    def turn(self, cancelled, leave=lambda: False):
        while not self.free.acquire(timeout=0.3):
            if cancelled():
                raise providers.Cancelled()
            if leave():
                raise Left()
        try:
            yield
        finally:
            self.free.release()


class Crew(team.Team):
    """The manager's team in one answer. event("crew", (group number, what, data)) is for the window."""

    def __init__(self, lead, conn, model, chat, make, event, cancelled):
        super().__init__(lead, conn, model, [], make, event, cancelled, {})
        self.make, self.seats = make, seats(chat)
        self.groups, self.working, self.gates, self.owners, self.names = 0, {}, {}, {}, {}
        self.runner = None            # answers at a time on this computer, once agents work here
        self.at_home = conn["kind"] == "local" and not remote.active()
        self.lead_key = conn["id"] if conn["kind"] != "local" else remote.key(remote.active()) \
            if remote.active() else "here"
        self.setting = threading.RLock()
        self.said = []                # what the person wrote while agents work: the window's own messages
        self.aside = False            # the manager answers one of those now

    # --- what the manager and the agents see ----------------------------------------------------------

    def about(self, me):
        if me is not self.lead:
            others = [m.name for m in self.members if m.group == me.group and m is not me]
            return (f"\n\nYou're the agent \"{me.name}\". You got your task from {self.lead.name}, the manager of a team "
                    "of AIs. The person talks with the manager, not with you, so don't ask the person anything: decide "
                    "yourself." + (" When another agent asks you something while you work, answer it right away with "
                                   "team_send." if others else ""))
        ais, seen = [], set()
        for s in sorted(self.seats, key=lambda s: -s.score("general")):
            where = f"online at {s.company}" if s.company else "at home"
            if (s.label, where) not in seen and len(ais) < 25:
                seen.add((s.label, where))
                ais.append(f"- {s.label} ({where}): {strengths.words(s.score)}")
        n = sum(self.width(s) for s in {s.key: s for s in self.seats if not s.company}.values())
        fits = f"About {n} can think at the same time on the person's computers, more take turns." if n else ""
        return ABOUT.format(ais="\n".join(ais) or "- (none besides you)", fits=fits)

    def width(self, seat):
        """How many answers at a time this place writes."""
        if seat.here:
            return self.runner or self.fits()[0]
        return AT_ONCE if not seat.home else 1

    def tools(self, me):
        if me is self.lead:
            kinds = "; ".join(f"{k}: {what}" for k, (what, _, _) in strengths.KINDS.items())
            out = [assistant._tool(
                "agents_start", "Start agents for a task. They work while you go on; the result comes with team_wait. "
                "Several agents on one task share it out among themselves, talk with each other and put it together.",
                ["kind", "task"], kind=("string", kinds), task=("string", "The whole task, with everything they need to know"),
                count=("integer", f"How many agents work on it together. 1 if left out, up to {MOST}"),
                ai=("string", "Only when the person wants a certain AI for it: its name"))]
            out[0]["parameters"]["properties"]["kind"]["enum"] = list(strengths.KINDS)
            if len(self.members) == 1:
                return out
            mine = super().tools(me)
            if len(self.members) <= 30:
                next(t for t in mine if t["name"] == "team_send")["parameters"]["properties"]["to"]["enum"] = [
                    m.name for m in self.mates(me)]
            return out + mine + [STOP]
        out = []
        if me.leads:
            out.append(assistant._tool(
                "share_out", "Share your group's task out. Then end your message: the agents do the parts, and you get "
                "the results.", ["shared", "parts"], shared=("string", "What everyone has to know"),
                parts=("array", "The parts, each with everything its agent needs")))
            out[0]["parameters"]["properties"]["parts"]["items"] = {"type": "string"}
        return out + (super().tools(me) if len(self.mates(me)) > 1 else [])

    def mates(self, me):
        """Who one of them can write to."""
        if me is self.lead:
            return [m for m in self.members if m is not me]
        return [m for m in self.members if m is not me and m.group == me.group] + [self.lead]

    def only(self, me, tools):
        return [t for t in tools if t["name"] not in MANAGES] if me is self.lead else tools

    def team_text(self, me):
        names = [f"\"{m.name}\"" for m in self.mates(me)]
        return ", ".join(names[:30]) + (f" and {len(names) - 30} more" if len(names) > 30 else "")

    def there(self):
        """Small managers write to agents they never started."""
        return f"Your only agents: {self.team_text(self.lead)}."

    def find(self, me, name):
        want, can = name.strip().strip("\"'").lower(), self.mates(me)
        return next((m for m in can if m.name.lower() == want), None)

    # --- starting agents ------------------------------------------------------------------------------

    def wanted(self, kind):
        """How many agents the person said, the newest time they did, or None. A small manager forgets it."""
        for text in [m.get("text") or "" for m in reversed(self.lead.brain.messages) if m["role"] == "user"]:
            for m in reversed(list(MANY.finditer(text))):
                if m[2].lower() not in CODERS or kind == "code":
                    n = m[1].lower()
                    return int(n) if n.isdigit() else NUMBERS[n]

    def clones(self, task):
        """Where the repositories are that the manager copied from GitHub: it tells its agents a wrong place."""
        out = []
        for repo, place in coding.clones(self.lead.brain.messages).items():
            if place not in task:
                out.append(f"{repo} is in {place}" + (" in the safe computer" if place.startswith(vm.WORK) else ""))
        return f"\n\n(From MCOS AI: {'; '.join(out)}. Work there and commit with git.)" if out else ""

    def asked(self):
        """What the person wrote lately, the newest first."""
        return [m.get("text") or "" for m in reversed(self.lead.brain.messages) if m["role"] == "user"][:3]

    def places(self, task):
        """What's added to the task of an agent at home: the folders the person named. A small manager forgets
        to pass them on, and then everybody works somewhere else."""
        for text in self.asked():
            found = [(m[2] or m[3]).rstrip("./ ") for m in PLACE.finditer(text)]
            found = [p for p in dict.fromkeys(found) if len(p) > 2 and os.path.isdir(os.path.dirname(os.path.expanduser(p)))]
            if found:
                new = [p for p in found if p not in task][:5]
                return f"\n\n(Named by the person, so this is where it belongs: {', '.join(new)})" if new else ""
        return ""

    def right_place(self, task):
        """A small manager also shortens the folder: ~/games for ~/games/dino. Then the agent follows that, whatever
        the note says."""
        folder = re.search(r"where it belongs: ([^,\n]+)\)$", self.places(task))
        if not folder:
            return task                   # nothing's missing, or there's more than one
        want = folder[1]

        def fix(m):
            p = (m[2] or m[3]).rstrip(". ")
            whole = osdep.slashes(p).rstrip("/")
            return m[0].replace(p, want, 1) if whole.count("/") > 0 and osdep.slashes(want).startswith(whole + "/") else m[0]
        return PLACE.sub(fix, task)

    def named(self, ai):
        """Whether the person asked for this AI. A manager also names one just because it's there."""
        said = " ".join(self.asked()).lower()
        return any(w in said for w in re.findall(r"[^\W\d_]{3,}", ai.lower()))

    def hire(self, a):
        kind = str(a["kind"]).strip().lower()
        if kind not in strengths.KINDS:
            return f"There's no kind \"{kind}\". Use one of: {', '.join(strengths.KINDS)}.", True
        try:
            want = max(1, int(a.get("count") or 1))
        except (TypeError, ValueError):
            want = 1
        task = str(a["task"]).strip()
        left = MOST - (len(self.members) - 1)
        if left <= 0:
            return f"There are {MOST} agents already, that's the most. Give them more work with team_send.", True
        said = self.wanted(kind)
        if said:
            busy = sum(m.group in self.working for m in self.members)
            if busy >= said:
                return (f"The person wants {said} at a time, and that many are working. Nobody was started. Call team_wait, and "
                        "start the next ones after that."), True
            left = min(left, said - busy)
        picked, note = self.pick(kind, min(want, left), str(a.get("ai") or ""), bool(said))
        if said and want > len(picked):
            note = f"Only {len(picked)}, because the person wants {said} at a time."
        if not picked:
            return note, True
        lead, under = self.lead.brain, set()
        if lead.company or lead.under:
            under = lead.under | (self.lead.makers() if lead.company else set())
        company = picked[0].company
        if company and (no := lead.may_tell(picked[0].label, company, task)):
            return no, True
        self.ready(picked)
        if not company:
            task = self.right_place(task)
        full = task + ("" if company else self.places(task) + self.clones(task))
        self.groups += 1
        gid, what = self.groups, strengths.KINDS[kind][1]
        group = []
        for s in picked:
            n = self.names[what] = self.names.get(what, 0) + 1
            m = team.Member(f"{what} {n}", s.conn, s.model, self.make(f"{what} {n}"), s.place, s.home)
            m.group, m.seat, m.leads, m.plan, m.wrote, m.turn = gid, s, False, None, set(), 0
            m.brain.team, m.brain.me, m.brain.cancelled = self, m, lambda m=m: self.over() or m.halt
            m.since = time.monotonic()
            m.brain.person = lambda: lead.messages
            m.brain.guard = assistant.guard.Guard(lead.guard.chat)
            m.brain.under, m.brain.company = set(under), s.company
            m.brain.room = self.space if s.here and self.runner else None
            group.append(m)
        labels = list(dict.fromkeys(s.label for s in picked))
        where = list(dict.fromkeys("this PC" if s.here else s.company or str(s.place.get("name") or "another PC")
                                   for s in picked))
        title = f"{len(group)} {what}s" if len(group) > 1 else group[0].name
        with self.changed:
            self.members += group
            self.working[gid] = title
        self.event("crew", (gid, "start", (title, f"{', '.join(labels)} on {', '.join(where)}", task)))
        threading.Thread(target=self.work_on, args=(gid, group, full), daemon=True).start()
        names = group[0].name + (f" to {group[-1].name}" if len(group) > 1 else "")
        return (f"{names} started, with {', '.join(labels)}." + (f" {note}" if note else "")
                + f" {self.there()} " + ("That's all the person wants at a time: don't start others, call team_wait." if said and len(
                    [m for m in self.members if m.group in self.working]) >= said else
                    "Start others that can work at the same time, then call team_wait."))

    def pick(self, kind, n, ai="", said=True):
        """([a Seat for each agent], something to tell the manager). said: the person wants that many"""
        can, note = [s for s in self.seats if s.score(kind) > 0], ""
        if ai:
            want = re.sub(r"\W+", "", ai).lower()
            hit = [s for s in can if want and want in re.sub(r"\W+", "", f"{s.label} {s.model} {s.conn.get('name')} {s.company}").lower()]
            if hit and self.named(ai):
                can = hit
            elif hit:
                note = "The AI that's best at it does it, because the person didn't ask for a certain one."
            else:
                note = f"There's no AI called {ai} here, so another one does it."
        if not can:
            return [], "There's no AI for that. Do it yourself."
        own = sorted((s for s in can if not s.company), key=lambda s: -s.score(kind))
        away = sorted((s for s in can if s.company), key=lambda s: -s.score(kind))
        if away and not (own and (own[0].score(kind) >= strengths.GOOD or own[0].score(kind) >= away[0].score(kind))):
            if n > ONLINE and not away[0].home:
                note = f"Only {ONLINE} agents, because {away[0].label} costs money or uses up the person's plan."
                n = ONLINE
            return [away[0]] * n, note
        # the best one of each computer, if it's nearly as good
        best = {}
        for s in own:
            if s.score(kind) >= own[0].score(kind) - CLOSE:
                best.setdefault(s.key, s)
        fit_ = sum(self.width(s) for s in best.values())
        if n > fit_ and not said:         # more of them don't get done sooner, they only wait for each other
            n, note = fit_, note or f"Only {fit_}, because the person's computers can't run more at the same time."
        out = []
        for _ in range(n):
            s = min(best.values(), key=lambda s: (s.taken + 1) / self.width(s))
            s.taken += 1
            out.append(s)
        return out, note

    # --- the memory of this computer ------------------------------------------------------------------

    def fits(self):
        """(how many answers at a time every AI that may be used here can write, how much each remembers)"""
        if getattr(self, "_fits", None):
            return self._fits
        self._fits = 1, localai.CTX
        here = [s for s in self.seats if s.here]
        used = {max(here, key=lambda s: s.score(k)).model for k in strengths.KINDS} if here else set()
        if self.at_home:
            used.add(self.lead.model)
        entries = [ratings._entry(m, catalog.load(refresh=False)) or ratings._by_size(m) for m in used]
        if not used or None in entries:
            return self._fits         # nothing is known about one of them
        with remote.at(None):
            specs = hardware.detect(paths.root(), local=True)

        def many(ctx):
            return fit.together([(e, catalog.estimated_size(e)) for e in entries], specs, ctx)
        small, big = many(localai.CTX), many(localai.MORE)
        self._fits = (big, localai.MORE) if big >= min(4, small) else (small, localai.CTX)
        return self._fits

    def several(self):
        """Whether more agents than one come: the person said so, or the manager starts others right after."""
        now = next((m for m in reversed(self.lead.brain.messages) if m.get("calls")), {}).get("calls") or []
        return (self.wanted("code") or 1) > 1 or sum(c["name"] == "agents_start" for c in now) > 1

    def ready(self, picked):
        """Before the first agents work on this computer: a runner that answers several at once."""
        with self.setting:
            if self.runner or not any(s.here for s in picked):
                return
            if any(m.seat.here and m.group in self.working for m in self.members[1:]):
                return                    # one is in the usual runner: both runners at once fill the memory
            n, self.space = self.fits()
            if (n > 1 and (len(picked) > 1 or self.groups or self.several()) and not ollama.MANUAL) and ollama.binary():
                try:
                    self.lead.brain.status("Getting ready for several agents")
                    ollama.start_crew(n)
                    self.runner = n
                    self.gates.pop("here", None)
                    if self.at_home:
                        self.lead.brain.room = self.space
                    for m in self.members:
                        if m is not self.lead and m.seat.here:
                            m.brain.room = self.space
                except (ollama.OllamaError, OSError):
                    ollama.stop_crew()    # then they take turns

    def stream(self, me):
        key, here = (self.lead_key, self.at_home) if me is self.lead else (me.seat.key, me.seat.here)

        def stream(conn, model, system, messages, tools, event, cancelled, ctx=None):
            with self.changed:
                gate = self.gates.get(key)
                if gate is None:
                    n = (self.runner or 1) if key == "here" else AT_ONCE if conn["kind"] != "local" else 1
                    gate = self.gates[key] = Gate(n)
            if gate.full():
                self.now(me, "waiting for its turn, another one is thinking")
            try:
                with gate.turn(cancelled, lambda: not self.aside and bool(self.person_waits(me))), \
                        ollama.crew() if here and self.runner else contextlib.nullcontext():
                    self.now(me, "reading")
                    return providers.stream(conn, model, system, messages, tools, event, cancelled, ctx)
            except Left:              # (the manager: team_wait gives it what the person wrote)
                return {"role": "assistant", "text": "", "calls": [{"id": "wait_" + uuid.uuid4().hex[:8], "name": "team_wait", "args": {}}]}
        return stream

    # --- the person writes while agents work ----------------------------------------------------------------

    def hear(self, m):
        """From the window: a message the person sent. True when the manager answers it while its agents go on. It
        says so with event("person", m) when it does."""
        with self.changed:
            if self.closed or not self.working:
                return False
            if m.get("taken"):
                return True           # (it's being answered; the window just hasn't heard so yet)
            self.said.append(m)
            self.changed.notify_all()
            return True

    def unhear(self, m):
        """The person took it back."""
        with self.changed:
            self.said = [x for x in self.said if x is not m]

    def person_waits(self, me):
        if me is self.lead and self.said and self.working:
            return "(The person wrote something. The agents go on working. Answer the person now." + (
                f" How far the agents are:\n{self.how_far()}" if me.brain.company else "") + ")"
        return None

    def person_said(self, me):
        if me is not self.lead:
            return None
        with self.changed:
            if not self.said or not self.working:
                return None           # (without agents at work the window sends it as usual)
            m = self.said.pop(0)
            m["taken"] = True
        new = {"role": "user", "text": m["text"], "files": m["files"]}
        self.event("person", (m, new))
        self.aside = not me.brain.company
        return new

    def how_far(self):
        """What the agents did so far, from their steps."""
        out = []
        for m in [m for m in self.members[1:] if m.group in self.working][:12]:
            calls = {c["id"]: c for x in m.messages for c in x.get("calls") or []}
            steps = [(calls[x["id"]], x) for x in list(m.messages) if x["role"] == "tool" and x["id"] in calls]
            rows = []
            for c, x in steps[-6:]:
                what = next((str(c["args"][k]) for k in ("command", "path", "folder", "query", "target", "message") if c["args"].get(k)), "")
                rows.append(f"  - {c['name']}: {' '.join(what.split())[:160]}" + (
                    f" → didn't work: {' '.join(x['text'].split())[:200]}" if x.get("error") else " → worked"))
            task = next((x["text"] for x in m.messages if x["role"] == "user"), "")
            out.append(f"{m.name}, at work for {max(1, round((time.monotonic() - m.since) / 60))} minutes, {len(steps)} steps so far. "
                       f"Now: {'reading what it needs for its next step' if m.does == 'reading' else m.does or 'starting'}.\n  Its task: {self.cut(' '.join(task.split()), 500)}" + ("\n  Its last steps:\n" + "\n".join(rows) if rows else ""))
        return "\n".join(out) or "(none at work)"

    def short(self, messages):
        """The end of the chat with the person, without tools: what the manager reads to answer in between."""
        out, room = [], 6000
        for m in reversed(messages):
            text = (m.get("text") or "").strip()
            if m["role"] == "tool" or not text and not m.get("files"):
                continue
            text = text if len(text) <= 1500 else text[:750] + " … " + text[-750:]
            room -= len(text)
            if out and room < 0:
                break
            out.append({"role": m["role"], "text": text, **({"files": m.get("files") or []} if m["role"] == "user" else {"calls": []})})
        while len(out) > 1 and out[-1]["role"] != "user":
            out.pop()
        return out[::-1]

    def own_place(self):
        """Whether the manager can answer on the processor while the agents have the graphics card or the runner."""
        with self.changed:
            busy = [m for m in self.members[1:] if m.group in self.working and m.seat.here]
        if not busy or not self.at_home or self.runner or any(m.model == self.lead.model for m in busy):
            return False
        try:
            with remote.at(None):
                specs = hardware.detect(paths.root(), local=True)
                have = {n: c for n, _, c in connections.local_models()}

            def entry(model):
                e = ratings._entry(model, catalog.load(refresh=False)) or ratings._by_size(model)
                return e, catalog.estimated_size(e)
            others = [(*entry(n), coding.memory(n, have.get(n) or localai.CTX) or localai.CTX) for n in {m.model for m in busy}]
            if vm.running():
                specs = copy.copy(specs)
                specs.ram_total -= 4 * hardware.GB
            # (once it's loaded, what it needs isn't free any more, it has it)
            there = self.lead.model in {m.get("name") for m in ollama.call("/api/ps").get("models") or []}
            return fit.beside(*entry(self.lead.model), READS, others, specs, specs.ram_total if there else free_memory())
        except (ollama.OllamaError, OSError, ValueError, TypeError, AttributeError, KeyError):
            return False

    def answer_aside(self, messages, event, cancelled):
        """The manager's answer to what the person wrote in between, or the tool call it makes for it."""
        lead = self.lead
        tools = [{**t, "description": "Pass on to a working agent what the person just wants changed or added. Not for questions."}
                 if t["name"] == "team_send" else t for t in self.tools(lead) if t["name"] in ("team_send", "agents_stop")]
        at = max(i for i, m in enumerate(messages) if m["role"] == "user")
        view = self.short(messages[:at + 1]) + [           # (and what a tool said to it in this answer)
            {**m, "calls": m.get("calls") or []} if m["role"] == "assistant" else m for m in messages[at + 1:]]
        system = ASIDE.format(work=self.how_far())
        if self.own_place():
            token = providers.beside.set(True)
            try:
                with providers.thinking("quick"):
                    return providers.stream(lead.conn, lead.model, system, view, tools, event, cancelled, READS)
            finally:
                providers.beside.reset(token)
        with self.changed:
            gate = self.gates.get(self.lead_key)
        if gate and gate.full():
            event("status", "There's only room for one AI at a time, so your answer comes after the agent's step. " + self.brief())
        with providers.thinking("quick"):       # (with the memory it has anyway: another size would load it again)
            return self.stream(lead)(lead.conn, lead.model, system, view, tools, event, cancelled, lead.brain.room or lead.brain.ways[3] or READS)

    def brief(self):
        """In a few words, for the window, while the manager can't answer yet."""
        return " ".join(f"{m.name}: {m.does or 'starting'}." for m in self.members[1:] if m.group in self.working and m.state == "working")[:300]

    def halt(self, me, a):
        name = str(a.get("name") or "").strip()
        m = self.find(me, name) if name else None
        if name and m is None:
            return f"There's no one called that. You have: {self.team_text(me)}.", True
        with self.changed:
            gids = [m.group] if m else list(self.working)
            stop = [x for x in self.members[1:] if x.group in gids and x.group in self.working]
            for x in stop:
                x.halt = True
            self.changed.notify_all()
        return f"Stopped: {', '.join(x.name for x in stop)}." if stop else "None of them is working."

    # --- messages ------------------------------------------------------------------------------------------

    def send(self, me, to, text):
        m = self.find(me, to)
        if m is None:
            return f"There's no one called that, so nobody got this. You can only write to: {self.team_text(me)}." + (
                " If it's still to be done, tell one of them, or start another one with agents_start." if me is self.lead else ""), True
        if self.aside and me is self.lead and m.group in self.working and self.has(m, text):
            return f"{m.name} has that task already and is working on it, so nothing was sent. Answer the person in words.", True
        out = super().send(me, m.name, text)
        if isinstance(out, str):
            me.wrote.add(m)
        return out

    def has(self, m, text):
        """Whether this only says again what the agent is working on."""
        words = lambda t: set(re.findall(r"\w{3,}", t.lower()))  # noqa: E731
        new, task = words(text), words(" ".join(x["text"] for x in m.messages if x["role"] == "user"))
        return len(new) >= 8 and len(new & task) >= 0.85 * len(new)

    @property
    def most(self):
        return team.MOST + 10 * len(self.members)

    def deliver(self, me, to, text):
        if self.lead in (me, to):
            if to.group not in self.working:
                to.halt = False       # it was stopped, and gets something new to do
            return super().deliver(me, to, text)
        self.event("crew", (me.group, "note", f"💬 {me.name} → {to.name}: {text}"))
        with self.changed:
            to.inbox.append((me, text))
            if to.state == "idle" and not self.over() and to.group not in self.working:
                to.state = "working"
                threading.Thread(target=self.work, args=(to,), daemon=True).start()
            self.changed.notify_all()

    def reply(self, me, to, text):
        """An answer wakes nobody up: two could go on answering each other forever."""
        if to is self.lead:
            return super().deliver(me, to, text)
        with self.changed:
            if to.state != "idle":
                to.inbox.append((me, text))
                self.changed.notify_all()

    def busy(self, me):
        if me is self.lead:
            return list(self.working.values()) + [m.name for m in me.wrote if m.group not in self.working
                                                  and (m.state == "working" or m.inbox)]
        return [m.name for m in me.wrote if m.state == "working"]

    def unfinished(self, me):
        return me is self.lead and not self.over() and bool(me.inbox or self.busy(me))

    def heard(self, me, kind, data):
        if self.over():
            return
        if kind == "call":
            me.does = f"doing {data['name']}"
            self.event("crew", (me.group, "call", (me.name, data)))
        elif kind == "status":
            self.now(me, data)
        elif kind != "result":
            super().heard(me, kind, data)

    def now(self, me, text):
        if me is not self.lead and not self.over():
            me.does = text
            self.event("crew", (me.group, "now", (me.name, text)))

    # --- files --------------------------------------------------------------------------------------------

    def claim(self, me, path):
        if me is self.lead:
            return None
        with self.changed:
            who, turn = self.owners.get(path, (me, me.turn))
            if who is not me and who.turn == turn and who.state != "idle":
                return (f"Nothing was changed: {who.name} is working on that file now. Leave it alone, or tell {who.name} "
                        "with team_send what you need there.")
            self.owners[path] = (me, me.turn)

    # --- a group at work --------------------------------------------------------------------------------

    def share_out(self, me, a):
        parts = a["parts"]
        if isinstance(parts, str):
            parts = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line) for line in parts.split("\n")]
        parts = [str(p).strip() for p in parts if str(p).strip()] if isinstance(parts, list) else []
        if not parts:
            return "There are no parts in it. Give a list of texts.", True
        me.plan = str(a["shared"]), parts
        return "It's shared out. End your message now, in a few words. The results come to you."

    def work_on(self, gid, group, task):
        try:
            text, failed = self.together(group, task)
            if len(group) > 1 and not failed:
                text = self.checked(group, task, text)
        except providers.Cancelled:
            if self.over():
                return
            text, failed = "It was stopped, because the person wanted that.", True
        except Exception as e:  # noqa: BLE001 — the manager is told
            text, failed = f"It didn't work: {e}", True
        text += self.lead.brain.package_facts()
        head, title = group[0], self.working[gid]
        self.event("crew", (gid, "done", (not failed, text)))
        lead = self.lead.brain
        no = head.brain.may_tell(self.lead.name, lead.company, text) if lead.company and not failed else None
        with self.changed:
            self.lead.inbox.append((head, f"{title}: {'failed. ' if failed else 'done. '}" + (
                self.cut(text) if not no else f"The answer wasn't passed on. {no}")))
            self.working.pop(gid, None)
            self.changed.notify_all()

    @staticmethod
    def cut(text, most=CLIP):
        return text if len(text) <= most else text[:most] + "…"

    def job(self, me, text, fresh=True):
        """One agent does one thing. (its answer, whether it failed)
        Where only one can write at a time, the next one starts after it: taking turns at every step, each of
        them would have the AI read its whole chat again."""
        if me.seat.company or me.seat.here and (self.runner or 1) > 1:
            return self._job(me, text, fresh)
        with self.changed:
            gate = self.gates.setdefault("job " + me.seat.key, Gate(1))
        if gate.full():
            self.now(me, "waits until another one is done")
        with gate.turn(me.brain.cancelled):
            return self._job(me, text, fresh)

    def _job(self, me, text, fresh):
        with self.changed:
            while me.state != "idle":
                if self.over():
                    raise providers.Cancelled()
                self.changed.wait(0.3)
            if me.brain.cancelled():
                raise providers.Cancelled()
            me.state, me.turn = "working", me.turn + 1
            me.asked_by, me.wrote = [], set()
            if fresh:
                me.messages = []
        try:
            with self.where(me):
                out = self.think(me, text)
            if self.over():
                raise providers.Cancelled()
            for to in me.asked_by:
                if not out[1]:
                    self.reply(me, to, self.cut(out[0]))
            return out
        finally:
            with self.changed:
                me.state = "idle"
                if any(m is self.lead for m, _ in me.inbox) and not self.over():
                    me.state = "working"      # the manager wrote in the last moment
                    threading.Thread(target=self.work, args=(me,), daemon=True).start()
                self.changed.notify_all()

    def together(self, group, task, depth=0):
        """The agents of a group do a task. (what the first one says about it, whether it failed)"""
        head, gid = group[0], group[0].group
        if len(group) == 1:
            return self.job(head, task)
        head.leads, head.plan = True, None
        try:
            text, failed = self.job(head, PLAN.format(
                task=task, n=len(group), me=head.name, most=min(len(group) * 3, 40),
                names=self.cut(", ".join(m.name for m in group), 600)))
        finally:
            head.leads = False
        if not head.plan:
            return text, failed           # it did it alone
        shared, parts = plan = head.plan
        self.event("crew", (gid, "parts", (len(parts), [self.cut(" ".join(p.split()), 200) for p in parts])))
        done, lock = [None] * len(parts), threading.Lock()
        if len(group) >= 2 * len(parts) and depth + 1 < DEEP and len(parts) > 1:
            size = len(group) / len(parts)
            teams = [group[round(i * size):round((i + 1) * size)] for i in range(len(parts))]
        else:
            teams = [[m] for m in group[:len(parts)]]
        waiting = list(range(len(teams), len(parts)))
        first = {i: t[0].name for i, t in enumerate(teams)}

        def tell(i):
            others = "\n".join(f"- {first.get(k, 'later')}: {self.cut(' '.join(p.split()), 150)}"
                               for k, p in enumerate(parts) if k != i)
            return PART.format(task=self.cut(task, 4000), shared=shared, part=parts[i], others=self.cut(others, 3000) or "- none")

        def go(members, i):
            while i is not None:
                for _ in range(2):        # (a hiccup of one AI shouldn't cost the whole thing)
                    text, bad = self.together(members, tell(i), depth + 1)
                    if not bad:
                        break
                done[i] = ("It failed: " if bad else "") + text
                self.event("crew", (gid, "part", (members[0].name, not bad, self.cut(text, 600))))
                with lock:
                    i = waiting.pop(0) if waiting else None
        with ThreadPoolExecutor(len(teams)) as many:
            for f in [many.submit(go, t, i) for i, t in enumerate(teams)]:
                f.result()
        head.plan = plan
        room = max(300, min(CLIP, 12000 // len(parts)))
        return self.job(head, JOIN.format(task=task, shared=shared, results="\n\n".join(
            f"{i + 1}. {self.cut(' '.join(p.split()), 200)}\n→ {self.cut(d, room)}" for i, (p, d) in enumerate(zip(parts, done)))))

    def checked(self, group, task, text):
        """Another agent looks at the result, and the first one fixes what it finds."""
        head, other = group[0], group[1]
        self.event("crew", (head.group, "note", f"{other.name} checks the result"))
        found, failed = self.job(other, CHECK.format(task=task, result=self.cut(text)))
        if failed or re.match(r"\W*ok\b", found, re.I) and len(found) < 200:
            return text
        self.event("crew", (head.group, "note", f"{other.name} found: {found}"))
        better, failed = self.job(head, FIX.format(task=task, result=self.cut(text), who=other.name, found=self.cut(found)))
        return text if failed else better
