# SPDX-License-Identifier: GPL-3.0-or-later
"""Pages and cards around the chat: setting up an AI, the home PC, private chats, Minecraft."""

import json
import os
import shutil

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QInputDialog, QLineEdit,
                             QMenu, QMessageBox, QProgressBar, QRadioButton, QToolButton,
                             QVBoxLayout, QWidget)

from . import (brain, browsers, cleanup, config, connections, github, github_watch, home, localai, mc_team, ollama, overseers,
               own_browser, ratings, remote, secure)
from .hardware import GB
from .widgets import NAME, Page, background, box, btn, clear, lab, open_link, row, tool


def place():
    """Where the own models run, in words."""
    return remote.name() if remote.active() else "this PC"


# --- setting up an AI ------------------------------------------------------------------------------

class Setup(QObject):
    """The one download that can run, wherever the person is in the window."""
    changed = pyqtSignal()
    ready = pyqtSignal(object)            # the new profile
    idle = pyqtSignal()                   # a download ended, one way or another

    def __init__(self, owner):
        super().__init__(owner)
        self.job, self.text, self.part, self.error = None, "", None, ""
        self.offline = self.hopeless = self.talker = False
        self.guards, self.guards_off = False, ""      # why the overseers aren't downloaded
        self.again = None

    def start(self, choice=None, use="chat", then=None, offline=False, talker=False, at=None):
        """at: for a private chat, the server it runs on (one of remote.servers()); None: this PC.
        choice: a picker.Choice, or None for the best ones (a quick and a smart one).
        offline: just a quick one, by itself, for when the online AI can't answer.
        talker: Gemma, by itself, for chats that had another AI until now."""
        if self.job:
            return
        self.again = lambda: self.start(choice, use, then, offline, talker, at)
        self.offline, self.hopeless, self.guards, self.talker = offline, False, False, talker
        private = use == "support"
        where = (at["name"] if at else "this PC") if private else place()
        self.text, self.part, self.error = f"Finding the best AI for {where}…", None, ""

        def work(w):
            if private:
                with remote.at(at):
                    return get(w)
            get(w)

        def get(w):
            specs = None
            if choice is not None:
                todo = [(choice, None)]
            elif offline:
                specs, todo = localai.offline()
                if not todo:
                    self.hopeless = True
                    raise RuntimeError("This PC can't have an AI for offline use: none runs well "
                                       "on it, or the disk is too full.")
            elif use == "chat":
                specs, todo = localai.pair()
                if talker and not any(connections.talks(c.model["id"]) for c, _ in todo):
                    return config.update(talker=False)       # none runs well: it stays as it is
            else:
                specs, good, _ = localai.find(use)
                todo = [(c, "smart") for c in good[:1]]
            if not todo:
                raise RuntimeError(f"No AI runs well on {where}: it would be too slow or "
                                   "crash." + ("" if private else
                                   " Use a ChatGPT plan or an API key instead"
                                   + (", or the AI on your home PC." if not remote.active()
                                      else ".")))
            for i, (c, prefer) in enumerate(todo, 1):
                count = f" ({i} of {len(todo)})" if len(todo) > 1 else ""
                p = localai.get(c, use, prefer, specs=specs, progress=lambda text, part: (
                    w.progress.emit((text + count, part))), cancelled=lambda: w.stop)
                if p is None:
                    return
                w.progress.emit(p)

        self.run(work, then or self.ready.emit)

    def fetch_overseers(self, todo):
        """The small AIs that oversee the others (overseers.py)."""
        if self.job:
            return
        self.again = lambda: self.fetch_overseers(todo)
        self.offline, self.talker, self.guards, self.guards_off = False, False, True, ""
        self.text, self.part, self.error = "Getting the small AIs that oversee the others…", None, ""

        def work(w):
            try:
                if not overseers.fetch(todo, lambda text, part: w.progress.emit((text, part)),
                                       lambda: w.stop):
                    self.guards_off = "You stopped the download."
            except Exception as e:
                self.guards_off = str(e)
                raise
        self.run(work, lambda _: None)

    def run(self, work, got):
        def progress(p):
            if isinstance(p, dict):       # one is ready
                return got(p)
            self.text, self.part = p
            self.changed.emit()

        def done(_):
            self.job = None
            self.changed.emit()
            self.idle.emit()

        def failed(why):
            self.job, self.error = None, why
            self.changed.emit()
            self.idle.emit()
        self.job = background(work, done, failed, progress)
        self.changed.emit()

    def cancel(self):
        if self.job:
            self.job.stop = True
            if self.offline:
                config.update(offline_ai=False)      # they don't want it: don't start it again
            if self.talker:
                config.update(talker=False)
            self.text, self.part = "Stopping…", None
            self.changed.emit()

    def forget_error(self):
        self.error = ""
        self.changed.emit()


