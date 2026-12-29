# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing who answers: the screen before the first chat, ChatGPT sign-in and API keys."""

import re

from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from . import chatgpt, connections, providers, remote, web
from .cards import Progress, place
from .widgets import NAME, Page, background, box, btn, lab, open_link, row


def best(kind, models):
    """A sensible first pick from a company's list."""
    ids = [m["id"] for m in models]
    want = {"anthropic": ["claude-opus-5-6", "claude-sonnet-5-6"]}.get(kind, [])
    return next((w for w in want if w in ids), ids[0])


def load_models(win, page, conn, done, failed):
    """Loads the connection's models (which also checks it works), then saves it. done(saved) and
    failed(why) are only called while page is still there."""
    def loaded(models):
        saved = connections.save({**(connections.get(conn.get("id")) or {}), **conn,
                                  "models": models})
        if win.choice is None or connections.get(win.choice[0]) is None:
            win.pick_model(saved["id"], best(saved["kind"], models))
        win.connections_changed()
        if not sip.isdeleted(page):
            done(saved)
    background(lambda w: providers.list_models(conn), loaded,
               lambda why: sip.isdeleted(page) or failed(why))


def sign_in(win, page, old, done, failed):
    """"Sign in with ChatGPT" in the person's own browser. Leaving the page (win.signing) stops
    it."""
    win.signing = True

    def signed(conn):
        def ready(saved):
            QMessageBox.information(win, NAME, "You're signed in.\n\nEligible usage in this app "
                                    "uses your ChatGPT plan. Manage usage in your ChatGPT "
                                    "settings.")
            done(saved)
        load_models(win, page, conn, ready, failed)
    background(lambda w: chatgpt.sign_in(lambda url: w.progress.emit(url),
                                         lambda: w.stop or not win.signing, old),
               signed, lambda why: sip.isdeleted(page) or failed(why), open_link)


class KeyForm(QWidget):
    """Which company, and its key. say(text, bad) shows a line on the page."""

    def __init__(self, win, page, say, done):
        super().__init__()
        self.win, self.page, self.say, self.done = win, page, say, done
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.kind = QComboBox()
        for k in connections.KEY_KINDS:
            self.kind.addItem(connections.KINDS[k][0], k)
        self.kind.currentIndexChanged.connect(self.kind_changed)
        self.get_key = btn("", lambda: open_link(connections.KINDS[self.kind.currentData()][3]),
                           "line")
        lay.addLayout(row(self.kind, self.get_key))
        self.name, self.base, self.key = QLineEdit(), QLineEdit(), QLineEdit()
        self.name.setPlaceholderText("Name")
        self.base.setPlaceholderText("Its OpenAI-compatible address, e.g. https://api.example.com/v1")
        self.key.setPlaceholderText("Paste the API key here")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.returnPressed.connect(self.connect_key)
        lay.addWidget(self.name)
        lay.addWidget(self.base)
        self.own = QCheckBox("It's my own server at home, not a company's")
        self.own.setToolTip("Then it's trusted like an AI on this PC. Don't pick this for a program that "
                            "passes everything on to an online AI.")
        lay.addWidget(self.own)
        self.add = btn("Connect", self.connect_key, "main")
        lay.addLayout(row(self.key, self.add, stretch=0))
        self.kind_changed()

    def kind_changed(self):
        k = self.kind.currentData()
        self.name.setVisible(k == "custom")
        self.base.setVisible(k == "custom")
        self.own.setVisible(k == "custom")
        self.get_key.setVisible(k != "custom")
        self.get_key.setText(f"Get a key from {connections.KINDS[k][4]}")

    def connect_key(self):
        if not self.add.isEnabled():
            return
        k, key = self.kind.currentData(), self.key.text().strip()
        conn = {"kind": k, "name": connections.KINDS[k][0], "key": key}
        if k == "custom":
            try:
                conn["base"] = connections.check_base(self.base.text())
            except ValueError as e:
                return self.say(str(e), True)
            if self.own.isChecked():
                if not web.is_private(conn["base"]):
                    return self.say("That address isn't in your home network, so it can't be your own "
                                    "server at home.", True)
                conn["own"] = True
            conn["name"] = self.name.text().strip() or re.sub(r"https?://([^/:]+).*", r"\1",
                                                              conn["base"])
        elif not key:
            return self.say("Paste the key first.", True)
        if re.search(r"\s", key) or not key.isascii():
            return self.say("That doesn't look like a key: copy it again, without spaces.", True)
        old = next((c for c in connections.saved() if c["kind"] == k != "custom"), None)
        if old:
            conn = {**old, **conn}
        self.add.setEnabled(False)
        self.say("Checking the key…", False)

        def failed(why):
            self.add.setEnabled(True)
            self.say(why, True)
        load_models(self.win, self.page, conn, self.done, failed)


