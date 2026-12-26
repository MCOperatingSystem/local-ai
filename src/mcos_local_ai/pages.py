# SPDX-License-Identifier: GPL-3.0-or-later
"""Projects, the things the assistant made, and the cards in Settings for what it knows and can do:
memory, skills, connectors, scheduled tasks and the voice."""

import os
import time

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit,
                             QProgressBar, QVBoxLayout)

from . import artifacts, assistant, chats, connectors, memory, projects, schedule, skills, voice
from .widgets import NAME, Page, background, btn, clear, lab, later, open_link, row, tool

KINDS = {"app": "App", "diagram": "Diagram", "document": "Document", "code": "Code"}


def ago(when):
    days = (time.time() - when) / 86400
    return "today" if days < 1 else "yesterday" if days < 2 else f"{days:.0f} days ago" if days < 30 else \
        time.strftime("%d %B %Y", time.localtime(when)).lstrip("0")


def sure(owner, question):
    return QMessageBox.question(owner, NAME, question) == QMessageBox.StandardButton.Yes


def writing(text, hint, height, save):
    """A box that saves what's written in it by itself."""
    t = QPlainTextEdit(text)
    t.setObjectName("detail")
    t.setStyleSheet("font-family: sans-serif; font-size: 11pt;")
    t.setPlaceholderText(hint)
    t.setFixedHeight(height)
    t.setTabChangesFocus(True)
    wait = QTimer(t)
    wait.setSingleShot(True)
    wait.setInterval(400)
    wait.timeout.connect(lambda: save(t.toPlainText()))
    t.textChanged.connect(wait.start)
    return t


class Card(QFrame):
    def __init__(self, title, about=""):
        super().__init__()
        self.setObjectName("card")
        self.title, self.about = title, about
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 14, 14, 14)
        self.lay.setSpacing(8)
        self.fill()

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab(self.title, "sub"))
        if self.about:
            self.lay.addWidget(lab(self.about, "soft"))
        self.rows()
        self.note = lab("", "soft")
        self.note.hide()
        self.lay.addWidget(self.note)

    def say(self, text, bad=False):
        self.note.setObjectName("bad" if bad else "soft")
        self.note.style().polish(self.note)
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def safely(self, fn):
        """fn, unless the page is closed by then."""
        def go(*a):
            try:
                fn(*a)
            except RuntimeError:
                pass
        return go


# --- projects ---------------------------------------------------------------------------------------------

class ProjectsPage(Page):
    def __init__(self, win):
        super().__init__()
        self.win = win
        top = row(lab("Projects", "head"), btn("New project", self.new, "main"), stretch=0)
        self.lay.addLayout(top)
        self.lay.addWidget(lab("Chats that belong together, with files and instructions the AI knows in all of them.", "soft"))
        for p in projects.every():
            n = len(chats.rows(project=p["id"]))
            about = f"{n} chat{'' if n == 1 else 's'}, {len(p['files'])} file{'' if len(p['files']) == 1 else 's'}"
            self.lay.addWidget(btn(f"{p['name'].replace('&', '&&')}\n{about}", lambda pid=p["id"]: win.open_project(pid), "card"))
        self.lay.addStretch(1)

    def new(self):
        name, ok = QInputDialog.getText(self, "New project", "Name:")
        if ok and name.strip():
            self.win.open_project(projects.new(name)["id"])