class Progress(QWidget):
    """Shows Setup's download, or why it failed. Hidden when there's nothing to show."""

    def __init__(self, setup):
        super().__init__()
        self.setup = setup
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.text = lab("")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.note = lab("You can keep using the computer.", "soft")
        self.stop = btn("Cancel", setup.cancel, "line")
        self.again = btn("Try again", lambda: setup.again(), "main")
        self.back = btn("Back", setup.forget_error, "line")
        for w in (self.text, self.bar, self.note):
            lay.addWidget(w)
        lay.addLayout(row(self.stop, self.again, self.back))
        setup.changed.connect(self.show_state)
        self.show_state()

    def show_state(self):
        s, busy = self.setup, self.setup.job is not None
        self.setVisible(busy or bool(s.error))
        self.text.setText(s.text if busy else s.error)
        for w in (self.bar, self.note, self.stop):
            w.setVisible(busy)
        for w in (self.again, self.back):
            w.setVisible(not busy)
        if s.part is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(s.part * 1000))


class LocalCard(QFrame):
    """Settings: the AIs on this computer, or on the home PC when that's switched on."""

    def __init__(self, win, settings):
        super().__init__()
        self.setObjectName("card")
        self.win, self.settings, self.found = win, settings, None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 14, 14, 14)
        self.lay.setSpacing(8)
        self.fill()

    def fill(self):
        clear(self.lay)
        where = place()
        have = connections.local_models()
        self.lay.addWidget(lab(f"On {where}", "sub"))
        self.lay.addWidget(lab("Free and private: what you write stays "
                               + ("in your home." if remote.active() else "here."), "soft"))
        for mid, name, _ in have:
            r = ratings.of(mid)
            self.lay.addLayout(row(lab("✓ " + name + (f"   {r.text}" if r.text else ""), wrap=False), btn(
                "Remove", lambda m=mid, n=name: self.settings.remove_local(m, n), "line"),
                stretch=0))
        self.progress = Progress(self.win.setup)
        self.lay.addWidget(self.progress)
        buttons = []
        if len(have) < 2:
            buttons.append(btn("Set up" if not have else "Get a quick and a smart one",
                               self.win.setup.start, "line" if have else "main"))
        if have and not remote.active():
            buttons.append(btn("Free up disk space", self.clean, "line"))
        self.buttons = QWidget()
        self.buttons.setLayout(row(*buttons))
        self.buttons.layout().setContentsMargins(0, 0, 0, 0)
        self.lay.addWidget(self.buttons)
        adv = QCheckBox("Let me pick any model myself (advanced)")
        adv.setChecked(bool(config.load().get("pick_models")))
        adv.toggled.connect(self.advanced)
        self.lay.addWidget(adv)
        self.list = QVBoxLayout()
        self.lay.addLayout(self.list)
        if adv.isChecked():
            self.look()
        self.win.setup.changed.connect(self.setup_changed)
        self.setup_changed()

    def setup_changed(self):
        self.buttons.setEnabled(self.win.setup.job is None)

    def advanced(self, on):
        config.update(pick_models=on)
        self.win.connections_changed()
        clear(self.list)
        if on:
            self.look()

    def look(self):
        if self.found:
            return self.show_list(self.found)
        self.list.addWidget(lab("Looking which ones run here…", "soft"))
        page = self.settings

        def done(found):
            try:
                self.found = found
                self.show_list(found)
            except RuntimeError:
                pass                      # Settings was closed meanwhile

        def failed(why):
            try:
                clear(self.list)
                page.say(why, True)
            except RuntimeError:
                pass
        background(lambda w: localai.find(), done, failed)

    def show_list(self, found):
        clear(self.list)
        if not config.load().get("pick_models"):
            return
        _, good, bad = found
        for c in good:
            self.list.addLayout(self.choice(c, "Get"))
        for c in bad:
            self.list.addLayout(self.choice(c, "Get anyway"))
        name = QLineEdit()
        name.setPlaceholderText("Any other: qwen3:14b or hf.co/user/repo:Q4_K_M")
        name.returnPressed.connect(lambda: self.custom(name.text()))
        self.list.addLayout(row(name, btn("Get", lambda: self.custom(name.text()), "line"),
                                stretch=0))

    def choice(self, c, text):
        r = ratings.of(c.model.get("ollama") or c.resolved.ollama_name if c.resolved
                       else c.model["name"], c.size, c.model)
        about = (f"{c.model['name']}   {r.text}\n{c.model.get('about', '')} "
                 f"{c.size / GB:.1f} GB to download.") if c.fit.ok else \
            f"{c.model['name']}\n{c.fit.reason}"
        return row(lab(about, "soft"), btn(text, lambda: self.win.setup.start(c), "line"),
                   stretch=0)

    def custom(self, name):
        try:
            self.win.setup.start(localai.named(name))
        except ValueError as e:
            self.settings.say(str(e), True)

    def clean(self):
        def show(found):
            if not found:
                return self.settings.say("Nothing to free up: every AI here was used in the "
                                         "last week.")
            lines = "\n".join(f"• {n} ({size / GB:.1f} GB, unused for {days} days)"
                              for n, size, days in found)
            if QMessageBox.question(self, NAME, "These weren't used for a week or more:\n\n"
                                    f"{lines}\n\nDelete them? One you use again is downloaded "
                                    "again.") == QMessageBox.StandardButton.Yes:
                background(lambda w: cleanup.clean(found), lambda r: self.settings.say(
                    f"Freed {r[1] / GB:.1f} GB."), lambda e: self.settings.say(e, True))
        background(lambda w: (ollama.start(), cleanup.candidates())[1], show,
                   lambda e: self.settings.say(e, True))


