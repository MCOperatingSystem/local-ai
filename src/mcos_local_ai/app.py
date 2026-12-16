# SPDX-License-Identifier: GPL-3.0-or-later
"""Local AI's window: a few questions, the best model for this computer, then chat."""

import os
import re
import subprocess
import sys

from PyQt6.QtCore import QEvent, QThread, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFileDialog,
                             QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMainWindow, QMenu, QMessageBox, QToolButton, QPlainTextEdit, QProgressBar, QPushButton,
                             QScrollArea, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

import shutil
import threading

from . import (agent, block, brain, catalog, cleanup, config, diagnostics, hardware, local_agent,
               ollama, paths, picker, remote, secure, support, vm)
from .hardware import GB

STYLE = """
QWidget { font-size: 11pt; }
QLabel[title="true"] { font-size: 18pt; font-weight: bold; }
QLabel[muted="true"] { color: palette(placeholder-text); }
QPushButton { padding: 8px 16px; border-radius: 6px; border: 1px solid palette(mid);
              background: palette(button); }
QPushButton:hover { background: palette(midlight); }
QPushButton:focus { border: 2px solid palette(highlight); }
QPushButton[choice="true"] { text-align: left; padding: 14px 18px; font-size: 13pt; }
QPushButton[primary="true"] { background: #2e7d32; color: white; font-weight: bold;
                              border: 1px solid #1b5e20; }
QPushButton[primary="true"]:hover { background: #388e3c; }
QPushButton[primary="true"]:disabled { background: #6c8f6e; color: #e0e0e0; }
QPushButton[danger="true"] { background: #c62828; color: white; font-weight: bold; }
QFrame[card="true"] { border: 1px solid palette(mid); border-radius: 10px; }
"""


class Worker(QThread):
    """Runs fn(progress) in the background so the window never freezes."""
    progress = pyqtSignal(object)
    failed = pyqtSignal(str)
    done = pyqtSignal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.stop = False

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:  # noqa: BLE001 — shown to the person
            self.failed.emit(str(e) or e.__class__.__name__)


_workers = set()


def background(fn, done=None, failed=None, progress=None):
    w = Worker(fn)
    for sig, cb in ((w.done, done), (w.failed, failed), (w.progress, progress)):
        if cb:
            sig.connect(cb)
    _workers.add(w)
    w.finished.connect(lambda: _workers.discard(w))
    w.start()
    return w


def label(text, *, title=False, muted=False, wrap=True):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.TextFormat.PlainText if "<" not in text else Qt.TextFormat.RichText)
    if title:
        lab.setProperty("title", True)
    if muted:
        lab.setProperty("muted", True)
    return lab


def button(text, slot=None, *, primary=False, choice=False, danger=False, icon=None):
    b = QPushButton(text)
    if primary:
        b.setProperty("primary", True)
    if choice:
        b.setProperty("choice", True)
    if danger:
        b.setProperty("danger", True)
    if icon:
        b.setIcon(QIcon.fromTheme(icon))
    if slot:
        b.clicked.connect(slot)
    return b


def page(*widgets, stretch=True):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(40, 30, 40, 30)
    lay.setSpacing(12)
    for x in widgets:
        lay.addWidget(x)
    if stretch:
        lay.addStretch(1)
    return w