class WelcomePage(Page):
    """The screen before the chat while no AI is picked: who should answer?"""

    def __init__(self, win):
        super().__init__(560)
        self.win, self.step = win, ""
        self.lay.addStretch(1)
        head = lab("Which AI do you want to use?", "hello")
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lay.addWidget(head)
        self.soft = lab("You can add more and switch at any time.", "soft")
        self.soft.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lay.addWidget(self.soft)

        self.options, lay = QWidget(), QVBoxLayout()
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(8)
        self.options.setLayout(lay)
        self.plan = next((c for c in connections.saved() if c["kind"] == "chatgpt"), None)
        self.plan_btn = btn("Use my ChatGPT plan\nSign in on OpenAI's page. No API key needed.",
                            self.use_plan, "card")
        self.key_btn = btn("Use an API key\nClaude, OpenAI, Gemini and others.",
                           lambda: self.go("key"), "card")
        self.local = btn(f"Use a free AI on {place()}\nPrivate, works offline. "
                         "Downloads a quick and a smart one.", lambda: win.setup.start(),
                         "card")
        for b in (self.plan_btn, self.key_btn, self.local):
            lay.addWidget(b)
        if not remote.active():
            lay.addWidget(btn("Use the AI on my home PC\nFor when that one has the better "
                              "graphics card.", lambda: win.set_home(True), "card"))
            lay.addWidget(lab("With ChatGPT or an API key, MCOS AI also downloads a small AI to this "
                              "PC. It answers when the online one can't.", "soft"))
        self.lay.addWidget(self.options)

        self.signing, lay = box()
        lay.addWidget(lab("Finish signing in in your browser. This page notices by itself."))
        lay.addLayout(row(btn("Cancel", self.cancel, "line")))
        self.lay.addWidget(self.signing)

        self.keys, lay = box()
        self.form = KeyForm(win, self, self.say, lambda _: win.back_to_chat())
        lay.addWidget(self.form)
        lay.addWidget(lab("You pay the company for what you use, separately from a monthly plan. "
                          "A Claude plan can't be used here: Anthropic doesn't allow it in other "
                          "apps. You can hand a chat to Claude instead, with ＋ → Continue in Claude.", "soft"))
        lay.addLayout(row(btn("Back", self.cancel, "line")))
        self.lay.addWidget(self.keys)

        self.loading, lay = box()
        lay.addWidget(Progress(win.setup))
        self.lay.addWidget(self.loading)
        self.note = lab("", "bad")
        self.lay.addWidget(self.note)
        self.lay.addStretch(2)
        win.setup.changed.connect(self.show_step)
        self.show_step()

    def show_step(self):
        busy = bool(self.win.setup.job or self.win.setup.error) and not self.step
        self.loading.setVisible(busy)
        self.options.setVisible(not busy and not self.step)
        self.signing.setVisible(self.step == "plan")
        self.keys.setVisible(self.step == "key")

    def go(self, step):
        self.step = step
        self.say("")
        self.show_step()
        if step == "key":
            self.form.key.setFocus()

    def cancel(self):
        self.win.signing = False
        self.go("")

    def say(self, text, bad=False):
        self.note.setObjectName("bad" if bad else "soft")
        self.note.style().polish(self.note)
        self.note.setText(text)

    def use_plan(self):
        plan = self.plan
        if plan and not plan.get("signed_out") and plan.get("models"):
            self.win.pick_model(plan["id"], plan["models"][0]["id"])
            return self.win.back_to_chat()
        self.go("plan")

        def failed(why):
            if self.step == "plan":       # (not when they pressed Cancel)
                self.go("")
                self.say(why, True)
        sign_in(self.win, self, plan, lambda _: self.win.back_to_chat(), failed)