# --- the home PC ------------------------------------------------------------------------------------

class HomePage(Page):
    """Connecting this computer to the home PC."""

    def __init__(self, win):
        super().__init__(560)
        self.win = win
        self.lay.addWidget(lab("Use the AI on your home PC", "head"))
        self.lay.addWidget(lab("This PC asks, your home PC does the thinking. Good when that one "
                               "has the better graphics card. Both have to be on your home "
                               "network."))
        f, lay = box()
        lay.addWidget(lab("On your home PC", "sub"))
        lay.addWidget(lab(f"Open {NAME}, then Settings, and press \"Share this PC's AI\". It "
                          "shows a code.", "soft"))
        self.lay.addWidget(f)
        f, lay = box()
        lay.addWidget(lab("Here", "sub"))
        self.code, self.address = QLineEdit(), QLineEdit()
        self.code.setPlaceholderText("The code, like ABCDE-FGHJK")
        self.address.setPlaceholderText("Its address (only if it isn't found by itself)")
        self.go = btn("Connect", self.connect_home, "main")
        self.code.returnPressed.connect(self.connect_home)
        self.address.returnPressed.connect(self.connect_home)
        lay.addWidget(self.code)
        lay.addWidget(self.address)
        lay.addLayout(row(self.go, btn("Not now", win.back_to_chat, "line")))
        self.note = lab("", "bad")
        lay.addWidget(self.note)
        self.lay.addWidget(f)
        self.lay.addStretch(1)

    def connect_home(self):
        if not self.go.isEnabled():
            return
        self.go.setEnabled(False)
        self.go.setText("Connecting…")
        self.note.setText("")
        code, address = self.code.text(), self.address.text()

        def failed(why):
            self.go.setEnabled(True)
            self.go.setText("Connect")
            self.note.setText(why)
        background(lambda w: home.connect(code, address), lambda _: self.win.home_switched(),
                   failed)