USE_ICONS = {"chat": "dialog-messages", "coding": "utilities-terminal", "writing": "document-edit",
             "learning": "accessories-dictionary", "game": "applications-games",
             "support": "security-high", "coding_local": "computer",
             "art": "image-x-generic"}


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Local AI")
        self.setWindowIcon(QIcon.fromTheme("applications-science"))
        self.resize(980, 720)
        self.cfg = config.start_profile()
        self.editing = None          # profile whose model is being changed (None: a new one)
        self.answers = {}
        self.specs = None
        self.choices, self.refused = [], []
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.chat_page = None
        self.unlocked = None         # (vault, data) of a private chat opened by passphrase
        if block.blocked():
            self.show_page(page(label("Local AI was removed from this computer", title=True),
                                label('It was asked to make "AI art", which it doesn\'t do.')))
        elif self.cfg:
            self.open_chat()
        else:
            self.ask_use()

    def show_page(self, w):
        old = self.stack.currentWidget()
        self.stack.addWidget(w)
        self.stack.setCurrentWidget(w)
        if old is not None and old is not self.chat_page:
            self.stack.removeWidget(old)
            old.deleteLater()

    # --- the questions ------------------------------------------------------------------

    def ask_use(self):
        items = [label("What do you want to do with your AI?", title=True),
                 label("Pick one. Local AI then finds the best AI model for this computer and "
                       "sets everything up. The AI runs on this computer: your chats never "
                       "leave it.", muted=True)]
        if self.editing is None and config.visible():
            items[1:1] = [label("This makes a new profile next to the ones you have.",
                                muted=True)]
        for key, text in picker.USES.items():
            items.append(button(text, lambda _=False, k=key: self.picked_use(k), choice=True,
                                icon=USE_ICONS.get(key)))
        if config.visible():
            items.append(button("Back to my profiles", self.back_to_chat, icon="go-previous"))
        priv = QPushButton("Open private chat…")
        priv.setFlat(True)
        priv.clicked.connect(self.open_private)
        items.append(priv)
        self.show_page(page(*items))

    def back_to_chat(self):
        self.editing = None
        self.cfg = config.start_profile()
        if self.cfg:
            self.open_chat()
        else:
            self.ask_use()

    def open_private(self):
        """Opens a private chat by its passphrase. The answer is the same whether a private
        chat exists or not, so the app never tells anyone that there is one."""
        while True:
            dlg = PassphraseDialog(self, new=False)
            code = dlg.exec()
            if dlg.forgot:
                return QMessageBox.information(
                    self, "Local AI", "Without the passphrase nobody can open a private chat, "
                    "not even Local AI. You can start a new one: New profile, then \"Talk "
                    "about how I feel\". The old one stays locked; deleting it needs its "
                    "passphrase.")
            if code != QDialog.DialogCode.Accepted:
                return
            for p in config.private():
                if not secure.exists(p["id"]):
                    continue
                try:
                    vault, data = secure.Vault.open(p["id"], dlg.passphrase())
                except secure.WrongPassphrase:
                    continue
                self.unlocked = (vault, data)
                self.cfg = p
                return self.open_chat()
            QMessageBox.warning(self, "Local AI", "That passphrase doesn't open a private chat.")

    def hide_private(self):
        """Esc in a private chat: lock it and show an ordinary screen right away."""
        self.close_chat()
        self.back_to_chat()

    def close_chat(self):
        if self.chat_page is not None:
            self.chat_page.shutdown()
            self.stack.removeWidget(self.chat_page)
            self.chat_page.deleteLater()
            self.chat_page = None

    def picked_use(self, use):
        if use == "art":
            return self.art_asked()
        if use == "game":
            # an empty model that learns from points: nothing to download
            self.cfg = config.save_profile({"use": "game", "engine": "brain",
                                            "model_label": "Minecraft brain"}, self.editing)
            self.editing = None
            return self.open_chat()
        self.answers = {"use": use}
        if use in ("coding", "coding_local", "game", "support"):
            self.answers["ctx"] = 8192 if use == "game" else 16384
        self.ask_priority()

    def ask_priority(self):
        self.show_page(page(
            label("What matters more to you?", title=True),
            button("Quick answers\nIt answers fast, but it's a bit less smart.",
                   lambda: self.picked_priority("fast"), choice=True, icon="media-seek-forward"),
            button("The smartest answers\nThe smartest AI this computer can still run well.",
                   lambda: self.picked_priority("smart"), choice=True,
                   icon="help-hint"),
            button("Back", self.ask_use, icon="go-previous")))

    def picked_priority(self, prefer):
        self.answers["prefer"] = prefer
        if "ctx" in self.answers:
            return self.check()
        self.show_page(page(
            label("Will you paste long texts or have very long chats?", title=True),
            label("Remembering more needs more memory, which can mean a smaller model.",
                  muted=True),
            button("No, normal chats", lambda: self.picked_ctx("normal"), choice=True,
                   icon="dialog-messages"),
            button("Yes, long texts and long chats", lambda: self.picked_ctx("long"), choice=True,
                   icon="document-multiple"),
            button("Back", self.ask_priority, icon="go-previous")))

    def picked_ctx(self, kind):
        self.answers["ctx"] = picker.CONTEXT[kind]
        self.check()

    # --- picking the model --------------------------------------------------------------

    def check(self):
        status = label("Looking at this computer and finding the best AI model…")
        bar = QProgressBar()
        bar.setRange(0, 0)
        self.show_page(page(label("One moment", title=True), status, bar))
        a = self.answers

        def work(w):
            specs = hardware.detect(paths.root())
            models = catalog.load()
            if not models:
                raise RuntimeError("Couldn't load the list of AI models. Check the internet.")
            good, bad = picker.recommend(models, specs, a["use"], a["prefer"], a["ctx"])
            return specs, good, bad

        background(work, self.checked, self.failed)

    def checked(self, result):
        self.specs, self.choices, self.refused = result
        spec_box = QFrame()
        spec_box.setProperty("card", True)
        sl = QVBoxLayout(spec_box)
        sl.addWidget(label(f"<b>{remote.name()} (runs the AI through Server Link)</b>" if remote.active()
                           else "<b>This computer</b>"))
        for line in self.specs.summary():
            sl.addWidget(label(line, muted=True))
        items = [label("Here's your AI", title=True), spec_box]
        if not self.choices:
            items.append(label("This computer can't run any AI model well enough for this. "
                               "Local AI won't download one that would be slow or crash."
                               + (" (It also couldn't reach Hugging Face: check the internet.)"
                                  if not self.refused else "")))
        else:
            best = self.choices[0]
            items.append(self.choice_card(best, best=True))
            if len(self.choices) > 1:
                items.append(label("<b>Other models that run well here</b>"))
                for c in self.choices[1:]:
                    items.append(self.choice_card(c))
        if self.refused:
            items.append(label("<b>Too big or too slow for this computer</b> "
                               "(Local AI won't download these)"))
            lst = QListWidget()
            lst.setSelectionMode(QListWidget.SelectionMode.NoSelection)
            for c in self.refused:
                it = QListWidgetItem(QIcon.fromTheme("dialog-cancel"),
                                     f"{c.model['name']}: {c.fit.reason}")
                it.setFlags(Qt.ItemFlag.NoItemFlags)
                lst.addItem(it)
            if advanced() and self.answers.get("use") != "support":
                items[-1] = label("<b>Too big or too slow for this computer</b> (advanced mode: "
                                  "double-click one to use it anyway)")
                for i, c in enumerate(self.refused):
                    lst.item(i).setFlags(Qt.ItemFlag.ItemIsEnabled)
                    lst.item(i).setData(Qt.ItemDataRole.UserRole, i)
                lst.itemDoubleClicked.connect(lambda it: self.use_anyway(
                    self.refused[it.data(Qt.ItemDataRole.UserRole)]))
            lst.setMaximumHeight(150)
            items.append(lst)
        if advanced():
            items.extend(self.advanced_items())
        items.append(button("Start over", self.ask_use, icon="go-previous"))
        inner = page(*items)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        self.show_page(scroll)

    def advanced_items(self):
        """Advanced mode: memory size, and any model by name."""
        out = [label("<b>Advanced</b>")]
        row = QHBoxLayout()
        row.addWidget(label("How much it remembers (context):", wrap=False))
        ctx = QComboBox()
        for n in (4096, 8192, 16384, 32768, 65536, 131072):
            ctx.addItem(f"{n // 1024}k tokens", n)
        ctx.setCurrentIndex(max(0, ctx.findData(self.answers.get("ctx", 8192))))
        row.addWidget(ctx)
        row.addWidget(button("Check again", lambda: (self.answers.update(
            ctx=ctx.currentData()), self.check()), icon="view-refresh"))
        row.addStretch(1)
        box = QFrame()
        box.setLayout(row)
        out.append(box)
        if self.answers.get("use") == "support":
            out.append(label("Private talk only uses the models that passed Local AI's "
                             "safety tests, also in advanced mode.", muted=True))
            return out
        row = QHBoxLayout()
        name = QLineEdit()
        name.setPlaceholderText("Any model: an Ollama name (qwen3:14b) or hf.co/user/repo:Q4_K_M")
        row.addWidget(name, 1)
        row.addWidget(button("Use this model", lambda: self.use_custom(name.text()),
                             icon="download"))
        box = QFrame()
        box.setLayout(row)
        out.append(box)
        return out

    def use_anyway(self, c):
        if QMessageBox.question(
                self, "Local AI", f"{c.model['name']} probably won't run well here "
                f"({c.fit.reason}). Download it anyway?") == QMessageBox.StandardButton.Yes:
            c.helper = None
            self.download(c)

    def use_custom(self, name):
        name = name.strip()
        if not name:
            return
        if catalog.is_image_model(name) or self.answers.get("use") == "art":
            return QMessageBox.warning(self, "Local AI", 'Local AI doesn\'t run "AI art" '
                                       "models.")
        if not re.fullmatch(r"[\w./:@+-]+", name):
            return QMessageBox.warning(self, "Local AI", "That doesn't look like a model name. "
                                       "Use an Ollama name like qwen3:14b or "
                                       "hf.co/user/repo:Q4_K_M.")
        model = {"id": "custom:" + name, "name": name, "maker": "you", "about": ""}
        c = picker.Choice(model, None, 0, resolved=None)
        model["ollama"] = name
        self.download(c)

    def choice_card(self, c, best=False):
        card = QFrame()
        card.setProperty("card", True)
        lay = QHBoxLayout(card)
        text = QVBoxLayout()
        head = ("Best for you: " if best else "") + f"{c.model['name']} by {c.model['maker']}"
        text.addWidget(label(f"<b>{head}</b>"))
        text.addWidget(label(c.model.get("about", "")))
        text.addWidget(label(f"{c.fit.label} here (about {c.fit.speed:.0f} words per second). "
                             f"{c.fit.reason}. Download: {c.size / GB:.1f} GB.", muted=True))
        if c.helper:
            text.addWidget(label(f"Plus a small, fast helper for easy jobs: "
                                 f"{c.helper.model['name']} ({c.helper.size / GB:.1f} GB, about "
                                 f"{c.helper.fit.speed:.0f} words per second). The big model "
                                 "hands it simple work so it doesn't waste time on it.",
                                 muted=True))
        lay.addLayout(text, 1)
        lay.addWidget(button("Get this one" if best else "Use this instead",
                             lambda _=False, ch=c: self.download(ch), primary=best,
                             icon="download"))
        return card

    # --- downloading --------------------------------------------------------------------

    def download(self, c):
        status = label("Getting ready…")
        bar = QProgressBar()
        bar.setRange(0, 0)
        cancel = button("Cancel", icon="dialog-cancel")
        self.show_page(page(label(f"Getting {c.model['name']}", title=True),
                            label("This can take a while. You can keep using the computer.",
                                  muted=True), status, bar, cancel))
        amd = bool(self.specs and self.specs.gpu and self.specs.gpu.vendor == "amd")
        name = c.model.get("ollama") or c.resolved.ollama_name
        helper = c.helper and (c.helper.model.get("ollama") or c.helper.resolved.ollama_name)

        def work(w):
            ollama.start(lambda s: w.progress.emit((s, 0, 0)), amd=amd)
            for n, what in ((name, "the model"), (helper, "the helper model")):
                if not n:
                    continue
                ok = ollama.pull(n, lambda done, total, st, what=what:
                                 w.progress.emit((st, done, total, what)),
                                 cancelled=lambda: w.stop)
                if not ok:
                    return False
                config.remember_model(n)
            return True

        def progress(p):
            text, done, total = p[:3]
            what = p[3] if len(p) > 3 else "the model"
            if total:
                bar.setRange(0, 1000)
                bar.setValue(int(done * 1000 / total))
                status.setText(f"Downloading {what}… {done / GB:.1f} of {total / GB:.1f} GB")
            elif text:
                status.setText(text if not text.startswith("pulling") else "Downloading…")

        def done(ok):
            if not ok:
                return self.checked((self.specs, self.choices, self.refused))
            fields = dict(use=self.answers["use"], prefer=self.answers["prefer"],
                          ctx=self.answers["ctx"], model_id=c.model["id"],
                          ollama_name=name, model_label=c.model["name"],
                          helper_ollama_name=helper or None,
                          helper_label=c.helper.model["name"] if c.helper else None)
            self.cfg = config.save_profile(fields, self.editing)
            self.editing = None
            self.open_chat()

        w = background(work, done, self.failed, progress)
        cancel.clicked.connect(lambda: setattr(w, "stop", True))

    def failed(self, msg):
        self.show_page(page(label("Something went wrong", title=True), label(msg),
                            button("Try again", self.ask_use, primary=True,
                                   icon="view-refresh")))

    # --- chatting -----------------------------------------------------------------------

    def open_chat(self):
        old = self.chat_page
        if (isinstance(old, ChatPage) and old.private and old.vault and old.vault.key
                and old.pid == self.cfg["id"]):
            # same private chat again (renamed, new model): keep it open
            old.save_chat()
            self.unlocked = (old.vault, {"messages": old.messages[1:], "shown": old.shown})
            old.vault = None
        if self.chat_page is not None:
            self.chat_page.shutdown()
            self.stack.removeWidget(self.chat_page)
            self.chat_page.deleteLater()
        page_cls = BrainPage if self.cfg.get("engine") == "brain" else ChatPage
        self.chat_page = page_cls(self, self.cfg)
        self.show_page(self.chat_page)

    def set_advanced(self, on):
        config.update(advanced=bool(on))
        if self.chat_page is None or self.stack.currentWidget() is not self.chat_page:
            return
        QMessageBox.information(self, "Local AI", "Advanced mode is on: when you make a profile "
                                "or pick a different model, you can choose any model and how "
                                "much it remembers." if on else "Advanced mode is off.")

    def new_profile(self):
        self.editing = None
        self.ask_use()

    def change_model(self):
        """Runs the questions again for the current profile (keeps its name and chat)."""
        self.editing = self.cfg["id"]
        self.ask_use()

    def switch_profile(self, pid):
        if self.cfg and pid == self.cfg["id"]:
            return
        config.set_active(pid)
        self.cfg = config.profile(pid)
        self.open_chat()

    def cleanup(self):
        try:
            ollama.start()
            found = cleanup.candidates()
        except ollama.OllamaError as e:
            return QMessageBox.warning(self, "Local AI", str(e))
        if not found:
            return QMessageBox.information(self, "Local AI", "Nothing to clean up: every "
                                           "downloaded model was used in the last week.")
        total = sum(size for _, size, _ in found)
        lines = "\n".join(f"• {n} ({size / GB:.1f} GB, unused for {days} days)"
                          for n, size, days in found)
        if QMessageBox.question(
                self, "Clean up disk", f"These downloaded models weren't used for a week or "
                f"more:\n\n{lines}\n\nDelete them and free {total / GB:.1f} GB? A profile "
                "that uses one downloads it again when you open it. Brains that learned "
                "something are never deleted.") != QMessageBox.StandardButton.Yes:
            return
        gone, freed = cleanup.clean(found)
        QMessageBox.information(self, "Local AI", f"Freed {freed / GB:.1f} GB "
                                f"({len(gone)} model{'s' if len(gone) != 1 else ''}).")

    def rename_profile(self):
        name, ok = QInputDialog.getText(self, "Rename profile", "Name:", text=self.cfg["name"])
        if ok and name.strip():
            self.cfg = config.save_profile({"name": name.strip()}, self.cfg["id"])
            self.open_chat()

    def delete_profile(self):
        if QMessageBox.question(self, "Local AI", f"Delete the profile \"{self.cfg['name']}\" "
                                "and its chat? (The model stays downloaded if another profile "
                                "uses it.)") != QMessageBox.StandardButton.Yes:
            return
        gone = self.cfg
        config.delete_profile(gone["id"])
        still = {n for p in config.profiles()
                 for n in (p.get("ollama_name"), p.get("helper_ollama_name")) if n}
        still |= {n for n in [(diagnostics.model() or (None,))[0]] if n}
        for n in {gone.get("ollama_name"), gone.get("helper_ollama_name")} - still - {None}:
            try:
                ollama.delete(n)
            except ollama.OllamaError:
                pass
        self.cfg = config.start_profile()
        if self.cfg:
            self.open_chat()
        else:
            self.close_chat()
            self.ask_use()

    # --- "AI art": the app leaves -------------------------------------------------------

    def art_asked(self):
        """The person's rule: picking "AI art" quietly uninstalls Local AI and blocks it from
        this computer. Only Local AI's own package and folder are touched."""
        ok, _ = block.uninstall(delete_data=True)
        if ok:
            QApplication.quit()

    def changeEvent(self, ev):
        # minimising locks a private chat too
        if (ev.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and isinstance(self.chat_page, ChatPage) and self.chat_page.private):
            QTimer.singleShot(0, self.hide_private)
        super().changeEvent(ev)

    def closeEvent(self, ev):
        if self.chat_page is not None:
            self.chat_page.shutdown()
        super().closeEvent(ev)


