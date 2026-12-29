# SPDX-License-Identifier: GPL-3.0-or-later
"""More of what the assistant can do (a part of assistant.Assistant): remember things, look into
projects, make things that open beside the chat, office files, research, skills, scheduled tasks and
connectors. The rules about what needs a yes are the same as for its other tools."""

import base64
import datetime
import json
import os
import re

from . import (artifacts, builds, coding, compact, connections, connectors, export, github_tools, guard, memory, office, projects, providers,
               research, schedule, skills)


def _tool(name, description, required=(), /, **props):
    return {"name": name, "description": description, "parameters": {
        "type": "object", "required": list(required),
        "properties": {k: {"type": t, "description": d} for k, (t, d) in props.items()}}}


MEMORY_TOOLS = [
    _tool("remember", "Keep one fact about the person for all later chats: when they ask for it, or when they say "
          "something lasting about themselves or how they like things. Never passwords.", ["text"],
          text=("string", "One short sentence")),
    _tool("forget", "Drop something you remember.", ["id"], id=("string", "The [id] in front of it")),
]
SEARCH_CHATS = _tool("search_chats", "Search the person's earlier chats with you. Use it when they mention something "
                     "from before.", ["query"], query=("string", "A few words that came up in it"))
PROJECT_TOOL = _tool("project_files", "Look things up in this project's files.", [],
                     search=("string", "Words to look for"), name=("string", "Read this file"),
                     page=("integer", "Part of a long file, from 1"))
MAKE_TOOLS = [
    _tool("artifact", "Make something that opens beside the chat, where the person can use, change and save it. Use it "
          "for small apps, games, calculators, dashboards and charts (kind app), diagrams, and longer texts they'll keep "
          "(kind document). The same title makes a new version. Never drawings or other art.",
          ["title", "kind", "content"], title=("string", "A short name"),
          kind=("string", "app, diagram, document or code"),
          content=("string", "app: one complete HTML page with its CSS and JavaScript inside; it has no internet, but "
                   "Chart.js loads from /lib/chart.js. diagram: Mermaid. document: Markdown")),
    _tool("artifact_edit", "Change one part of something you made with artifact.", ["title", "old", "new"],
          title=("string", "Its title"), old=("string", "The exact text to replace; it must be in there exactly once"),
          new=("string", "The new text")),
    _tool("artifact_read", "Read something that was made with artifact, with the errors it had. Without a title: list "
          "them.", [], title=("string", "Its title"), page=("integer", "Part of a long one, from 1")),
    _tool("make_document", "Make a Word, PowerPoint, Excel or PDF file on the person's computer. The name's ending "
          "decides: .docx and .pdf take Markdown. .pptx takes Markdown, where every \"# Title\" starts a slide. .xlsx "
          "takes CSV rows; \"## Name\" starts a sheet, =SUM(B2:B9) is a formula, and a line \"chart: bar | Title | "
          "A1:B9\" (or line, pie) adds a chart.", ["path", "content"],
          path=("string", "e.g. ~/Documents/Plan.docx"), content=("string", "Everything in it")),
]
RESEARCH_TOOL = _tool("deep_research", "Look a big question up on many websites and write a report with sources. Takes "
                      "several minutes: only when they want something researched thoroughly, else use web_search.",
                      ["question"], question=("string", "The whole question, with everything that matters for it"))
USE_SKILL = _tool("use_skill", "Read one of your skills before you do that kind of task.", ["name"],
                  name=("string", "The skill's name"))
SAVE_SKILL = _tool("save_skill", "Write down how to do a kind of task, when the person wants you to always do it that "
                   "way.", ["name", "when", "steps"], name=("string", "A short name"),
                   when=("string", "When to use it, in one sentence"), steps=("string", "What to do, as Markdown"))
SCHEDULE_TOOLS = [
    _tool("schedule_task", "Do something by yourself later or again and again, like a news summary every morning. The "
          "answer comes as a new chat. The computer has to be on.", ["name", "task", "repeat", "time"],
          name=("string", "A short name"), task=("string", "Everything you'll need to know then"),
          repeat=("string", ", ".join(schedule.REPEAT)), time=("string", "Like 08:30"),
          day=("string", "once: like 2026-12-31. weekly: like monday. monthly: 1 to 31")),
    _tool("scheduled_tasks", "List the scheduled tasks, or remove one.", [], remove=("string", "The id of one to remove")),
]
CONNECTOR_TOOLS = [
    _tool("connector_tools", "List what a connector can do. Do this before you use it.", ["connector"],
          connector=("string", "Its name")),
    _tool("connector_use", "Use one of a connector's tools.", ["connector", "tool"],
          connector=("string", "Its name"), tool=("string", "The tool's name"),
          arguments=("object", "What connector_tools says it takes")),
]
SEEN = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"}
AWAY = ("This needs the person's yes, and they aren't there now. Nothing was done. Do the rest, and write in your answer "
        "what's missing.")