class HomeCard(QFrame):
    """Settings: sharing this computer's AI, and the home PC this one uses."""

    def __init__(self, win):
        super().__init__()
        self.setObjectName("card")
        self.win, self.code = win, ""
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 14, 14, 14)
        self.lay.setSpacing(8)
        self.fill()

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab("Home PC", "sub"))
        link = home.link()
        if link:
            self.lay.addLayout(row(lab(f"✓ Connected to {link['name']}", wrap=False),
                                   btn("Disconnect", self.unlink, "line"), stretch=0))
        else:
            self.lay.addWidget(lab("Is this the PC with the good graphics card? Share its AI with "
                                   "your other computers at home. They can only talk to the AI, "
                                   "not to your files.", "soft"))
            self.lay.addLayout(row(btn("Use another PC's AI here", self.win.open_home, "line")))
        for r in remote.places():
            theirs = QCheckBox(f"{r.get('name') or 'That PC'} is someone else's")
            theirs.setToolTip("Its AI is then watched like an online one, and passwords don't go there: "
                              "whoever owns that PC could see what the AI reads.")
            theirs.setChecked(remote.foreign(r))
            theirs.toggled.connect(lambda on, r=r: (remote.set_foreign(r, on), self.win.refresh()))
            self.lay.addWidget(theirs)
        if not home.shared():
            self.lay.addLayout(row(btn("Share this PC's AI", self.share, "line")))
            return
        self.lay.addWidget(lab("This PC's AI is shared at home while the PC is on.", "soft"))
        if self.code:
            self.lay.addWidget(lab(self.code, "head"))
            self.lay.addWidget(lab(f"On the other PC: open {NAME}, click \"Home PC\" at the top "
                                   "left and type this code. It works once, for 10 minutes.",
                                   "soft"))
        for gid, name in home.guests():
            self.lay.addLayout(row(lab("✓ " + name, wrap=False), btn(
                "Remove", lambda g=gid: (home.drop_guest(g), self.fill()), "line"), stretch=0))
        self.lay.addLayout(row(btn("Connect another PC" if self.code or home.guests() else
                                   "Show a code", self.new_code, "line"),
                               btn("Stop sharing", self.unshare, "line")))

    def share(self):
        home.share(True)
        self.win.host.check()
        self.new_code()

    def new_code(self):
        self.code = home.new_code()
        self.fill()

    def unshare(self):
        home.share(False)
        self.win.host.check()
        self.code = ""
        self.fill()

    def unlink(self):
        home.unlink()
        self.win.set_home(False)
        self.win.open_settings()