class ProjectPage(Page):
    def __init__(self, win, pid):
        super().__init__()
        self.win, self.pid = win, pid
        self.fill()

    def fill(self):
        clear(self.lay)
        p = self.p = projects.load(self.pid)
        self.lay.addLayout(row(lab(p["name"], "head"), btn("New chat", lambda: self.win.new_chat(self.pid), "main"),
                               stretch=0))
        self.lay.addWidget(lab("Instructions", "sub"))
        self.lay.addWidget(writing(p["instructions"], "What the AI should always know or do in this project", 110,
                                   lambda t: self.keep(instructions=t.strip())))
        self.lay.addLayout(row(lab("Files", "sub"), btn("Add files", self.add_files, "line"), stretch=0))
        if not p["files"]:
            self.lay.addWidget(lab("The AI looks things up in them: text, PDF, Word, Excel, PowerPoint.", "soft"))
        for f in p["files"]:
            self.lay.addLayout(row(lab("📎 " + f["name"], wrap=False), tool("✕", lambda n=f["name"]: self.drop(n), "small",
                                                                          "Take it out of the project"), stretch=0))
        where = p.get("folder")
        self.lay.addLayout(row(lab("Folder", "sub"), *([btn("No folder", lambda: self.set_folder(""), "line")] if where else []),
                               btn("Pick a folder", self.pick_folder, "line"), stretch=0))
        self.lay.addWidget(lab(f"📁 {where}" if where else "If this project is about a folder on this computer, the AI "
                               "works in there.", "soft"))
        have = chats.rows(project=self.pid)
        if have:
            self.lay.addWidget(lab("Chats", "sub"))
        for c in have:
            self.lay.addWidget(btn(c["title"].replace("&", "&&"), lambda cid=c["id"]: self.win.open_chat(cid), "nav"))
        self.note = lab("", "bad")
        self.lay.addWidget(self.note)
        self.lay.addLayout(row(btn("Rename", self.rename, "line"), btn("Delete project", self.delete, "line")))
        self.lay.addStretch(1)

    def keep(self, **what):
        p = projects.load(self.pid)
        if p:
            projects.save({**p, **what})

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", os.path.expanduser("~"))
        bad = []
        for path in files:
            try:
                projects.add_file(projects.load(self.pid), os.path.basename(path), assistant.file_text(path, 20_000_000))
            except (OSError, ValueError) as e:
                bad.append(f"{os.path.basename(path)}: {e}")
        if files:
            self.fill()
            self.note.setText("\n".join(bad))

    def drop(self, name):
        projects.drop_file(projects.load(self.pid), name)
        self.fill()

    def pick_folder(self):
        if path := QFileDialog.getExistingDirectory(self, "The project's folder", os.path.expanduser("~")):
            self.set_folder(path)

    def set_folder(self, path):
        self.keep(folder=path)
        self.fill()

    def rename(self):
        name, ok = QInputDialog.getText(self, "Rename project", "Name:", text=self.p["name"])
        if ok and name.strip():
            self.keep(name=name.strip())
            self.fill()

    def delete(self):
        if sure(self, f"Delete the project \"{self.p['name']}\"? Its chats stay. The files on your computer stay too."):
            projects.delete(self.pid)
            for c in chats.rows(project=self.pid):
                chats.change(c["id"], project=None)
            self.win.open_projects()


# --- what it made ---------------------------------------------------------------------------------------------

class MadePage(Page):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.fill()

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab("Artifacts", "head"))
        rows = artifacts.every()
        self.lay.addWidget(lab("Apps, charts and documents the AI made for you." if rows else
                               "Apps, charts and documents the AI makes for you are kept here. Try asking for a timer, "
                               "a quiz or a chart.", "soft"))
        for a in rows:
            r = row(btn(f"{a['title'].replace('&', '&&')}\n{KINDS.get(a['kind'], '')}, {ago(a['updated'])}",
                        lambda a=a: self.win.open_made(a), "card"),
                    tool("✕", lambda a=a: self.delete(a), "small", "Delete"), stretch=0)
            self.lay.addLayout(r)
        self.lay.addStretch(1)

    def delete(self, a):
        if sure(self, f"Delete \"{a['title']}\"? This can't be undone."):
            artifacts.delete(a["id"])
            self.fill()


# --- cards in Settings -----------------------------------------------------------------------------------------

class MemoryCard(Card):
    def __init__(self):
        super().__init__("About you", "The AI knows this in every chat, except private ones.")

    def rows(self):
        d = memory.load()
        self.lay.addWidget(writing(d["about"], "Who you are and how you like answers, for example: I'm a teacher. "
                                   "Keep it short.", 90, memory.set_about))
        on = QCheckBox("Remember things from my chats, and look in old ones")
        on.setChecked(d["on"])
        on.toggled.connect(lambda x: (memory.switch(x), later(0, self, self.fill)))
        self.lay.addWidget(on)
        if not d["on"]:
            return
        for i in d["items"]:
            text = i["text"] + ("  (only for your own AI)" if i.get("home") else "")
            self.lay.addLayout(row(lab(text), tool("✕", lambda mid=i["id"]: (memory.forget(mid), self.fill()), "small",
                                                  "Forget this"), stretch=0))
        if d["items"]:
            self.lay.addLayout(row(btn("Forget everything", self.forget, "line")))

    def forget(self):
        if sure(self, "Forget everything the AI remembered about you?"):
            memory.forget_all()
            self.fill()


class SkillsCard(Card):
    def __init__(self):
        super().__init__("Skills", "How to do certain tasks your way. Skills made for Claude work too. To make your own, "
                                   "tell the AI in a chat how you want something done and to keep it as a skill.")

    def rows(self):
        for s in skills.every():
            self.lay.addLayout(row(lab(f"{s['name']}: {s['about'][:160]}"), tool(
                "✕", lambda n=s["name"]: self.remove(n), "small", "Delete"), stretch=0))
        self.lay.addLayout(row(btn("Add a skill", self.add, "line"), btn("Open the folder", self.show_folder, "line")))

    def show_folder(self):
        os.makedirs(skills.folder(), exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(skills.folder()))

    def add(self):
        path, _ = QFileDialog.getOpenFileName(self, "Add a skill", os.path.expanduser("~"), "Skills (*.md *.zip *.skill)")
        if path:
            try:
                name = skills.add(path)
            except (OSError, ValueError) as e:
                return self.say(f"This didn't work: {e}.", True)
            self.fill()
            self.say(f"\"{name}\" is added.")

    def remove(self, name):
        if sure(self, f"Delete the skill \"{name}\"?"):
            skills.remove(name)
            self.fill()