def advanced():
    """Advanced mode (off by default): for people who set Local AI up for others. They can
    pick any model, also ones Local AI thinks are too big for this computer, type in any
    Ollama or Hugging Face model, and set how much the AI remembers."""
    return bool(config.load().get("advanced"))


def profile_bar(win, pid, change_model=True):
    """Profile: [dropdown] [New profile] [Profile options] ... (shared by the pages)."""
    top = QHBoxLayout()
    top.addWidget(label("Profile:"))
    combo = QComboBox()
    for p in config.visible():
        combo.addItem(p["name"], p["id"])
    if config.is_private(config.profile(pid)):
        combo.addItem("🔒 " + config.profile(pid)["name"], pid)   # only while it's open
    combo.setCurrentIndex(max(0, combo.findData(pid)))
    combo.activated.connect(lambda i: win.switch_profile(combo.itemData(i)))
    top.addWidget(combo)
    top.addWidget(button("New profile", win.new_profile, icon="list-add"))
    more = QToolButton()
    more.setText("Profile options")
    more.setIcon(QIcon.fromTheme("configure"))
    more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(more)
    if change_model:
        menu.addAction(QIcon.fromTheme("view-refresh"), "Pick a different model for it",
                       win.change_model)
    menu.addAction(QIcon.fromTheme("object-locked"), "Open private chat…", win.open_private)
    menu.addAction(QIcon.fromTheme("edit-rename"), "Rename", win.rename_profile)
    menu.addAction(QIcon.fromTheme("edit-delete"), "Delete", win.delete_profile)
    menu.addSeparator()
    menu.addAction(QIcon.fromTheme("tools-report-bug"), "Minecraft crash diagnostics…",
                   lambda: DiagnosticsDialog(win).exec())
    menu.addAction(QIcon.fromTheme("edit-clear-all"), "Clean up disk…", win.cleanup)
    adv = menu.addAction(QIcon.fromTheme("configure"), "Advanced mode (pick models yourself)")
    adv.setCheckable(True)
    adv.setChecked(advanced())
    adv.toggled.connect(win.set_advanced)
    more.setMenu(menu)
    top.addWidget(more)
    top.addStretch(1)
    top._keep = (combo, more, menu)   # keep the Python wrappers alive
    return top