class SecurityCard(QFrame):
    """Settings: how many small AIs decide what the assistant may do."""
    TEXTS = {"low": ("Low", "One small AI decides."),
             "medium": ("Medium", "Two decide. If one says no, it doesn't happen."),
             "high": ("High", "Five decide and talk about it until all agree. Each can say a final "
                      "no that the others can't talk it out of. This is slow.")}

    def __init__(self, win):
        super().__init__()
        self.setObjectName("card")
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)
        lay.addWidget(lab("Security", "sub"))
        lay.addWidget(lab("Small AIs on this PC decide whether MCOS AI may do something, so you aren't "
                          "asked. They're never by the maker of the AI they watch. Administrator "
                          "commands, buying, and typing your password into a website still need "
                          "your yes, unless you pick \"Full autonomy\" under the message box. That "
                          "only counts for your own AIs. For online ones, these also check every "
                          "file they want to read.", "soft"))
        self.levels = {}
        for key, (name, about) in self.TEXTS.items():
            b = self.levels[key] = QRadioButton(name)
            b.setChecked(overseers.level() == key)
            b.clicked.connect(lambda _, k=key: self.pick(k))
            lay.addWidget(b)
            t = lab(about, "soft")
            t.setContentsMargins(26, 0, 0, 4)
            lay.addWidget(t)
        self.state = lab("", "soft")
        lay.addWidget(self.state)
        win.setup.changed.connect(self.show_state)
        self.show_state()

    def pick(self, key):
        config.update(security=key)
        self.win.setup.guards_off = ""
        self.win.keep_overseers()
        self.show_state()

    def show_state(self):
        watched, setup = self.win.watched(), self.win.setup
        if not watched:
            return self.state.setText("")
        have = overseers.installed()
        us, todo = overseers.team(watched[0], have), overseers.needed(watched[0], have)
        names = ", ".join(f"{o.name} ({o.maker})" for o in us)
        if not todo:
            self.state.setText(f"✓ {names}")
        elif setup.guards_off:
            self.state.setText(f"{setup.guards_off} Until they're here, MCOS AI asks you.")
        else:
            self.state.setText(f"{names}: {sum(o.gb for o in todo):.0f} GB to download. Until "
                               "they're here, MCOS AI asks you.")


class GitHubCard(QFrame):
    """Settings: lets the AIs open pull requests as the person."""

    def __init__(self, settings):
        super().__init__()
        self.setObjectName("card")
        self.settings = settings
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 14, 14, 14)
        self.lay.setSpacing(8)
        self.fill()

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab("GitHub", "sub"))
        self.lay.addWidget(lab("AIs can read and copy your projects, open pull requests, comment and review. They never see "
                               "the sign-in, never change a project directly, and only merge when you say yes.", "soft"))
        if github.token():
            until = f", until {github.until()}" if github.until() else ""
            self.lay.addLayout(row(lab(f"✓ Signed in as {github.user()}{until}", wrap=False), btn(
                "Sign out", lambda: (github.sign_out(), self.fill()), "line"), stretch=0))
            care = QCheckBox("Look after pull requests that your own AI opened: fix failed checks and answer comments")
            care.setChecked(github_watch.on())
            care.toggled.connect(github_watch.switch)
            self.lay.addWidget(care)
            return
        if shutil.which("gh"):            # the GitHub command line is here, maybe signed in
            self.lay.addLayout(row(btn("Use the sign-in of the GitHub command line", self.from_gh, "line")))
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Paste the token from GitHub here")
        self.token.returnPressed.connect(lambda: self.sign_in(self.token.text()))
        self.lay.addLayout(row(btn("1. Make a token on GitHub", lambda: open_link(github.NEW_TOKEN_URL),
                                   "line")))
        self.lay.addLayout(row(self.token, btn("2. Sign in", lambda: self.sign_in(self.token.text()),
                                               "main"), stretch=0))

    def from_gh(self):
        token = github.from_gh_cli()
        if not token:
            return self.settings.say("The GitHub command line isn't signed in here. Use a token instead.", True)
        self.sign_in(token)

    def sign_in(self, token):
        if not token.strip():
            return self.settings.say("Paste the token first.", True)
        self.settings.say("Signing in…")

        def done(login):
            try:
                self.fill()
                self.settings.say(f"Signed in to GitHub as {login}.")
            except RuntimeError:
                pass                      # Settings was closed meanwhile

        def failed(why):
            try:
                self.settings.say(why, True)
            except RuntimeError:
                pass
        background(lambda w: github.save(token.strip()), done, failed)


