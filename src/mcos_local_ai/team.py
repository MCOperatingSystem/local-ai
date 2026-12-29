# SPDX-License-Identifier: GPL-3.0-or-later
"""Several AIs that work on one chat together, each where its model runs: a ChatGPT plan, an API key,
this computer, the home PC, someone else's PC that shares its AI. The person talks with one of them,
the lead. All of them can send each other messages and work at the same time.

Every one is an assistant.Assistant of its own, with its own tools and its own checks:

* What an own AI writes to one that runs elsewhere is checked like anything else that leaves the
  computer (Assistant.may_tell): passwords become stand-ins, and the overseers decide.
* An own AI that gets work from an online one doesn't have full autonomy for it, and overseers by
  that maker don't count (Assistant.under). Otherwise an online AI could have it do what it may not
  do itself. The answer to something it asked for itself is only information, like a web page.
* Teammates have no part in private chats and only read pages in the browser, without clicking."""

import threading
import time

from . import assistant, catalog, coding, config, connections, localai, overseers, providers, remote

EVERY = 5                     # seconds between two times the window is told how far a text is
MOST = 60                     # messages in one answer: two AIs could thank each other forever


def places():
    """[(key, record or None, name)] of the computers whose own AI can be in a team."""
    return [("here", None, "This PC")] + [(remote.key(r), r, str(r.get("name") or "Home PC"))
                                          for r in remote.computers()]


def options():
    """What can be picked: [(pick, group, label)]. A pick is [connection, model, place]; without a
    model it's the best one that's there."""
    out = []
    with remote.at(None):
        out += [(["local", n, "here"], "On this PC", lab) for n, lab, _ in connections.local_models()]
    out += [(["local", "", key], "On another PC", f"The AI on {name}")
            for key, record, name in places() if record]
    for c in connections.saved():
        out += [([c["id"], m["id"], ""], c.get("name") or "Online", m.get("name") or m["id"])
                for m in c.get("models") or []]
    return out


def best():
    """The model to use on another computer: one that was set up from here, else its biggest."""
    there = [m for m in assistant.ollama.model_list()
             if not assistant.ollama.is_cloud(m["name"]) and connections.is_chat_model(m["name"])
             and not catalog.is_image_model(m["name"])]
    names = {m["name"] for m in there}
    known = next((n for n, _, _ in connections.local_models() if n in names), None)
    if known:
        return known
    small = {o.tag for o in overseers.OVERSEERS}
    there = [m for m in there if m["name"] not in small]
    if not there:
        raise providers.ProviderError(f"There's no AI on {remote.name()} yet.")
    return max(there, key=lambda m: m.get("size") or 0)["name"]


REPORT = ("(Note from MCOS AI: your last message was empty, and nobody sees your steps. If something of the task isn't done yet, do it now. "
          "Then say in a few sentences what's there, in which folder, and what doesn't work or is missing. Say only what you saw.)")


class Member:
    def __init__(self, name, conn, model, brain, place=None, away=False):
        self.name, self.conn, self.model, self.brain = name, conn, model, brain
        self.place, self.away = place, away       # away: `place` says where, not the person's switch
        self.inbox, self.asked_by, self.state = [], [], "idle"
        self.messages, self.doing = [], None      # doing: the tool call it's at
        self.pace = {}                            # for providers.hurried
        self.at = ["", 0, 0]                      # (thinking or text, how many letters, when the window was told)
        self.group, self.wrote = 0, set()         # for crew.py
        self.halt, self.since, self.does = False, 0, ""       # stopped alone; when it began, what it's at

    def makers(self):
        """Who may be behind it. Never empty, so that an unknown one counts too."""
        return overseers.makers(self.conn, self.model) | {"?"}


def _name(conn, place, taken):
    """What the others call it: short, because small AIs have to write it."""
    if conn["kind"] == "local":
        name = place
    else:
        name = "ChatGPT" if conn["kind"] == "chatgpt" else conn.get("name") or "Online AI"
    out, n = name, 2
    while out.lower() in taken:
        out, n = f"{name} {n}", n + 1
    taken.add(out.lower())
    return out