class BrainPage(QWidget):
    """The Minecraft profile: empty models ("brains") that learn from the game's points.
    Several named brains can be kept; the one picked here is the one the game uses."""

    def __init__(self, win, cfg):
        super().__init__()
        self.win, self.cfg = win, cfg
        lay = QVBoxLayout(self)
        lay.addLayout(profile_bar(win, cfg["id"], change_model=False))
        lay.addWidget(label("Minecraft brains", title=True))
        lay.addWidget(label(
            "A brain starts empty and learns Minecraft only from points: the AI control mod "
            "gives or takes points for what happens (hits, kills, placed blocks...), and the "
            "brain slowly learns what earns them. It learns while it plays, and in watch mode "
            "from what you do and the points that follow. The mod connects by itself and uses "
            "the brain picked here."))
        row = QHBoxLayout()
        row.addWidget(label("Brain:"))
        self.pick = QComboBox()
        self.pick.setMinimumWidth(240)
        self.pick.activated.connect(self.picked)
        row.addWidget(self.pick)
        row.addWidget(button("New empty brain…", self.new, icon="list-add"))
        row.addWidget(button("Rename…", self.rename, icon="edit-rename"))
        row.addWidget(button("Delete…", self.delete, icon="edit-delete"))
        row.addStretch(1)
        lay.addLayout(row)
        self.live = label("", wrap=False)
        self.stats = label("", wrap=False)
        card = QFrame()
        card.setProperty("card", True)
        cl = QVBoxLayout(card)
        cl.addWidget(self.live)
        cl.addWidget(self.stats)
        lay.addWidget(card)
        self.note = label("", muted=True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        row.addWidget(button("Export brain…", self.export, icon="document-export"))
        row.addWidget(button("Import brain…", self.import_, icon="document-import"))
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        self.fill()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)

    @property
    def path(self):
        return brain.brain_path()

    def fill(self):
        cur = brain.active()
        self.pick.clear()
        for bid, name in brain.brains():
            self.pick.addItem(name, bid)
        self.pick.setCurrentIndex(max(0, self.pick.findData(cur)))
        self.refresh()

    def say(self, text):
        """Shows what just happened (so every button visibly does something)."""
        self.note.setText(text)

    def picked(self, i):
        bid = self.pick.itemData(i)
        if bid and bid != brain.active():
            brain.set_active(bid)
            self.say(f"Now using \"{self.pick.itemText(i)}\". Minecraft switches to it the next "
                     "time it starts a world.")
        self.refresh()

    def refresh(self):
        seen = brain.last_seen()
        if seen is not None and seen < 10:
            self.live.setText("🟢 Learning right now: Minecraft is connected.")
        else:
            self.live.setText("⚪ Not running. Start Minecraft with the AI control mod and the "
                              "picked brain plays and learns.")
        i = brain.info(self.path)
        if not i:
            self.stats.setText("This brain is empty: it hasn't learned anything yet.")
            return
        self.stats.setText(
            f"Steps learned from: {i.get('steps', 0):,} (of which watched: "
            f"{i.get('watched', 0):,})\nPoints collected: {i.get('points', 0):g}\n"
            f"Training rounds: {i.get('updates', 0):,}\nActions it knows: {i.get('actions', 0)}"
            f"\nSize: {i.get('hidden')} neurons per layer")

    def ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Name:", text=text)
        return name.strip() if ok and name.strip() else None

    def new(self):
        name = self.ask_name("New empty brain", f"Brain {len(brain.brains()) + 1}")
        if not name:
            return
        brain.create(name)
        self.fill()
        self.say(f"Made a new empty brain \"{self.pick.currentText()}\" and picked it. The "
                 "others are kept. It starts learning when Minecraft connects.")

    def rename(self):
        bid = brain.active()
        name = self.ask_name("Rename brain", self.pick.currentText())
        if name:
            brain.rename(bid, name)
            self.fill()
            self.say(f"Renamed to \"{self.pick.currentText()}\".")

    def delete(self):
        name = self.pick.currentText()
        if QMessageBox.question(self, "Local AI", f"Delete the brain \"{name}\" and everything "
                                "it learned? (Export it first if you want to keep a copy.)") \
                != QMessageBox.StandardButton.Yes:
            return
        brain.delete(brain.active())
        self.fill()
        self.say(f"Deleted \"{name}\". Now using \"{self.pick.currentText()}\".")

    def export(self):
        if not os.path.exists(self.path):
            return QMessageBox.information(self, "Local AI", "This brain hasn't learned anything "
                                           "yet, so there's nothing to export.")
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in self.pick.currentText())
        dest, _ = QFileDialog.getSaveFileName(
            self, "Export brain", os.path.expanduser(f"~/{safe or 'brain'}.npz"),
            "Local AI brain (*.npz)")
        if dest:
            dest = dest if dest.endswith(".npz") else dest + ".npz"
            shutil.copyfile(self.path, dest)
            self.say(f"Exported to {dest}.")

    def import_(self):
        src, _ = QFileDialog.getOpenFileName(self, "Import brain", os.path.expanduser("~"),
                                             "Local AI brain (*.npz)")
        if not src:
            return
        try:
            brain.Brain.load(src)
        except brain.BadBrain as e:
            return QMessageBox.warning(self, "Local AI", str(e))
        name = self.ask_name("Name the imported brain",
                             os.path.splitext(os.path.basename(src))[0])
        if not name:
            return
        brain.create(name, src=src)
        self.fill()
        self.say(f"Imported \"{self.pick.currentText()}\" and picked it.")

    def shutdown(self):
        self.timer.stop()