class BrowsersCard(QFrame):
    """Settings: the browsers no AI can reach. Only shows it, there's nothing to switch off."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)
        lay.addWidget(lab("Your own browsers", "sub"))
        lay.addWidget(lab("No AI can open them, see their windows or read their cookies, "
                          "passwords and history. The AI has its own MC-Browser with its own "
                          "cookies, marked \"MCOS AI's browser\". Everything it does on the web "
                          "happens there. It stays out of your way until you open it.", "soft"))
        found = browsers.names()
        lay.addWidget(lab("✓ " + ", ".join(found) if found else "None found on this PC.",
                          "soft"))
        if own_browser.AVAILABLE:
            self.note = lab("To sign in somewhere for the AI, or to see what it did.", "soft")
            lay.addLayout(row(btn("Open the AI's browser", self.open)))
            lay.addWidget(self.note)

    def open(self):
        def say(text):
            if not sip.isdeleted(self):
                self.note.setText(text)
        say("Opening…")
        background(lambda w: own_browser.show(w.progress.emit), lambda _: say("It's open."),
                   lambda e: say(f"That didn't work: {e}"), say)


# --- private chats -----------------------------------------------------------------------------------

class PrivatePage(Page):
    """Looks the same whether a saved private chat exists or not, so nobody can tell from it."""

    def __init__(self, win):
        super().__init__(480)
        self.win = win
        self.lay.addWidget(lab("Private chat", "head"))
        self.lay.addWidget(lab("For things nobody else should read. It isn't in the list of chats, and nothing "
                               "you write here is ever sent to Anthropic, OpenAI or any other company. No "
                               "setting changes that."))
        self.where = QComboBox()
        self.fill_places()
        self.lay.addWidget(Progress(win.setup))
        self.note = lab("", "bad")
        self.lay.addWidget(self.note)
        f, lay = box()
        lay.addWidget(lab("Without a passphrase", "sub"))
        lay.addWidget(lab("It isn't saved. When you close it, it's gone.", "soft"))
        self.quick = btn("Start", self.start_unsaved, "main")
        lay.addLayout(row(self.quick))
        self.lay.addWidget(f)
        f, lay = box()
        lay.addWidget(lab("Come back to one you saved", "sub"))
        self.old = self._secret("Your passphrase", self.open)
        lay.addWidget(self.old)
        lay.addLayout(row(btn("Open", self.open, "line")))
        self.lay.addWidget(f)
        f, lay = box()
        lay.addWidget(lab("Start one you can come back to", "sub"))
        self.a = self._secret("Choose a passphrase", self.create)
        self.b = self._secret("The same passphrase again", self.create)
        lay.addWidget(self.a)
        lay.addWidget(self.b)
        lay.addWidget(lab("It's saved encrypted. If you forget the passphrase, nobody can open it again.", "soft"))
        self.new = btn("Start and save", self.create, "line")
        lay.addLayout(row(self.new))
        self.lay.addWidget(f)
        self.lay.addStretch(1)
        self.quick.setFocus()
        win.setup.changed.connect(self.setup_changed)
        self.setup_changed()

    def fill_places(self):
        """This PC, and the servers of the Server Link network. The last pick stays, also while it's off."""
        there, last = remote.servers(), config.load().get("private_server") or {}
        if not there and not last:
            if shutil.which("server-link"):
                self.lay.addWidget(lab("It runs on this PC. To run it on your server, turn on the connected AI there "
                                       "in Server Link.", "soft"))
            return
        self.where.addItem("This PC")
        for r in there:
            self.where.addItem(r["name"], {"id": r["server"], "name": r["name"]})
        if last and not any(r["server"] == last["id"] for r in there):
            self.where.addItem(f"{last['name']} (not on right now)", last)
        for i in range(1, self.where.count()):
            if last and self.where.itemData(i)["id"] == last["id"]:
                self.where.setCurrentIndex(i)
        self.where.activated.connect(lambda _: config.update(private_server=self.where.currentData()))
        self.lay.addLayout(row(lab("Runs on", wrap=False), self.where))
        self.lay.addWidget(lab("On a server, what you write goes there encrypted through Server Link, and nothing "
                               "is saved there. Only pick a computer you trust: whoever controls it could read along.",
                               "soft"))

    @staticmethod
    def _secret(hint, enter):
        x = QLineEdit()
        x.setEchoMode(QLineEdit.EchoMode.Password)
        x.setPlaceholderText(hint)
        x.returnPressed.connect(enter)
        return x

    def setup_changed(self):
        for b in (self.quick, self.new):
            b.setEnabled(self.win.setup.job is None)

    def with_ai(self, then, p=None):
        """then(profile) once there's an AI for private chats where it should run. p: a chat's own profile,
        which may do already. False when that can't be now."""
        server = self.where.currentData()
        sid = server and server["id"]
        at = remote.server(sid) if sid else None
        self.note.setText("")
        if sid and not at:
            self.note.setText(f"The AI on {server['name']} isn't on right now. Turn it on, or pick This PC.")
            return False
        have = [x for x in ([p] if p else []) + config.private() if x.get("ollama_name")
                and x.get("server") == sid and (sid or not x.get("home"))]
        if have:
            then(have[0])
            return True
        if self.win.setup.job:
            self.note.setText("An AI is still downloading. Wait until that's done.")
            return False
        self.win.setup.start(use="support", at=at, then=lambda new: then(
            config.save_profile({"server": sid}, new["id"])))
        return True

    def here(self):
        """Whether they're still on this page (a download takes a while)."""
        return self.win.stack.currentWidget() is self

    def start_unsaved(self):
        self.with_ai(lambda p: self.here() and self.win.start_private(secure.Unsaved(), {}, p))

    def open(self):
        for p in config.private():
            if not secure.exists(p["id"]):
                continue
            try:
                vault, data = secure.Vault.open(p["id"], self.old.text())
            except (secure.WrongPassphrase, OSError, ValueError):
                continue

            def ready(ai, p=p):
                if not self.here():
                    return vault.lock()
                if ai is not p:           # it ran somewhere else until now
                    p = config.save_profile({k: ai.get(k) for k in AI_KEYS}, p["id"])
                self.win.start_private(vault, data, p)
            if not self.with_ai(ready, p):
                vault.lock()
            return
        self.old.clear()
        self.note.setText("That passphrase doesn't open a private chat.")

    def create(self):
        secret = self.a.text()
        if len(secret) < 6:
            return self.note.setText("Use at least 6 characters.")
        if secret != self.b.text():
            return self.note.setText("The two passphrases aren't the same.")

        def ready(ai):
            if not self.here():
                return                    # they went somewhere else meanwhile
            # (one that no saved chat uses can be this chat's)
            p = config.save_profile({k: ai.get(k) for k in ("use", *AI_KEYS)},
                                    None if secure.exists(ai["id"]) else ai["id"])
            self.win.start_private(secure.Vault.create(p["id"], secret), {}, p)
        self.with_ai(ready)