class Team:
    """The AIs of one answer. lead: the Assistant the person talks with. picks: see options().
    make(name): an Assistant for a teammate. event("team", (name, what, data)) is for the window.
    memory: what the teammates remember of this chat, kept by the caller."""

    def __init__(self, lead, conn, model, picks, make, event, cancelled, memory):
        self.event, self.stopped, self.memory = event, cancelled, memory
        self.changed, self.closed, self.count = threading.Condition(), False, 0
        taken, where = set(), {k: (r, n) for k, r, n in places()}
        now = remote.active()
        self.lead = Member(_name(conn, str(now.get("name") or "Home PC") if now else "This PC", taken),
                           conn, model, lead)
        self.lead.state = "working"
        lead.team, lead.me = self, self.lead
        self.members = [self.lead]
        for cid, mid, key in picks:
            c = connections.get(cid)
            if c is None or key and key not in where:
                continue                  # it isn't connected any more
            record, place = where.get(key, (None, ""))
            name = _name(c, place, taken)
            brain = make(name)
            m = Member(name, c, mid, brain, record, bool(key))
            old = memory.setdefault(f"{cid} {mid} {key}", {"messages": [], "allowed": set(), "under": set()})
            # (a stopped one may still be writing into its old list)
            m.messages = old["messages"] = list(providers.repair(old["messages"]))
            brain.allowed, brain.under = old["allowed"], old["under"]
            brain.team, brain.me, brain.cancelled = self, m, self.over
            brain.person, brain.guard = lambda: lead.messages, assistant.guard.Guard(lead.guard.chat)
            with self.where(m):
                brain.company = connections.company(c, mid)
            self.members.append(m)

    def where(self, m):
        return remote.at(m.place) if m.away else _nowhere()

    def over(self):
        return self.closed or self.stopped()

    def close(self):
        """The lead is done, so everyone is."""
        with self.changed:
            self.closed = True
            self.changed.notify_all()

    # --- what the AIs see ---------------------------------------------------------------------

    def tools(self, me):
        others = "; ".join(f"\"{m.name}\" (runs "
                           + (f"at {m.brain.company}: tell it only what it needs, nothing private"
                              if m.brain.company else "at the person's home") + ")"
                           for m in self.mates(me)[:30])
        return [
            assistant._tool("team_send", f"Write to another AI in your team: {others}. It has the same tools "
                            "as you, but doesn't see this chat, so say everything it needs. If it "
                            "isn't busy, it starts working on it at once, while you go on. Its "
                            "answer comes with team_wait. Use it to share out work, get a second "
                            "opinion or have something checked. Never let two change the same "
                            "file.", ["to", "message"],
                            to=("string", "Its name"), message=("string", "The task or message")),
            assistant._tool("team_wait", "Wait until an AI in your team writes to you, and read it. Call it "
                            "again when you wait for more than one.", [])]

    def about(self, me):
        if me is self.lead:
            return ("\n\nOther AIs work with you on this chat: " + ", ".join(f'"{m.name}"' for m in self.mates(me)) +
                    ". When the person wants one of them to do something, don't do it yourself: give it the task with "
                    "team_send, get its answer with team_wait, and then answer the person.")
        return (f"\n\nYou're \"{me.name}\", one of several AIs that work together. The person talks with "
                f"\"{self.lead.name}\", not with you. You get messages from the other AIs, and your "
                "last message goes back to whoever wrote to you: say briefly what you did or found, "
                "and where the files are.")

    # --- messages -------------------------------------------------------------------------------

    most = MOST

    # (what a team with a manager does differently, see crew.py)
    aside = False

    def mates(self, me):
        """Who it can write to."""
        return [m for m in self.members if m is not me]

    def only(self, me, tools):
        """The tools this one gets."""
        return tools

    def claim(self, me, path):
        """None when it may change this file now, else what to tell it."""
        return None

    def unfinished(self, me):
        """Whether it has to wait for others before its answer can end."""
        return False

    def person_waits(self, me):
        """What to tell it when it should stop waiting, because the person wrote something."""
        return None

    def person_said(self, me):
        """What the person wrote while it works, as a message, or None."""
        return None

    def stream(self, me):
        """What it answers with."""
        return providers.stream

    def busy(self, me):
        """Who may still write to it."""
        return [m.name for m in self.members if m is not me and (m.state == "working" or m.inbox)]

    def reply(self, me, to, text):
        self.deliver(me, to, text)

    def find(self, me, name):
        want = name.strip().strip("\"'").lower()
        others = [m for m in self.members if m is not me]
        return next((m for m in others if m.name.lower() == want), None) or next(
            (m for m in others if want and (want in m.name.lower() or m.name.lower() in want)), None)

    def send(self, me, to, text):
        m = self.find(me, to)
        if m is None:
            return ("There's no one called that. Your team: "
                    + ", ".join(x.name for x in self.members if x is not me)), True
        with self.changed:
            self.count += 1
            if self.count > self.most:
                return "That's enough messages for this answer. Finish with what you have.", True
        if m.brain.company and (no := me.brain.may_tell(m.name, m.brain.company, text)):
            return no, True
        if me.brain.company or me.brain.under:
            m.brain.under |= me.brain.under | (me.makers() if me.brain.company else set())
        self.deliver(me, m, text)
        return f"{m.name} got it." + ("" if m is self.lead else " Its answer comes with team_wait.")

    def deliver(self, me, to, text):
        self.event("team", (me.name, "message", (to.name, text)))
        with self.changed:
            to.inbox.append((me, text))
            if to is not self.lead and to.state == "idle" and not self.over():
                to.state = "working"
                threading.Thread(target=self.work, args=(to,), daemon=True).start()
            self.changed.notify_all()

    def take(self, me):
        """The messages that came for this one, as text ("" for none)."""
        with self.changed:
            mail, me.inbox = me.inbox, []
            me.asked_by += [m for m, _ in mail if m not in me.asked_by]
        return "\n\n".join(f"Message from {m.name} (an AI in your team, not the person):\n{text}"
                           for m, text in mail)

    def news(self, me):
        """What came while it worked, under the result of its last tool."""
        mail = self.take(me)
        return "\n\n" + mail if mail else ""

    def wait(self, me):
        said = None
        with self.changed:
            me.state = "waiting"
            self.changed.notify_all()
            try:
                while not me.inbox:
                    if me.brain.cancelled():
                        raise providers.Cancelled()
                    busy = self.busy(me)
                    if not busy:
                        return ("Nobody in your team is working on anything now, so nothing will come. "
                                "Go on with what you have.")
                    if note := self.person_waits(me):
                        return note
                    if busy != said:
                        said = busy
                        me.brain.status(f"Waiting for {' and '.join(busy)}")
                    self.changed.wait(0.3)
            finally:
                me.state = "working"
        return self.take(me)

    # --- a teammate at work, in a thread of its own ------------------------------------------------

    def work(self, me):
        try:
            with self.where(me):
                while True:
                    with self.changed:
                        if self.over() or not me.inbox:
                            return
                    me.asked_by = []
                    self.one(me, self.take(me))
        except providers.Cancelled:
            pass
        finally:
            with self.changed:
                me.state = "idle"
                again = bool(me.inbox) and not self.over()
                if again:                 # something came in the last moment
                    me.state = "working"
                    threading.Thread(target=self.work, args=(me,), daemon=True).start()
                self.changed.notify_all()

    def one(self, me, text):
        self.event("team", (me.name, "working", text))
        answer, failed = self.think(me, text)
        if self.over():
            return
        self.event("team", (me.name, "done", (not failed, answer)))
        for to in me.asked_by:
            no = None if failed or not to.brain.company else me.brain.may_tell(
                to.name, to.brain.company, answer)
            self.reply(me, to, answer if not no else
                       f"({me.name} is done, but its answer wasn't passed on. {no})")

    def think(self, me, text):
        """Has it answer this. (its answer, whether it failed)"""
        me.messages.append({"role": "user", "text": text, "files": [], "checked": True, "from": "team"})
        try:
            ctx = None
            if me.conn["kind"] == "local":
                if not me.model:
                    me.brain.status(f"Looking for {me.name}'s AI")
                    if not assistant.ollama.running():
                        assistant.ollama.start(me.brain.status)
                    me.model = best()
                known = [c for n, _, c in connections.local_models() if n == me.model]
                ctx = known[0] if known else localai.CTX
            hurry = providers.hurried.set(me.pace)
            try:
                for _ in range(2):
                    me.brain.ask(me.conn, me.model, assistant.system_prompt(False) + self.about(me), me.messages,
                                 lambda kind, data: self.listen(me, kind, data), ctx, self.stream(me))
                    if said := me.messages[-1]["text"].strip():
                        return said, False
                    me.messages.append({"role": "user", "text": REPORT, "files": [], "checked": True, "from": "team"})
            finally:
                providers.hurried.reset(hurry)
            return f"{me.name} stopped without saying what it did, so don't count on anything being done. {coding.did(me.messages)}", True
        except providers.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 — the one who asked is told
            return f"{me.name} couldn't do it: {e}", True

    def listen(self, me, kind, data):
        """heard(), and now and then how far it is with a long text or thought."""
        if kind in ("thinking", "text"):
            now = time.monotonic()
            if me.at[0] != kind:
                me.at = [kind, 0, now]
            me.at[1] += len(data)
            if now - me.at[2] >= EVERY:
                me.at[2] = now
                self.now(me, f"{'thinking' if kind == 'thinking' else 'writing'}, about {max(1, me.at[1] // 6)} words so far")
        elif kind in ("call", "message"):
            me.at = ["", 0, 0]
        if kind == "call":
            me.doing = data
        elif kind == "result" and me.doing and not self.over():
            self.lead.brain.log(what="step", who=me.name, name=me.doing["name"], args=me.doing["args"],
                                text=data["text"], error=data["error"])
        self.heard(me, kind, data)

    def now(self, me, text):
        """What it's at, for the window."""
        if not self.over():
            self.event("team", (me.name, "status", text))

    def heard(self, me, kind, data):
        """What happens inside a teammate, as far as the person should see it."""
        if self.over():
            return
        if kind == "declined":
            self.event(kind, (data[0], f"({me.name}) {data[1]}"))
        elif kind in ("stuck", "machine"):
            self.event(kind, data)
        elif kind in ("call", "status", "result"):
            self.event("team", (me.name, kind, data))


class _nowhere:  # noqa: N801
    """The person's own switch decides where local models run (the lead, and online AIs)."""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def watched(picks):
    """The makers of the AIs in a team, for the overseers they need: [set]. An own one may get work
    from any online one, so its overseers can't be by their makers either."""
    online, own = set(), []
    for cid, model, _ in picks:
        if conn := connections.get(cid):
            who = overseers.makers(conn, model)
            if cid == "local":
                own.append(who)
            else:
                online |= who
    return ([online] if online else []) + [o | online for o in own]


def full():
    """Whether the person switched on full autonomy for their own AIs."""
    return config.load().get("full_autonomy") is True