class ConnectorsCard(Card):
    def __init__(self):
        self.job = None
        super().__init__("Connectors", "Let the AI use other services and apps, like your notes or calendar. Paste the "
                                       "address or command from the service's page about \"MCP\". Only add ones you trust.")

    def rows(self):
        for c in connectors.every():
            on = QCheckBox(f"{c['name']} ({len(c.get('tools') or [])} tools)")
            on.setChecked(c.get("on") is not False)
            on.setToolTip("\n".join(f"{t['name']}: {t['about']}" for t in (c.get("tools") or [])[:30]))
            on.toggled.connect(lambda x, c=c: connectors.save({**c, "on": x}))
            self.lay.addLayout(row(on, *([btn("Sign in again", lambda c=c: self.connect_all([c]), "line")]
                                         if c.get("sign_in") else []),
                                   btn("Remove", lambda c=c: self.remove(c), "line"), stretch=0))
        self.where, self.key = QLineEdit(), QLineEdit()
        self.where.setPlaceholderText("Address or command, e.g. https://mcp.notion.com/mcp")
        self.key.setPlaceholderText("Its key, only if it gave you one")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.go = btn("Connect", self.add, "main")
        self.where.returnPressed.connect(self.add)
        self.lay.addWidget(self.where)
        self.lay.addLayout(row(self.key, self.go, stretch=0))

    def remove(self, c):
        if sure(self, f"Remove {c['name']}?"):
            connectors.remove(c["id"])
            self.fill()

    def add(self):
        try:
            new = connectors.understood(self.where.text())
        except ValueError as e:
            return self.say(str(e), True)
        if key := self.key.text().strip():
            for c in new:
                if c.get("url"):
                    c["headers"] = {**(c.get("headers") or {}), "Authorization": f"Bearer {key}"}
        self.connect_all(new)

    def connect_all(self, new):
        self.go.setEnabled(False)
        self.say("Connecting…")

        def work(w):
            for c in new:
                try:
                    if c.get("sign_in") and c.get("id"):       # they asked for a new sign-in
                        raise connectors.SignIn("")
                    connectors.check(c)
                except connectors.SignIn as e:
                    w.progress.emit("Finish signing in in your browser. This page notices by itself.")
                    c.pop("sign_in", None)
                    connectors.sign_in(c, open_link, lambda: w.stop, e.about)
                    connectors.check(c)
            return ", ".join(c["name"] for c in new)

        def done(names):
            self.fill()
            self.say(f"{names} is connected. Just ask for what you need in a chat.")

        def failed(why):
            self.go.setEnabled(True)
            self.say(why, True)
        self.job = background(work, self.safely(done), self.safely(failed), self.safely(self.say))


class TasksCard(Card):
    def __init__(self):
        super().__init__("Scheduled tasks", "What the AI does by itself while this computer is on. To add one, write it in a "
                                            "chat, for example: Every morning at 8, sum up the news about space.")

    def rows(self):
        for t in schedule.every():
            on = QCheckBox(f"{t['name']}, {schedule.said(t)}")
            on.setToolTip(t["task"])
            on.setChecked(t["on"])
            on.toggled.connect(lambda x, tid=t["id"]: (schedule.switch(tid, x), later(0, self, self.fill)))
            self.lay.addLayout(row(on, tool("✕", lambda t=t: self.remove(t), "small", "Delete"), stretch=0))

    def remove(self, t):
        if sure(self, f"Delete the task \"{t['name']}\"?"):
            schedule.remove(t["id"])
            self.fill()


class VoiceCard(Card):
    def __init__(self, win):
        self.win = win
        super().__init__("Talking", "Talk to the AI and have answers read aloud. It all happens on this PC: no recording "
                                    "is kept or sent anywhere.")
        win.talking.changed.connect(self.safely(self.fill))

    def rows(self):
        t = self.win.talking
        if t.job:
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            bar.setRange(0, 0 if t.part is None else 100)
            bar.setValue(int((t.part or 0) * 100))
            self.lay.addWidget(lab(t.text, "soft"))
            self.lay.addWidget(bar)
            self.lay.addLayout(row(btn("Stop", t.stop_download, "line")))
        elif voice.ready():
            self.lay.addLayout(row(lab("✓ Ready", wrap=False), btn("Delete it", self.delete, "line"), stretch=0))
        else:
            self.lay.addLayout(row(btn(f"Download ({voice.GB} GB)", t.download, "line")))

    def delete(self):
        self.win.talking.end()
        voice.remove()
        self.win.talking.changed.emit()