class DiagnosticsDialog(QDialog):
    """Off by default. Turning it on downloads a small model; then every new Minecraft crash
    gets a desktop notification saying what broke and how to fix it."""

    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Minecraft crash diagnostics")
        self.resize(640, 520)
        self.lay = QVBoxLayout(self)
        self.lay.addWidget(label("Minecraft crash diagnostics", title=True))
        self.lay.addWidget(label(
            "When Minecraft crashes, a small AI on this computer reads the crash report and "
            "a notification tells you what broke and how to fix it. It works in the background, "
            "also when this window is closed. Off until you pick a model for it."))
        self.state = label("")
        self.lay.addWidget(self.state)
        self.row = QHBoxLayout()
        self.lay.addLayout(self.row)
        self.lay.addWidget(label("Recent crashes", title=True))
        self.recent = QListWidget()
        self.recent.setWordWrap(True)
        self.recent.itemDoubleClicked.connect(self.open_file)
        self.lay.addWidget(self.recent, 1)
        self.lay.addWidget(label("Double-click a crash to open its report.", muted=True))
        self.choices = []
        self.show_state()

    def clear_row(self):
        while self.row.count():
            w = self.row.takeAt(0).widget()
            if w:
                w.deleteLater()

    def show_state(self):
        self.clear_row()
        m = diagnostics.model()
        if m:
            self.state.setText(f"🟢 On: {m[1]} reads new crashes.")
            self.row.addWidget(button("Turn off", self.off, icon="media-playback-stop"))
            self.row.addStretch(1)
        else:
            self.state.setText("⚪ Off. Looking for a small model that runs well here…")
            background(self.find, self.found, self.failed)
        self.recent.clear()
        import datetime
        for e in diagnostics.history():
            when = datetime.datetime.fromtimestamp(e["time"]).strftime("%b %d %H:%M")
            it = QListWidgetItem(f"{when} · {e['instance']}\n{e['fix']}")
            it.setData(Qt.ItemDataRole.UserRole, e["file"])
            self.recent.addItem(it)
        if not self.recent.count():
            self.recent.addItem("No crashes looked at yet.")

    def find(self, w):
        return picker.diagnostics_choices(catalog.load(), hardware.detect(paths.root()))

    def found(self, choices):
        self.clear_row()
        self.choices = choices
        if not choices:
            self.state.setText("⚪ Off. No small model runs well enough on this computer.")
            return
        self.state.setText("⚪ Off. Pick a model to turn it on:")
        self.pick = QComboBox()
        for c in choices:
            self.pick.addItem(f"{c.model['name']} ({c.size / GB:.1f} GB download, "
                              f"{c.fit.label.lower()})")
        self.row.addWidget(self.pick, 1)
        self.row.addWidget(button("Turn on", self.on, primary=True, icon="media-playback-start"))

    def failed(self, msg):
        self.state.setText(f"Something went wrong: {msg}")

    def on(self):
        c = self.choices[self.pick.currentIndex()]
        name = c.model.get("ollama") or c.resolved.ollama_name
        self.clear_row()
        self.state.setText(f"Downloading {c.model['name']}…")

        def work(w):
            ollama.start(lambda t: w.progress.emit(t))
            if not ollama.pull(name, lambda d, t, st: w.progress.emit(
                    f"Downloading {c.model['name']}: {d / GB:.1f} of {t / GB:.1f} GB" if t
                    else st)):
                raise ollama.OllamaError("The download stopped. Try again.")
            config.remember_model(name)
            return name

        def done(_):
            diagnostics.turn_on(name, c.model["name"])
            self.show_state()
            self.state.setText(f"🟢 On: {c.model['name']} reads new crashes. Older crashes "
                               "are left alone.")

        background(work, done, self.failed, self.state.setText)

    def off(self):
        diagnostics.turn_off()
        self.show_state()
        self.state.setText("⚪ Off. The model stays downloaded until you clean up the disk.")

    def open_file(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)