# which AI a private chat uses, and where that runs
AI_KEYS = ("prefer", "ctx", "model_id", "ollama_name", "model_label", "home", "server")


# --- Minecraft ----------------------------------------------------------------------------------------

class MinecraftCard(QFrame):
    """Settings: the brains that learn to play Minecraft (with the AI Control mod)."""

    def __init__(self, settings):
        super().__init__()
        self.setObjectName("card")
        self.settings = settings
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 14, 14, 14)
        self.lay.setSpacing(8)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.fill()

    def on(self):
        return any(p.get("use") == "game" for p in config.profiles())

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab("Minecraft", "sub"))
        if not self.on():
            self.lay.addWidget(lab("An empty AI that learns to play from points, with the AI "
                                   "Control mod.", "soft"))
            self.lay.addLayout(row(btn("Turn on", self.turn_on, "line")))
            return
        self.pick = QComboBox()
        for bid, name in brain.brains():
            self.pick.addItem(name, bid)
        self.pick.setCurrentIndex(max(0, self.pick.findData(brain.active())))
        self.pick.activated.connect(self.picked)
        more = tool("⋯", None, "small", "More for this brain")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        for text, slot in (("New empty brain…", self.create), ("Rename…", self.rename),
                           ("Export…", self.export), ("Import…", self.import_),
                           ("Delete…", self.delete)):
            menu.addAction(text, slot)
        more.setMenu(menu)
        self.lay.addLayout(row(lab("Brain that plays:", wrap=False), self.pick, more))
        lead = QCheckBox("A ready-made AI leads: it reads the game chat, talks, and picks what "
                         "to do")
        lead.setToolTip("The first time, it's downloaded (about 1.4 to 2.6 GB).")
        lead.setChecked(brain.leader_on())
        lead.toggled.connect(lambda on: brain.set_leader(on))
        self.lay.addWidget(lead)
        self.live = lab("", "soft")
        self.lay.addWidget(self.live)
        self.refresh()
        self.timer.start(2000)

    def turn_on(self):
        config.save_profile({"use": "game", "engine": "brain", "model_label": "Minecraft brain"})
        self.fill()

    def picked(self, i):
        brain.set_active(self.pick.itemData(i))
        self.settings.say("Minecraft uses it the next time it starts a world.")
        self.refresh()

    def refresh(self):
        seen = brain.last_seen()
        lines = ["Minecraft is connected and it's learning." if seen is not None and seen < 10
                 else "Not playing now. Start Minecraft with the AI Control mod."]
        if seen is not None and seen < 10:
            try:
                with open(os.path.join(brain.game_dir(), "team.json")) as f:
                    t = json.load(f)
                lines.append(f"Playing now: {t.get('bot')}"
                             + (f" ({t['reason']})" if t.get("reason") else ""))
                if t.get("status"):
                    lines.append(f"Leader: {t['status']}")
            except (OSError, ValueError):
                pass
        i = brain.info(brain.brain_path())
        lines.append(f"Learned from {i.get('steps', 0):,} steps, {i.get('points', 0):g} points."
                     if i else "This brain is still empty.")
        self.live.setText("\n".join(lines))

    def ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Name:", text=text)
        return name.strip() if ok else ""

    def create(self):
        if name := self.ask_name("New empty brain", f"Brain {len(brain.brains()) + 1}"):
            brain.create(name)
            self.fill()

    def rename(self):
        if name := self.ask_name("Rename brain", self.pick.currentText()):
            brain.rename(brain.active(), name)
            self.fill()

    def delete(self):
        if QMessageBox.question(self, NAME, f"Delete \"{self.pick.currentText()}\" and everything "
                                "it learned?") == QMessageBox.StandardButton.Yes:
            brain.delete(brain.active())
            self.fill()

    def export(self):
        if not mc_team.bots_on_disk(brain.brain_path()):
            return self.settings.say("This brain hasn't learned anything yet.")
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in self.pick.currentText())
        dest, _ = QFileDialog.getSaveFileName(self, "Export brain", os.path.expanduser(
            f"~/{safe or 'brain'}.zip"), "Brain (*.zip)")
        if not dest:
            return
        dest = dest if dest.endswith(".zip") else dest + ".zip"
        try:
            brain.export_brain(brain.active(), dest)
            self.settings.say(f"Saved as {dest}")
        except OSError as e:
            self.settings.say(f"Couldn't save there: {e.strerror}", True)

    def import_(self):
        src, _ = QFileDialog.getOpenFileName(self, "Import brain", os.path.expanduser("~"),
                                             "Brain (*.zip *.npz)")
        name = src and self.ask_name("Name the brain", os.path.splitext(os.path.basename(src))[0])
        if not name:
            return
        try:
            brain.import_brain(src, name)
            self.fill()
        except brain.BadBrain as e:
            self.settings.say(str(e), True)
        except OSError as e:
            self.settings.say(f"Couldn't read that file: {e.strerror}", True)