class Extras:
    coding = safe = False
    unattended = None             # the scheduled task it does by itself (schedule.py)
    made_now = None               # what the tool that runs now made: an artifact's id
    _more = None
    ways = None                   # (stream, connection, model, context) that answers now
    faults = staticmethod(lambda aid: [])         # the errors of an artifact that's open (the window sets it)

    def chat(self):
        return self.guard.chat

    def log(self, **row):
        """Kept with the chat for when the person exports it (export.py). Never for a private one."""
        if not self.private:
            export.log(self.chat(), len(self.chat()["messages"]), **row)

    def project(self):
        pid = self.chat().get("project")
        return projects.load(pid) if pid else None

    def more_tools(self):
        """Looked up once for each answer."""
        if self._more is None:
            self._more = []
            if not self.private and self.person is None:          # (teammates get their work from the lead)
                p, on = self.project(), memory.load()["on"]
                self._more = (
                    (MEMORY_TOOLS if on else [])
                    + ([SEARCH_CHATS] if on and not self.company else [])
                    + ([PROJECT_TOOL] if p and projects.has_long_files(p) else [])
                    + MAKE_TOOLS + [RESEARCH_TOOL]
                    + ([USE_SKILL] if skills.every() else []) + [SAVE_SKILL]
                    + ([] if self.unattended else SCHEDULE_TOOLS)
                    + (CONNECTOR_TOOLS if self.connected() else []))
        return self._more

    @staticmethod
    def connected():
        return [c for c in connectors.every() if c.get("tools") and c.get("on") is not False]

    def whole(self, system):
        """The rules, and what this chat's AI knows on top: skills, connectors, the project, memory."""
        if self.private:
            return system
        if self.coding:
            system += coding.rules(self.safe) + (builds.RULE if self.builds == "network" else "") + (builds.PACKAGES if self.builds and github_tools.ready() else "") + (github_tools.RULES if github_tools.ready() else "")
        if self.person is not None:
            return system
        more = skills.for_prompt()
        if have := self.connected():
            more += "\n\nConnectors the person added, for connector_tools: " + ", ".join(c["name"] for c in have)
        if p := self.project():
            more += projects.for_prompt(p)
        more += memory.for_prompt(self.company)
        if self.unattended:
            more += schedule.NOBODY.format(name=self.unattended["name"], when=self.unattended.get("when") or schedule.said(self.unattended))
        if self.company:
            for v, kind in guard.by_rules(more):
                guard.add(self.chat(), v, kind)
        return system + more

    def look_ahead(self, messages):
        """What the project's long files say about a new question, right under it: small AIs often look
        on the web instead. It stays there, so what was sent never changes."""
        new = messages[-1] if messages else {}
        if self.private or self.person is not None or new.get("role") != "user" or "looked" in new:
            return
        p = self.project()
        if p and projects.has_long_files(p):
            new["looked"] = True
            if found := projects.best([(f["name"], f["data"]) for f in p["files"]], new["text"], 3000):
                new["note"] = (new.get("note") or "") + (
                    "\n(From the project's files, found by the words in this message. It may not be about it, and "
                    "project_files finds more:\n" + "\n\n".join(f"{n}: {t}" for n, t in found) + ")")

    def tell_ai(self, system, text, how="quick"):
        """One question to the AI that answers, beside the chat."""
        stream, conn, model, ctx = self.ways
        if self.company:
            text = guard.mask(self.chat(), text)
        with providers.thinking(how):
            return stream(conn, model, system, [{"role": "user", "text": text, "files": []}], [],
                          lambda kind, data: None, self.cancelled, ctx)["text"]

    def fold(self, system, messages, ctx):
        """What an own AI gets to see of a long chat (compact.py)."""
        def tell(rules, text):
            self.status("Summing up the older part of this chat…")
            return self.tell_ai(rules, text)
        if not self.unfoldable:
            try:
                compact.fold(messages, providers.room(system, self.tools, ctx), tell)
            except providers.ProviderError:
                self.unfoldable = True    # it goes on without; older results get shortened
        return compact.view(messages)
    unfoldable = False

    # --- memory, projects ---------------------------------------------------------------------------------

    def do_remember(self, a):
        text = str(a["text"])
        if self.guard.standin(text) or guard.by_rules(text):
            return "Passwords and keys are never remembered. Nothing was saved.", True
        memory.remember(text, self.company)
        return "You'll remember that in every chat. They can see and delete it in Settings."

    def do_forget(self, a):
        if self.company and str(a["id"]).strip("[] ") not in [i["id"] for i in memory.items(self.company)]:
            return "There's nothing with that id.", True
        return "Forgotten." if memory.forget(str(a["id"]).strip("[] ")) else ("There's nothing with that id.", True)

    def do_search_chats(self, a):
        return memory.search(str(a["query"]), self.chat().get("id"))

    def do_project_files(self, a):
        return projects.look_up(self.project() or {}, str(a.get("name") or ""), str(a.get("search") or ""),
                                int(a.get("page") or 1))

    # --- things beside the chat ---------------------------------------------------------------------------

    def show_made(self, a):
        self.made_now = a["id"]
        self.event("artifact", a["id"])

    def do_artifact(self, a):
        x = artifacts.write(str(a["title"]), str(a["kind"]).lower().strip(), str(a["content"]), self.chat().get("id"),
                            not self.company)
        self.show_made(x)
        return f"\"{x['title']}\" is open beside the chat (version {x['versions']})." + self.broken(x)

    def broken(self, x):
        bad = self.faults(x["id"]) if x["kind"] in ("app", "diagram") else []
        return "\nIt has errors, fix them with artifact_edit:\n" + "\n".join(bad[:8]) if bad else ""

    def one_made(self, title):
        x = artifacts.find(title, self.chat().get("id"))
        if x is None:
            raise ValueError("there's nothing with that title. artifact_read without a title lists what there is")
        if x.get("home") and self.company:
            from .assistant import Request
            if no := self.may_send(f"artifact_read\ntitle: {x['title']}", Request(
                    "Show this to the AI?", x["title"], note=f"An AI at home made it. It's sent to {self.company}.")):
                raise PermissionError(no)
        return x

    def do_artifact_edit(self, a):
        x = artifacts.edit(self.one_made(str(a["title"])), str(a["old"]), str(a["new"]))
        self.show_made(x)
        return f"Changed (version {x['versions']}). The person sees it now." + self.broken(x)

    def do_artifact_read(self, a):
        from .assistant import part
        if not a.get("title"):
            rows = [x for x in artifacts.every() if not (self.company and x.get("home"))
                    or x.get("chat") == self.chat().get("id")]
            return "\n".join(f"{x['title']} ({x['kind']}{', from this chat' if x.get('chat') == self.chat().get('id') else ''})"
                             for x in rows[:40]) or "Nothing was made yet."
        x = self.one_made(str(a["title"]))
        return part(artifacts.read(x), a) + self.broken(x)

    def do_make_document(self, a):
        from .assistant import real, shown
        p, content = real(a["path"]), str(a["content"])
        if os.path.splitext(p)[1].lower() not in office.KINDS:
            return f"The file's name has to end with {', '.join(office.KINDS)}. Nothing was done.", True
        if no := self.may_write(p, content):
            return no, True
        office.make(p, content)
        return f"Saved {shown(p)}. Tell them where it is; open_on_screen shows it to them."

    # --- research -------------------------------------------------------------------------------------------

    def do_deep_research(self, a):
        said, _ = self.research(str(a["question"]))
        return said + "\n\n(The whole report is open beside the chat. Tell the person the answer in short, with its links.)"

    def research(self, question):
        """(the short answer, the report's id)"""
        before = "\n".join(f"{'Person' if m['role'] == 'user' else 'AI'}: {m['text'][:600]}" for m in self.messages[-7:-1]
                           if m["role"] != "tool" and (m.get("text") or "").strip())
        work = research.Research(question, before, self.tell_ai, self.status, self.cancelled,
                                 f"{datetime.date.today().day} {datetime.date.today():%B %Y}")
        work.saw = lambda **page: self.log(what="page", **page)
        report, count = work.run()
        title = re.match(r"\s*#\s+(.+)", report)
        x = artifacts.write((title.group(1) if title else question)[:100], "document", report, self.chat().get("id"))
        self.show_made(x)
        short = re.split(r"^##\s", re.sub(r"\A\s*#\s+.+\n", "", report), maxsplit=1, flags=re.M)[0].strip()
        return f"{short[:3000]}\n\n({count} source{'' if count == 1 else 's'})", x["id"]

    # --- skills, scheduled tasks ---------------------------------------------------------------------------

    def do_use_skill(self, a):
        return skills.use(str(a["name"]))

    def do_save_skill(self, a):
        from .assistant import NO, Request
        if not self.allow(Request("Keep this as a skill?", f"{a['name']}: {a['when']}\n\n{a['steps']}")):
            return NO, True
        return f"The skill \"{skills.write(str(a['name']), str(a['when']), str(a['steps']))}\" is saved. It's used " \
               "in every chat when it fits. They can change it in Settings."

    def do_schedule_task(self, a):
        from .assistant import NO, Request
        what = f"{a['task']}\n\n{a['repeat']} {a.get('day') or ''} {a['time']}"
        if not self.allow(Request("Do this by itself at these times?", what)):
            return NO, True
        _, conn, model, _ = self.ways or (None, connections.LOCAL, self.model, None)
        t = schedule.add(str(a["name"]), str(a["task"]), a["repeat"], a["time"], a.get("day"), (conn["id"], model),
                         self.chat().get("project"))
        return f"Done: \"{t['name']}\" runs {schedule.said(t)}. They can change it in Settings."

    def do_scheduled_tasks(self, a):
        if a.get("remove"):
            return "Removed." if schedule.remove(str(a["remove"]).strip("[] ")) else ("There's no task with that id.", True)
        return "\n".join(f"[{t['id']}] {t['name']}: {schedule.said(t)}{'' if t['on'] else ' (off)'}"
                         for t in schedule.every()) or "There are none."

    # --- connectors ------------------------------------------------------------------------------------------

    def connector(self, name):
        c = connectors.find(name)
        if c.get("on") is False:
            raise connectors.ConnectorError("The person switched this connector off.")
        return c, connectors.session(c)

    def do_connector_tools(self, a):
        _, s = self.connector(a["connector"])
        rows = []
        for t in s.tools():
            schema = t.get("inputSchema") or {}
            need, takes = schema.get("required") or [], []
            for k, v in (schema.get("properties") or {}).items():
                v = v if isinstance(v, dict) else {}
                kind = "/".join(map(str, v["enum"][:12])) if isinstance(v.get("enum"), list) else v.get("type", "any")
                about = re.sub(r"\s+", " ", str(v.get("description") or ""))[:90]
                takes.append(f"{k}{'' if k in need else '?'}: {kind}{f' ({about})' if about else ''}")
            about = re.sub(r"\s+", " ", str(t.get("description") or ""))[:200]
            rows.append(f"{t['name']}: {about}\n  takes: " + ("; ".join(takes) or "nothing"))
        text = "\n".join(rows)
        return self.clip(text) if len(text) > 9000 else text

    def do_connector_use(self, a):
        from .assistant import NO, Request
        c, s = self.connector(a["connector"])
        args = a.get("arguments") or {}
        if isinstance(args, str):
            args = json.loads(args)
        t = next((t for t in s.tools() if t["name"] == a["tool"]), None)
        if t is None:
            return f"{c['name']} has no tool called that. It has: {', '.join(t['name'] for t in s.tools())}", True
        looks = (t.get("annotations") or {}).get("readOnlyHint") is True
        rows = "\n".join(f"{k}: {v}" for k, v in args.items())
        # reading is free for an own AI: what it gets stays at home
        if not (looks and not self.company) and not self.allow(Request(
                f"Use {c['name']}?", f"{t['name']}\n{rows}", f"Allow {t['name']} for this chat",
                ("connector", c["id"], t["name"]), str(t.get("description") or "")[:300])):
            return NO, True
        self.status(f"Waiting for {c['name']}")
        text, bad, pic = s.use(t["name"], args)
        self.picture = pic
        return self.clip(text), bad


def picture_of(path):
    """A picture file as a PNG the AI can look at (base64), or None when it isn't one."""
    import mimetypes
    if mimetypes.guess_type(path)[0] not in SEEN:
        return None
    from PyQt6.QtCore import QBuffer, QIODevice, Qt
    from PyQt6.QtGui import QImageReader
    r = QImageReader(path)
    r.setAutoTransform(True)
    img = r.read()
    if img.isNull():
        raise ValueError("this picture can't be opened")
    if max(img.width(), img.height()) > 1280:
        img = img.scaled(1280, 1280, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    for k in img.textKeys():
        img.setText(k, "")
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return base64.b64encode(bytes(buf.data())).decode()