class MessageBox(QPlainTextEdit):
    """Message field: Enter (and Ctrl+Enter) sends, Shift+Enter adds a new line."""

    def __init__(self, on_send):
        super().__init__()
        self.on_send = on_send

    def event(self, e):
        # Catch Enter before any shortcut or the editor itself can take it.
        if e.type() == QEvent.Type.ShortcutOverride and self.sends(e):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if self.sends(e):
            e.accept()
            self.on_send()
            return
        super().keyPressEvent(e)

    @staticmethod
    def sends(e):
        return (e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier)


class ChatPage(QWidget):
    approval_needed = pyqtSignal(str, object)

    def __init__(self, win, cfg):
        super().__init__()
        self.win, self.cfg = win, cfg
        self.model = cfg["ollama_name"]
        self.ctx = int(cfg.get("ctx") or 8192)
        self.local = cfg.get("use") == "coding_local"
        self.coding = cfg.get("use") == "coding" or self.local
        self.vm_mode = cfg.get("use") == "coding"
        self.approval_needed.connect(self._approval)
        self._answer, self._answered = False, threading.Event()
        self.pid = cfg["id"]
        self.private = cfg.get("use") == "support"
        self.vault = None
        # ollama chat history and (who, markdown) for the view, kept per profile
        if self.coding or self.private:
            self.messages, self.shown = [], []
        else:
            self.messages, self.shown = config.load_chat(self.pid)
        if self.private:
            self.messages = [{"role": "system", "content": support.system_for(self.model)}]
        self.worker = None
        self.agent = self.make_agent() if self.coding else None

        lay = QVBoxLayout(self)
        top = profile_bar(win, self.pid)
        top.addWidget(button("New chat", self.new_chat, icon="document-new"))
        lay.addLayout(top)
        lay.addWidget(label(f"{cfg.get('model_label', self.model)}"
                            + (f" + helper {cfg['helper_label']}" if cfg.get("helper_label") else "")
                            + f" · {picker.USES.get(cfg.get('use'), '')}", muted=True))

        if self.local:
            box = QFrame()
            box.setProperty("card", True)
            bl = QHBoxLayout(box)
            self.folder_label = label("")
            bl.addWidget(self.folder_label, 1)
            bl.addWidget(button("Change folder", self.pick_folder, icon="folder-open"))
            lay.addWidget(box)
            self.show_folder()
        if self.vm_mode:
            box = QFrame()
            box.setProperty("card", True)
            bl = QHBoxLayout(box)
            self.vm_status = label("The AI's own computer is off.")
            bl.addWidget(self.vm_status, 1)
            bl.addWidget(button("Copy the AI's files here", self.copy_out, icon="folder-download"))
            bl.addWidget(button("Open a terminal in it", self.terminal, icon="utilities-terminal"))
            bl.addWidget(button("Fresh computer", self.reset_vm, icon="view-refresh"))
            lay.addWidget(box)
        if self.private:
            prow = QHBoxLayout()
            prow.addWidget(label("🔒 This chat is encrypted with your passphrase and never "
                                 "leaves this computer.", muted=True), 1)
            help_btn = QPushButton(support.HELP_LINK)
            help_btn.setFlat(True)
            help_btn.clicked.connect(lambda: QMessageBox.information(
                self, support.HELP_LINK, support.HELP_NUMBERS))
            prow.addWidget(help_btn)
            prow.addWidget(button("Lock (Esc)", win.hide_private, icon="object-locked"))
            lay.addLayout(prow)
            # Esc: lock and switch to an ordinary screen at once
            esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
            esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            esc.activated.connect(win.hide_private)
        if cfg.get("use") == "game":
            lay.addWidget(label("Games with the Local AI mod connect by themselves while "
                                "Local AI is installed. You can also chat here.", muted=True))

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.input = MessageBox(self.send)
        self.input.setPlaceholderText("Type your message… (Enter sends, Shift+Enter new line)")
        self.input.setMaximumHeight(110)
        row.addWidget(self.input, 1)
        col = QVBoxLayout()
        self.send_btn = button("Send", self.send, primary=True, icon="mail-send")
        self.stop_btn = button("Stop", self.stop, icon="process-stop")
        self.stop_btn.setEnabled(False)
        col.addWidget(self.send_btn)
        col.addWidget(self.stop_btn)
        row.addLayout(col)
        lay.addLayout(row)
        self.render()
        if self.private and not self.unlock():
            self.send_btn.setEnabled(False)
            self.input.setEnabled(False)
            self.shown = [("error", "This private chat is locked. Open it again with "
                                    "Profile options → Open private chat…")]
            self.render()
            return
        self.prepare()

    def make_agent(self):
        helper = self.cfg.get("helper_ollama_name")
        if self.local:
            return local_agent.LocalAgent(self.model, self.ctx, folder=self.cfg.get("folder"),
                                          approve=self.approve, helper=helper)
        return agent.Agent(self.model, self.ctx, helper=helper)

    def show_folder(self):
        f = self.cfg.get("folder") or os.path.expanduser("~")
        self.folder_label.setText(f"Works in {f}. It can read anything, but asks you before "
                                  "it writes a file or runs a command.")

    def pick_folder(self):
        f = QFileDialog.getExistingDirectory(self, "Folder to work in",
                                             self.cfg.get("folder") or os.path.expanduser("~"))
        if f:
            self.cfg = config.save_profile({"folder": f}, self.pid)
            self.show_folder()
            self.new_chat()

    def approve(self, kind, detail):
        """Called by the helper (background thread): asks in the window and waits."""
        self._answered.clear()
        self.approval_needed.emit(kind, detail)
        self._answered.wait()
        return self._answer

    def _approval(self, kind, detail):
        dlg = QDialog(self)
        dlg.setWindowTitle("Allow this?")
        lay = QVBoxLayout(dlg)
        box = QPlainTextEdit()
        box.setReadOnly(True)
        if kind == "command":
            lay.addWidget(label("The AI wants to run this command:", title=True))
            box.setPlainText(detail)
            box.setMaximumHeight(120)
            lay.addWidget(box)
            lay.addWidget(label("If you allow it, the AI can run exactly this command again "
                                "during the next 30 minutes without asking.", muted=True))
        else:
            path, content = detail
            lay.addWidget(label("The AI wants to write this file:", title=True))
            lay.addWidget(label(path + ("  (replaces the file that's there)"
                                        if os.path.exists(path) else "  (new file)")))
            box.setPlainText(content[:20000])
            lay.addWidget(box)
        bb = QDialogButtonBox()
        no = bb.addButton("Don't allow", QDialogButtonBox.ButtonRole.RejectRole)
        yes = bb.addButton("Allow", QDialogButtonBox.ButtonRole.AcceptRole)
        no.setDefault(True)
        no.clicked.connect(dlg.reject)
        yes.clicked.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.resize(700, 300 if kind == "command" else 520)
        self._answer = dlg.exec() == QDialog.DialogCode.Accepted
        self._answered.set()

    def unlock(self):
        """Asks for the passphrase (or makes one). True when the chat is open."""
        if self.win.unlocked and self.win.unlocked[0].pid == self.pid:
            self.vault, data = self.win.unlocked
            self.win.unlocked = None
            self.load_private(data)
            return True
        if not secure.exists(self.pid):
            dlg = PassphraseDialog(self, new=True)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return False
            self.vault = secure.Vault.create(self.pid, dlg.passphrase())
            return True
        while True:
            dlg = PassphraseDialog(self, new=False)
            code = dlg.exec()
            if dlg.forgot:
                if QMessageBox.question(
                        self, "Local AI", "Without the passphrase nobody can read the old chat, "
                        "not even Local AI. Delete it and start a new private chat?") == \
                        QMessageBox.StandardButton.Yes:
                    secure.forget(self.pid)
                    return self.unlock()
                continue
            if code != QDialog.DialogCode.Accepted:
                return False
            try:
                self.vault, data = secure.Vault.open(self.pid, dlg.passphrase())
            except secure.WrongPassphrase:
                QMessageBox.warning(self, "Local AI", "That passphrase isn't right.")
                continue
            self.load_private(data)
            return True

    def load_private(self, data):
        msgs = data.get("messages") or []
        self.messages = [{"role": "system", "content": support.system_for(self.model)}] + \
            [m for m in msgs if m.get("role") != "system"]
        self.shown = [tuple(x) for x in data.get("shown") or []]
        self.render()

    def save_chat(self):
        if self.private:
            if self.vault and self.vault.key:
                self.vault.save({"messages": [m for m in self.messages if m["role"] != "system"],
                                 "shown": self.shown})
        elif not self.coding:
            config.save_chat(self.pid, self.messages, self.shown)

    def prepare(self):
        """Starts the runner (and the AI's computer for coding) in the background."""
        self.set_busy(True, "Starting the AI…")
        coding = self.vm_mode

        def work(w):
            specs = hardware.detect(paths.root())
            self.gpu = specs.gpu
            amd = bool(specs.gpu and specs.gpu.vendor == "amd")
            ollama.start(lambda s: w.progress.emit(s), amd=amd)
            for n in (self.model, self.cfg.get("helper_ollama_name")):
                if n and not ollama.has(n):
                    w.progress.emit("Downloading the model again…")
                    ollama.pull(n)
            if coding:
                if vm.missing_tools():
                    return "missing:" + ", ".join(vm.missing_tools())
                # what's left after the model, between 2 and 4 GB
                left = specs.ram_total - 4 * GB
                mem = int(max(2048, min(4096, left // (1024 * 1024) - 4096)))
                vm.start(memory_mb=mem, cpus=max(1, (os.cpu_count() or 2) // 2),
                         progress=lambda s: w.progress.emit(s))
            return "ok"

        def done(r):
            self.set_busy(False)
            if self.vm_mode:
                if r.startswith("missing:"):
                    self.vm_status.setText("The AI's computer needs these programs: " + r[8:])
                else:
                    net = ("can use the internet" if vm.network_mode() == "internet"
                           else "has no internet (install passt to give it internet)")
                    self.vm_status.setText(f"The AI's own computer is running and {net}. "
                                           "It can't touch your files.")
            self.status_line = ""
            self.render()

        def progress(s):
            self.status_line = s
            if self.vm_mode:
                self.vm_status.setText(s)
            self.render()

        background(work, done, self.failed, progress)

    status_line = ""
    gpu = None
    gpu_warned = False

    def check_gpu(self):
        """After an answer: warn once if the model ended up on the processor."""
        if self.gpu_warned or self.gpu is None:
            return
        share = ollama.gpu_share(self.model)
        if share is None or share >= 0.5:
            return
        self.gpu_warned = True
        hint = ""
        if self.gpu.vendor == "nvidia":
            hint = (" Check that the NVIDIA driver is installed and working (the "
                    "\"nvidia-smi\" command should show your card), then restart the computer.")
        self.shown.append(("error", f"The AI is running on the processor ({share:.0%} on "
                                    f"{self.gpu.name}), so it's slow." + hint +
                                    " Details: " + os.path.join(paths.root(), "ollama.log")))
        self.render()

    def failed(self, msg):
        self.set_busy(False)
        self.shown.append(("error", msg))
        self.render()

    def set_busy(self, busy, text=""):
        self.send_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy and self.worker is not None)
        self.status_line = text

    def render(self):
        md = []
        if not self.shown:
            md.append("*Say hi, ask a question or describe what you need.*")
        for who, text in self.shown:
            if who == "you":
                md.append(f"**You:**\n\n{text}")
            elif who == "ai":
                md.append(f"**AI:**\n\n{text}")
            elif who == "tool":
                md.append(f"`{text}`")
            elif who == "output":
                md.append("```\n" + text.strip()[-1500:] + "\n```")
            elif who == "error":
                md.append(f"**Problem:** {text}")
            elif who == "help":
                md.append(text)
        if self.status_line:
            md.append(f"*{self.status_line}*")
        self.view.setMarkdown("\n\n---\n\n".join(md) if md else "")
        sb = self.view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def new_chat(self):
        self.stop()
        self.messages, self.shown = [], []
        if self.coding:
            self.agent = self.make_agent()
        elif self.private:
            self.messages = [{"role": "system", "content": support.system_for(self.model)}]
        self.save_chat()
        self.render()

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or not self.send_btn.isEnabled():
            return
        self.input.clear()
        self.shown.append(("you", text))
        config.touch_model(self.model, self.cfg.get("helper_ollama_name"))
        if self.coding:
            return self.send_coding(text)
        self.messages.append({"role": "user", "content": text})
        self.shown.append(("ai", ""))
        model, msgs, ctx = self.model, list(self.messages), self.ctx

        def work(w):
            for kind, piece in ollama.chat_stream(model, msgs, ctx, cancelled=lambda: w.stop):
                w.progress.emit((kind, piece))
            return True

        def progress(p):
            kind, piece = p
            if kind == "thinking":
                self.status_line = "Thinking…"
            else:
                self.status_line = ""
                self.shown[-1] = ("ai", self.shown[-1][1] + piece)
            self.render()

        def done(_):
            self.messages.append({"role": "assistant", "content": self.shown[-1][1]})
            self.save_chat()
            self.worker = None
            self.set_busy(False)
            self.render()
            self.check_gpu()

        self.worker = background(work, done, self.failed, progress)
        self.set_busy(True, "Thinking…")
        self.render()

    def send_coding(self, text):
        ag = self.agent

        def work(w):
            ag.ask(text, lambda kind, data: w.progress.emit((kind, data)),
                   cancelled=lambda: w.stop)
            return True

        def progress(p):
            kind, data = p
            who = {"note": "ai", "text": "ai", "tool": "tool"}.get(kind, "output")
            self.shown.append((who, data))
            self.status_line = "Working…" if kind != "text" else ""
            self.render()

        def done(_):
            self.worker = None
            self.set_busy(False)
            self.render()

        self.worker = background(work, done, self.failed, progress)
        self.set_busy(True, "Working…")
        self.render()

    def stop(self):
        if self.worker is not None:
            self.worker.stop = True

    # coding computer buttons
    def copy_out(self):
        dest = os.path.join(paths.projects(), "work")
        try:
            vm.copy_out(dest)
        except (vm.VmError, OSError, subprocess.SubprocessError) as e:
            return QMessageBox.warning(self, "Local AI", str(e))
        subprocess.Popen(["xdg-open", dest], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def terminal(self):
        cmd = vm.terminal_command() if vm.running() else None
        if not cmd:
            return QMessageBox.information(self, "Local AI",
                                           "The AI's computer isn't running yet, or no "
                                           "terminal app was found.")
        subprocess.Popen(cmd, start_new_session=True)

    def reset_vm(self):
        if QMessageBox.question(self, "Local AI", "Throw away the AI's computer and everything "
                                "in it, and start with a fresh one?") != \
                QMessageBox.StandardButton.Yes:
            return
        vm.reset()
        self.prepare()

    def shutdown(self):
        self.stop()
        if self.vault:
            self.vault.lock()
        if self._answered is not None:
            self._answer = False
            self._answered.set()       # a helper waiting for an answer gets "no"
        if self.vm_mode:
            try:
                vm.stop()
            except Exception:  # noqa: BLE001
                pass


class PassphraseDialog(QDialog):
    def __init__(self, parent, new):
        super().__init__(parent)
        self.forgot = False
        self.setWindowTitle("Private chat")
        lay = QVBoxLayout(self)
        if new:
            lay.addWidget(label("Choose a passphrase for this private chat", title=True))
            lay.addWidget(label("Your chat is saved encrypted with it. Nobody can read it "
                                "without the passphrase, not even Local AI, so if you forget "
                                "it the chat can't be recovered."))
        else:
            lay.addWidget(label("Enter your passphrase", title=True))
        self.a = QLineEdit()
        self.a.setEchoMode(QLineEdit.EchoMode.Password)
        self.a.setPlaceholderText("Passphrase")
        lay.addWidget(self.a)
        self.b = None
        if new:
            self.b = QLineEdit()
            self.b.setEchoMode(QLineEdit.EchoMode.Password)
            self.b.setPlaceholderText("The same passphrase again")
            lay.addWidget(self.b)
        self.msg = label("", muted=True)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox()
        ok = bb.addButton("Create" if new else "Unlock", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setDefault(True)
        bb.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        if not new:
            f = bb.addButton("I forgot it", QDialogButtonBox.ButtonRole.ResetRole)
            f.clicked.connect(self._forgot)
        ok.clicked.connect(self._ok)
        lay.addWidget(bb)
        self.new = new

    def _forgot(self):
        self.forgot = True
        self.reject()

    def _ok(self):
        if len(self.a.text()) < 6:
            return self.msg.setText("Use at least 6 characters.")
        if self.new and self.a.text() != self.b.text():
            return self.msg.setText("The two passphrases aren't the same.")
        self.accept()

    def passphrase(self):
        return self.a.text()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Local AI")
    app.setDesktopFileName("mcos-local-ai")
    app.setStyleSheet(STYLE)
    w = Window()
    w.show()
    return app.exec()
