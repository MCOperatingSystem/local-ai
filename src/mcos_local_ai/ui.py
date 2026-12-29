# SPDX-License-Identifier: GPL-3.0-or-later
"""The MCOS AI window: chats on the left, the conversation in the middle, and what the
AI made on the right. Its browser is a window of its own (own_browser.py)."""

import base64
import getpass
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import (QBuffer, QEvent, QIODevice, QSize, Qt, QThread, QTimer, pyqtSignal)
from PyQt6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QImage, QKeySequence, QPalette,
                         QShortcut, QTextBlockFormat, QTextCursor, QTextDocument, QTextOption)
from PyQt6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                             QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy, QSplitter,
                             QStackedWidget, QTextBrowser, QToolButton, QVBoxLayout, QWidget)

from . import (artifact_panel, artifacts, assistant, block, catalog, chatgpt, chats, claude_link, coding, config, connections, crew, export,
               github_page, guard, hardware, home, localai, machines, mcbrowser, office, ollama, overseers, own_browser, pages, paths, picker,
               projects, providers, ratings, remote, schedule, secure, strengths, support, team, vm, voice, web)
from .cards import BrowsersCard, GitHubCard, HomeCard, HomePage, LocalCard, MinecraftCard, PrivatePage, SecurityCard, Setup, place
from . import dark_mode
from .connect import KeyForm, WelcomePage, load_models, sign_in
from .talk import Talking
from .widgets import (NAME, WIDTH, Page, background, box, btn, clear, lab, later, open_link, row,
                      tool)

MAX_IMAGE = 1568                  # pixels; bigger pictures are shrunk before sending

LIGHT = dict(bg="#f8faf5", side="#eef3ea", card="#ffffff", text="#1d2a21", soft="#5f6d62",
             line="#d7e0d3", hover="#e1eadc", bubble="#e3ecde", accent="#2d7a4b",
             accent2="#23633c", on="#ffffff", code="#eef3ea", bad="#a4342b", warn="#fdf6e3")
DARK = dict(bg="#1c221e", side="#151a17", card="#262d28", text="#e8eee8", soft="#9aa89d",
            line="#39433c", hover="#2c352f", bubble="#2d3831", accent="#4fb077",
            accent2="#66c28c", on="#0d1510", code="#151a17", bad="#f0958c", warn="#332f1f")

STYLE = """
QWidget#root, QWidget#page, QScrollArea, QStackedWidget {{ background: {bg}; }}
QWidget {{ color: {text}; font-size: 11pt; }}
QWidget#side, QWidget#browserbar {{ background: {side}; }}
QWidget#side {{ border-right: 1px solid {line}; }}
QLabel {{ background: transparent; }}
QLabel#brand {{ font-family: serif; font-size: 17pt; font-weight: 600; color: {accent}; }}
QLabel#hello {{ font-family: serif; font-size: 27pt; }}
QLabel#head {{ font-family: serif; font-size: 20pt; }}
QLabel#sub {{ font-size: 13pt; font-weight: 600; }}
QLabel#soft {{ color: {soft}; font-size: 10pt; }}
QLabel#bad {{ color: {bad}; }}
QPushButton, QToolButton {{ background: transparent; border: none; border-radius: 8px;
    padding: 7px 11px; }}
QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
QPushButton:focus, QToolButton:focus {{ outline: none; border: 1px solid {accent}; }}
QToolButton::menu-indicator {{ image: none; }}
QPushButton[look="nav"] {{ text-align: left; }}
QPushButton[look="nav"]:checked {{ background: {hover}; font-weight: 600; }}
QPushButton[look="main"] {{ background: {accent}; color: {on}; font-weight: 600; }}
QPushButton[look="main"]:hover {{ background: {accent2}; }}
QPushButton[look="line"] {{ border: 1px solid {line}; background: {card}; }}
QPushButton[look="line"]:hover {{ background: {hover}; }}
QPushButton[look="card"] {{ border: 1px solid {line}; background: {card}; text-align: left;
    padding: 14px 16px; border-radius: 12px; }}
QPushButton[look="card"]:hover {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {soft}; }}
QPushButton[look="main"]:disabled {{ background: {line}; color: {soft}; }}
QToolButton#send {{ background: {accent}; color: {on}; font-size: 14pt; font-weight: 700;
    border-radius: 10px; padding: 0; }}
QToolButton#send:hover {{ background: {accent2}; }}
QToolButton#send:disabled {{ background: {line}; color: {soft}; }}
QToolButton#small {{ color: {soft}; font-size: 10pt; padding: 4px 8px; }}
QFrame#composer {{ background: {card}; border: 1px solid {line}; border-radius: 18px; }}
QScrollArea#queue, QWidget#waiting {{ background: transparent; }}
QFrame#card, QFrame#ask {{ background: {card}; border: 1px solid {line}; border-radius: 12px; }}
QFrame#ask {{ border: 1px solid {accent}; }}
QFrame#problem {{ background: {warn}; border: 1px solid {line}; border-radius: 12px; }}
QFrame#bubble {{ background: {bubble}; border-radius: 16px; }}
QFrame#code {{ background: {code}; border: 1px solid {line}; border-radius: 10px; }}
QPlainTextEdit, QTextBrowser {{ background: transparent; border: none;
    selection-background-color: {accent}; selection-color: {on}; }}
QPlainTextEdit#detail {{ background: {code}; border-radius: 8px; padding: 6px;
    font-family: monospace; font-size: 10pt; }}
QLineEdit, QComboBox {{ background: {card}; border: 1px solid {line}; border-radius: 9px;
    padding: 7px 10px; selection-background-color: {accent}; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 7px 10px; border-radius: 8px; }}
QListWidget::item:hover {{ background: {hover}; }}
QListWidget::item:selected {{ background: {hover}; color: {text}; }}
QProgressBar {{ background: {line}; border: none; border-radius: 4px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 4px; }}
QFrame#switch {{ background: {hover}; border-radius: 9px; }}
QFrame#switch QPushButton {{ padding: 5px 8px; font-size: 10pt; color: {soft}; }}
QFrame#switch QPushButton:checked {{ background: {card}; color: {text}; font-weight: 600; }}
QWidget#private {{ background: {side}; border-bottom: 1px solid {line}; }}
QMenu {{ background: {card}; border: 1px solid {line}; padding: 6px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {hover}; }}
QMenu::item:disabled {{ color: {soft}; font-size: 10pt; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 5px 8px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {line}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent; border: none; height: 0; }}
QSplitter::handle {{ background: {line}; }}
QToolTip {{ background: {card}; color: {text}; border: 1px solid {line}; padding: 4px; }}
"""


def is_dark():
    # (older Qt keeps saying "light" on GNOME and others, also after dark_mode.py made the app dark)
    return (QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
            or bool(QApplication.instance().property("made_dark")))


def colours():
    return DARK if is_dark() else LIGHT


# --- showing answers ----------------------------------------------------------------------------

def split(text):
    """Markdown in pieces: [("text", "", markdown) | ("code", language, code)]."""
    out, cur, fence, lang = [], [], None, ""

    def flush(kind):
        body = "\n".join(cur) if kind == "code" else "\n".join(cur).strip("\n")
        if body.strip() or kind == "code":
            out.append((kind, lang if kind == "code" else "", body))
        cur.clear()

    for line in text.split("\n"):
        m = re.match(r"^\s{0,3}(`{3,}|~{3,})\s*([^`\s]*)[^`]*$", line)
        if fence is None and m:
            flush("text")
            fence, lang = m.group(1), m.group(2)
        elif fence and m and m.group(1).startswith(fence) and not m.group(2):
            flush("code")
            fence = None
        else:
            cur.append(line)
    flush("code" if fence else "text")
    return out


class Rich(QTextBrowser):
    """Formatted text as tall as it needs to be."""

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(lambda u: open_link(u.toString()))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        self.source = None

    def loadResource(self, kind, name):
        return None               # pictures in an answer are never fetched

    def show_text(self, md):
        if md == self.source:
            return
        self.source = md
        c = colours()
        self.document().setDefaultStyleSheet(f"a {{ color: {c['accent']}; }}")
        self.document().setMarkdown(md, QTextDocument.MarkdownFeature(
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub.value
            | QTextDocument.MarkdownFeature.MarkdownNoHTML.value))
        cur = QTextCursor(self.document())
        cur.select(QTextCursor.SelectionType.Document)
        f = QTextBlockFormat()
        f.setLineHeight(138, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cur.mergeBlockFormat(f)
        self.fit()

    def fit(self):
        self.document().setTextWidth(max(50, self.viewport().width()))
        self.setFixedHeight(int(self.document().size().height()) + 4)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.fit()

    def wheelEvent(self, e):
        e.ignore()                # the conversation scrolls, not this piece


class Code(QFrame):
    def __init__(self, lang):
        super().__init__()
        self.setObjectName("code")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 10)
        lay.setSpacing(2)
        self.copy = tool("Copy", self._copy)
        top = row(lab(lang or "text", "soft", False))
        top.addWidget(self.copy)
        lay.addLayout(top)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.text.setStyleSheet("font-family: monospace; font-size: 10pt;")
        self.text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text.wheelEvent = lambda e: e.ignore()
        lay.addWidget(self.text)

    def show_text(self, code):
        self.text.setPlainText(code)
        lines = code.count("\n") + 1
        self.text.setFixedHeight(self.text.fontMetrics().lineSpacing() * lines + 26)

    def _copy(self):
        QApplication.clipboard().setText(self.text.toPlainText())
        self.copy.setText("Copied")
        later(1500, self, lambda: self.copy.setText("Copy"))


class Answer(QWidget):
    """One piece of the AI's writing; grows while it's written."""

    def __init__(self, text=""):
        super().__init__()
        self.text, self.parts = "", []
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(10)
        if text:
            self.show_text(text)

    def show_text(self, text):
        self.text = text
        new = split(text)
        for i, (kind, lang, body) in enumerate(new):
            if i < len(self.parts) and self.parts[i][:2] != (kind, lang):
                for _, _, _, w in self.parts[i:]:
                    w.hide()
                    w.deleteLater()
                del self.parts[i:]
            if i == len(self.parts):
                w = Code(lang) if kind == "code" else Rich()
                self.lay.addWidget(w)
                self.parts.append((kind, lang, None, w))
            if self.parts[i][2] != body:
                self.parts[i][3].show_text(body)
                self.parts[i] = (kind, lang, body, self.parts[i][3])


STEPS = {"web_search": ("Search the web in the browser", "query"), "open_page": ("Read a web page in the browser", "url"),
         "wikipedia": ("Read offline Wikipedia", "query"),
         "country_facts": ("Look up countries", "countries"),
         "list_folder": ("Look in a folder", "path"),
         "find_files": ("Look for files", "name"), "read_file": ("Read a file", "path"),
         "write_file": ("Write a file", "path"), "edit_file": ("Change a file", "path"),
         "run_command": ("Run a command", "why"),
         "move_to_trash": ("Move to the trash", "path"),
         "mcos_store_apps": ("Look in the MCOS Store", ""),
         "mcos_store_install": ("Install from the MCOS Store", "app"),
         "update_computer": ("Update the computer", ""),
         "open_on_screen": ("Open on your screen", "what"),
         "browser_open": ("Open in the browser", "url"),
         "browser_read": ("Read the page in the browser", ""),
         "browser_click": ("Click in the browser", ""),
         "browser_type": ("Type in the browser", "text"),
         "safe_computer": ("Use its safe computer", "command"),
         "safe_read": ("Read a file in its safe computer", "path"),
         "safe_write": ("Write a file in its safe computer", "path"),
         "safe_edit": ("Change a file in its safe computer", "path"),
         "safe_computer_put": ("Copy into its safe computer", "path"),
         "safe_computer_copy": ("Copy its work to your files", "folder"),
         "build_project": ("Compile on the network's computers", "path"),
         "team_send": ("Write to its teammate", "to"),
         "team_wait": ("Wait for its teammates", ""),
         "agents_start": ("Start agents", "task"),
         "share_out": ("Share out the work", "shared"),
         "github_clone": ("Copy a project from GitHub", "repo"),
         "github_pull_request": ("Open a pull request on GitHub", "title"),
         "github_read": ("Read on GitHub", "what"),
         "github_search": ("Search GitHub", "query"),
         "github_act": ("Do on GitHub", "action"),
         "machine_new": ("Get a machine to work in", "name"),
         "machine_list": ("Look which machines there are", ""),
         "machine_command": ("Run in its machine", "command"),
         "machine_open": ("Open in its machine", "program"),
         "machine_look": ("Look at its machine's screen", ""),
         "machine_use": ("Use its machine", "action"),
         "machine_put": ("Copy into its machine", "path"),
         "machine_get": ("Copy out of its machine", "folder"),
         "machine_off": ("Switch its machine off", ""),
         "remember": ("Remember", "text"), "forget": ("Forget something", ""),
         "search_chats": ("Look in earlier chats", "query"),
         "project_files": ("Look in the project's files", "search"),
         "artifact": ("Make", "title"), "artifact_edit": ("Change", "title"),
         "artifact_read": ("Look at what it made", "title"),
         "make_document": ("Make a document", "path"), "deep_research": ("Research", "question"),
         "use_skill": ("Read a skill", "name"), "save_skill": ("Keep a skill", "name"),
         "schedule_task": ("Schedule a task", "name"), "scheduled_tasks": ("Look at the scheduled tasks", ""),
         "connector_tools": ("Look what a connector can do", "connector"),
         "connector_use": ("Use a connector", "connector")}


def clock(seconds):
    m = int(seconds) // 60
    return f"{int(seconds)} s" if m < 1 else f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def tidy(text, most=20_000):
    """The end of what a command printed, as a terminal would show it: progress bars write over
    themselves, and colour codes aren't text."""
    text = re.sub(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\))", "", text[-2 * most:])
    text = re.sub(r"[^\n]*\r(?=[^\r\n])", "", text.replace("\r\n", "\n"))
    return text[-most:]


class Step(QWidget):
    """One thing the AI did, in a line; click it for the details."""

    def __init__(self, title, about="", details=""):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.title, self.state = title + (f": {about}" if about else ""), "…"
        self.wait, self.printed = "", ""
        self.began = self.news = time.monotonic()
        self.head = tool("", self.flip)
        self.head.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.head)
        self.body = QPlainTextEdit()
        self.body.setObjectName("detail")
        self.body.setReadOnly(True)
        self.body.setFixedHeight(190)
        self.body.hide()
        self.details = details
        lay.addWidget(self.body)
        self._label()

    @classmethod
    def of_call(cls, call):
        title, arg = STEPS.get(call["name"], (call["name"], ""))
        about = re.sub(r"\s+", " ", str(call["args"].get(arg, ""))) if arg else ""
        rows = "\n".join(f"{k}: {v}" for k, v in call["args"].items())
        return cls(title, about[:70] + ("…" if len(about) > 70 else ""), rows)

    def _label(self):
        took = ""
        if self.state == "…":
            now = time.monotonic()
            if now - self.began >= 10:
                took = f" · {clock(now - self.began)}"
            if now - self.news >= 60:
                took += f" · nothing new for {clock(now - self.news)}"
        self.head.setText(f"{self.state}  {self.wait or self.title}{took}  "
                          f"{'▾' if not self.body.isHidden() else '▸'}")

    def output(self, text):
        """What a command prints while it runs. It opens by itself, unless they closed it."""
        self.news = time.monotonic()
        self.wait = ""
        if not self.printed and self.body.isHidden():
            self.flip()
        self.printed = tidy(self.printed + text)
        if not self.body.isHidden():
            bar = self.body.verticalScrollBar()
            end, at = bar.value() >= bar.maximum() - 2, bar.value()
            self.body.setPlainText(self.details + "\n\n" + self.printed)
            bar.setValue(bar.maximum() if end else at)
        self._label()

    def add(self, text):
        self.news = time.monotonic()
        self.details += text
        if not self.body.isHidden():
            self.body.setPlainText(self.details)

    def finish(self, ok=True, text=""):
        self.state, self.wait = "✓" if ok else "✕", ""
        if self.printed:                  # the result has it too
            if not text or text == "Stopped.":
                self.add("\n\n" + self.printed)
            self.printed = ""
            if ok and not self.body.isHidden():
                self.body.hide()
        self.add(("\n\n" if self.details and text else "") + text)
        self._label()

    def waiting(self, text):
        """What it waits for, like a download."""
        self.wait, self.news = text, time.monotonic()
        self._label()

    def heard(self):
        """Something happened that it waits for."""
        self.news = time.monotonic()

    def flip(self):
        self.body.setVisible(self.body.isHidden())
        if not self.body.isHidden():
            self.body.setPlainText(self.details + ("\n\n" + self.printed if self.printed else ""))
        self._label()


class AskCard(QFrame):
    """The AI needs a yes."""
    answered = pyqtSignal(object)

    def __init__(self, req):
        super().__init__()
        self.setObjectName("ask")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addWidget(lab(req.title, "sub"))
        if req.note:
            lay.addWidget(lab(req.note, "soft"))
        if req.detail:
            t = QPlainTextEdit(req.detail)
            t.setObjectName("detail")
            t.setReadOnly(True)
            t.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            t.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
            lines = sum(1 + len(x) // 85 for x in req.detail.split("\n"))
            t.setFixedHeight(min(260, 24 + 20 * lines))
            lay.addWidget(t)
        buttons = [btn("Allow", lambda: self.answer("once"), "main")]
        if req.remember:
            buttons.append(btn(req.remember, lambda: self.answer("always"), "line"))
        buttons.append(btn("Don't allow", lambda: self.answer(None), "line"))
        # long folder names: one under the other instead of off the side
        wide = sum(b.sizeHint().width() for b in buttons) > WIDTH - 60
        if wide:
            for b in buttons:
                b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                lay.addWidget(b)
        else:
            lay.addLayout(row(*buttons))

    def answer(self, what):
        self.setEnabled(False)
        self.answered.emit(what)


# --- writing a message -----------------------------------------------------------------------------

def attach_image(img, name):
    """A picture ready to send, or None. Shrunk, and without the camera's place and time."""
    if img.isNull():
        return None
    if max(img.width(), img.height()) > MAX_IMAGE:
        img = img.scaled(MAX_IMAGE, MAX_IMAGE, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    clean = img.hasAlphaChannel()
    for k in img.textKeys():
        img.setText(k, "")
    img.save(buf, "PNG" if clean else "JPEG", -1 if clean else 90)
    return {"name": name, "kind": "image", "mime": "image/png" if clean else "image/jpeg",
            "data": base64.b64encode(bytes(buf.data())).decode()}


def attach_file(path):
    """A file ready to send; ValueError with a plain reason when it can't be."""
    name = os.path.basename(path)
    if (mimetypes.guess_type(path)[0] or "").startswith("image/"):
        from PyQt6.QtGui import QImageReader
        r = QImageReader(path)
        r.setAutoTransform(True)
        got = attach_image(r.read(), name)
        if got is None:
            raise ValueError("this picture can't be opened")
        return got
    text = assistant.file_text(path)
    if len(text) > 400_000:
        raise ValueError("it's too long. Ask about it with its place on the computer instead, "
                         "and MCOS AI reads it in parts")
    return {"name": name, "kind": "text", "data": text}


class Box(QPlainTextEdit):
    """Where the person types. Grows with the text; takes pasted pictures and files."""
    sent = pyqtSignal()
    dropped = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setTabChangesFocus(True)
        self.textChanged.connect(self.fit)
        self.setPlaceholderText("How can I help you today?")
        self.fit()

    def fit(self):
        lines = 0
        b = self.document().firstBlock()
        while b.isValid():
            lines += max(1, b.layout().lineCount())
            b = b.next()
        self.setFixedHeight(min(240, max(2, lines) * self.fontMetrics().lineSpacing() + 14))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and \
                not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            return self.sent.emit()
        super().keyPressEvent(e)

    def canInsertFromMimeData(self, m):
        return m.hasImage() or m.hasUrls() or m.hasText()

    def insertFromMimeData(self, m):
        files = [u.toLocalFile() for u in m.urls() if u.isLocalFile()]
        if files:
            self.dropped.emit(files)
        elif m.hasImage():
            self.dropped.emit(QImage(m.imageData()))
        else:
            self.insertPlainText(m.text())


class Composer(QFrame):
    def __init__(self, win):
        super().__init__()
        self.setObjectName("composer")
        self.win, self.files = win, []
        self.research, self.editing = False, None     # for the next message; the one that's changed
        self.elsewhere = []               # other chats Claude gave something back for: [(title, id)]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 12, 10)
        self.queue = QScrollArea()        # what was sent while the AI was still busy
        self.queue.setObjectName("queue")
        self.queue.setWidgetResizable(True)
        self.queue.setFrameShape(QFrame.Shape.NoFrame)
        self.queue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue.hide()
        lay.addWidget(self.queue)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        lay.addLayout(self.chips)
        self.box = Box()
        self.box.sent.connect(self.send)
        self.box.dropped.connect(self.add)
        self.box.textChanged.connect(self.refresh)
        self.box.textChanged.connect(self.typing)
        lay.addWidget(self.box)
        line = QHBoxLayout()
        self.plus = tool("＋", None, "plus", "Files, research and more")
        self.plus.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more = QMenu(self.plus)
        self.more.setToolTipsVisible(True)
        self.more.aboutToShow.connect(self.fill_more)
        self.plus.setMenu(self.more)
        line.addWidget(self.plus)
        self.mode = tool("", None, "small", "What MCOS AI may do without asking")
        self.mode.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.mode)
        menu.setToolTipsVisible(True)
        menu.addAction("Works on its own", lambda: self.set_mode(True)).setToolTip(
            "Small AIs by other makers decide instead of you. You're still asked about "
            "administrator rights, buying, and typing your password into a website.")
        menu.addAction("Asks first", lambda: self.set_mode(False)).setToolTip(
            "It asks each time it wants to change, open or use something.")
        self.full = menu.addAction("Full autonomy", lambda: self.set_mode(True, True))
        self.full.setToolTip(
            "Only for an AI on this PC or your home server. It's never held up by a question, not even for "
            "administrator rights or buying. Small AIs by other makers still watch it and can stop it.")
        menu.aboutToShow.connect(lambda: self.full.setEnabled(self.win.own_ai()))
        self.mode.setMenu(menu)
        line.addWidget(self.mode)
        self.team = tool("", None, "small", "Other AIs that work on this chat too. They talk with each other "
                         "and work at the same time")
        self.team.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.mates = QMenu(self.team)
        self.mates.aboutToShow.connect(self.fill_team)
        self.team.setMenu(self.mates)
        line.addWidget(self.team)
        line.addStretch(1)
        self.model = tool("", None, "small", "Which AI answers")
        self.model.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.models = QMenu(self.model)
        self.models.setToolTipsVisible(True)
        self.models.aboutToShow.connect(self.fill)
        self.model.setMenu(self.models)
        line.addWidget(self.model)
        self.mic = tool("🎙", self.win.talking.dictate, "small", "Say it instead of typing it")
        line.addWidget(self.mic)
        self.halt = tool("■", self.win.stop, "send", "Stop")
        self.go = tool("↑", self.send, "send", "Send")
        for b in (self.halt, self.go):
            b.setFixedSize(36, 36)
            b.setAccessibleName(b.toolTip())
            line.addWidget(b)
        lay.addLayout(line)
        self.refresh()

    def typing(self):
        if self.box.toPlainText().strip():
            self.win.warm()

    def set_mode(self, auto, full=False):
        config.update(works_alone=auto, full_autonomy=full)
        self.win.auto = auto
        if self.win.worker:
            for brain in self.win.worker.brains():
                brain.auto, brain.full = auto, full
        self.refresh()

    def fill_team(self):
        self.mates.clear()
        self.mates.setToolTipsVisible(True)
        chat = self.win.chat
        a = self.mates.addAction("A manager that hands out the work", lambda: self.win.set_manager(not chat.get("manager")))
        a.setToolTip("One AI splits what you ask into tasks and starts as many agents as it takes, each with the AI that's "
                     "best at it. They work together on this PC and on every PC that shares its AI")
        a.setCheckable(True)
        a.setChecked(bool(chat.get("manager")))
        self.mates.addSeparator()
        if chat.get("manager"):
            online = connections.saved()
            if online:
                self.mates.addAction("It may also use").setEnabled(False)
            for c in online:
                a = self.mates.addAction(c.get("name") or "Online AI", lambda c=c["id"]: self.win.flip_online(c))
                a.setCheckable(True)
                a.setChecked(c["id"] not in (chat.get("without") or []))
            return
        self.mates.addAction("Work together on this chat").setEnabled(False)
        have, menus = chat.get("team") or [], {}
        for pick, group, name in team.options():
            if self.win.choice and pick[:2] == list(self.win.choice) and pick[2] in (
                    "", "here" if not remote.active() else None):
                continue                  # it's the one they talk with
            # (a company's list can be long)
            menu = self.mates if pick[2] else menus.get(group) or menus.setdefault(
                group, self.mates.addMenu(group))
            a = menu.addAction(name + (" (this PC)" if pick[2] == "here" else ""),
                               lambda p=pick: self.win.pick_mate(p))
            a.setCheckable(True)
            a.setChecked(pick in have)
        if have:
            self.mates.addSeparator()
            self.mates.addAction("Nobody, just one AI", lambda: self.win.pick_mate(None))

    def fill_more(self):
        m = self.more
        m.clear()
        m.addAction("Add files or pictures", self.pick)
        a = m.addAction("Research", lambda: self.set_research(not self.research))
        a.setToolTip("Reads many websites for your next question and writes a report with sources. Takes a few minutes")
        a.setCheckable(True)
        a.setChecked(self.research)
        m.addAction("Talk without typing", self.win.talking.hands_free).setToolTip(
            "You speak, it answers aloud, and listens again")
        m.addSeparator()
        now = providers.level()
        how = m.addMenu("Thinking")
        how.setToolTipsVisible(True)
        for key, name, tip in (("quick", "Quick", "Answers sooner"), ("normal", "Normal", "The AI decides"),
                               ("thorough", "Thorough", "Thinks longer about hard questions, if the AI can")):
            a = how.addAction(name, lambda key=key: config.update(thinking=key))
            a.setToolTip(tip)
            a.setCheckable(True)
            a.setChecked(key == now)
        self.win.claude_menu(m.addMenu("Continue in Claude"))
        self.win.project_menu(m.addMenu("Project"), self.win.chat)

    def set_research(self, on):
        self.research = on
        self.show_files()
        self.box.setFocus()

    def edit(self, m, text):
        """Puts an earlier message back into the box; sending it goes on from there."""
        self.editing, self.files = m, list(m.get("files") or [])
        self.show_files()
        self.begin(text)

    def forget_edit(self):
        self.editing, self.files = None, []
        self.box.clear()
        self.show_files()

    def dictated(self, text):
        old = self.box.toPlainText()
        self.begin(old + (" " if old and not old[-1].isspace() else "") + text)

    def begin(self, text):
        self.box.setPlainText(text)
        self.box.moveCursor(QTextCursor.MoveOperation.End)
        self.box.setFocus()

    def fill(self):
        self.models.clear()
        last = None
        every = connections.for_talking()
        own = {m: ratings.of(m) for c, m, _ in every if c["kind"] == "local"}
        best = ratings.best(own)
        for c, m, name in every:
            if c["id"] != last:
                if last is not None:
                    self.models.addSeparator()
                last = c["id"]
                where = f"On {place()} (private)" if c["kind"] == "local" else c.get("name")
                self.models.addAction(where).setEnabled(False)
            r = own[m] if c["kind"] == "local" else ratings.online(c["kind"], m)
            if c["kind"] == "local" and m in best:
                name += f"  ({best[m]})"
            # (what comes after a tab stands in its own column on the right)
            a = self.models.addAction(name + (f"\t{r.text}" if r.text else ""),
                                      lambda c=c["id"], m=m: self.win.pick_model(c, m))
            a.setToolTip(r.about or name)
            a.setCheckable(True)
            a.setChecked((c["id"], m) == self.win.choice)
        self.models.addSeparator()
        self.models.addAction("Add another AI…", self.win.open_settings)

    def refresh(self):
        busy = self.win.worker is not None
        some = bool(self.box.toPlainText().strip() or self.files)
        self.halt.setVisible(busy)
        self.go.setVisible(some or not busy)
        self.go.setEnabled(some)
        self.go.setToolTip("Send when it's done with this" if busy else "Send")
        self.mode.setText("Asks first ▾" if not self.win.auto else "Full autonomy ▾"
                          if team.full() and self.win.own_ai() else "On its own ▾" if self.width() < 520 else "Works on its own ▾")
        n = len((self.win.chat or {}).get("team") or [])
        self.team.setText("Manager ▾" if (self.win.chat or {}).get("manager") else f"Team of {n + 1} ▾" if n else "Team ▾")
        self.mic.setText("■ Done" if self.win.talking.state == "listening" and not self.win.talking.free else "🎙")
        for w in (self.plus, self.mode, self.team, self.model):
            w.setVisible(not self.win.private())      # a private chat only talks
        ch = self.win.choice
        self.model.setText((connections.label(*ch) if ch else "Pick an AI") + " ▾")

    def pick(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add files or pictures",
                                                os.path.expanduser("~"))
        if files:
            self.add(files)

    def add(self, what):
        if self.win.private():
            return
        if isinstance(what, QImage):
            f = attach_image(what, "Pasted picture")
            if f:
                self.files.append(f)
        else:
            for p in what:
                try:
                    self.files.append(attach_file(p))
                except (ValueError, OSError) as e:
                    why = getattr(e, "strerror", None) or str(e)
                    QMessageBox.information(self, NAME, f"Couldn't add "
                                            f"{os.path.basename(p)}: {why}.")
        self.show_files()

    def show_files(self):
        clear(self.chips)
        for f in self.files:
            self.chips.addWidget(btn(f"{f['name'][:28]}  ✕", lambda f=f: self.drop(f), "line",
                                     "Take it out"))
        if self.research:
            self.chips.addWidget(tool("Research  ✕", lambda: self.set_research(False), "small", "Don't research"))
        if self.editing:
            self.chips.addWidget(tool("Changing an earlier message  ✕", self.forget_edit, "small", "Leave it as it was"))
        for title, cid in self.elsewhere:
            self.chips.addWidget(btn(f"Claude is done with \"{title[:28]}\"".replace("&", "&&"),
                                     lambda c=cid: self.win.open_chat(c), "line", "Open that chat"))
        if self.files or self.research or self.editing or self.elsewhere:
            self.chips.addStretch(1)
        self.refresh()

    def drop(self, f):
        self.files = [x for x in self.files if x is not f]
        self.show_files()

    def show_queue(self):
        inside = QWidget()
        inside.setObjectName("waiting")
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(2)
        for m in self.win.waiting:
            text = " ".join(m["text"].split()) or ", ".join(f["name"] for f in m["files"])
            # (an "&" would underline the letter after it)
            words = tool(self.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, max(100, self.width() - 230)).replace("&", "&&"),
                lambda m=m: self.change(m), "small", "Waiting. Click to change it")
            if m["files"]:
                words.setText("📎 " + words.text())
            r = row(tool("Send now", lambda m=m: self.win.send_now(m), "small",
                         "Stops what it's doing and sends this one"),
                    tool("✕", lambda m=m: self.win.take_out(m), "small", "Don't send it"),
                    stretch=-1)
            r.insertStretch(0, 1)
            r.insertWidget(0, words)
            lay.addLayout(r)
        old = self.queue.takeWidget()     # (one of its buttons may be what was just clicked)
        if old is not None:
            old.hide()
            old.deleteLater()
        self.queue.setWidget(inside)
        self.queue.setFixedHeight(min(150, inside.sizeHint().height()))
        self.queue.setVisible(bool(self.win.waiting))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if (e.size().width() < 520) != (e.oldSize().width() < 520):
            self.refresh()
        if self.win.waiting and e.size().width() != e.oldSize().width():
            self.show_queue()

    def change(self, m):
        """A waiting message goes back into the box, before what's already there."""
        self.win.take_out(m)
        self.begin("\n".join(x for x in (m["text"], self.box.toPlainText()) if x))
        self.files = m["files"] + self.files
        self.show_files()

    def send(self):
        text = self.box.toPlainText().strip()
        if not (text or self.files):
            return
        if self.win.send(text, self.files, self.research, self.editing):
            self.box.clear()
            self.files, self.research, self.editing = [], False, None
            self.show_files()


# --- the AI at work, beside the window ------------------------------------------------------------

_ending = set()                       # stopped, but not finished yet

class Worker(QThread):
    event = pyqtSignal(str, object)
    asked = pyqtSignal(object)
    ended = pyqtSignal(object)            # None, or the exception

    def __init__(self, chat, choice, auto, allowed, browser, memory, faults=lambda aid: []):
        super().__init__()
        self.memory, self.team = memory, None     # what teammates remember; the team at work
        self.asking = threading.Lock()    # one question at a time
        self.chat, self.choice, self.stopped = chat, choice, False
        self.messages = chat["messages"]
        self._answer, self._ready = None, threading.Event()
        self.brain = assistant.Assistant(self.approve, browser, auto, lambda: self.stopped,
                                         team.full())
        self.brain.faults = faults
        if not chat.get("vault"):
            chat["system"] = assistant.renewed(chat["system"], own_browser.AVAILABLE)
        self.brain.allowed = allowed
        self.brain.guard = guard.Guard(chat)
        self.brain.private = bool(chat.get("vault"))
        self.slow = False

    def brains(self):
        return [m.brain for m in self.team.members] if self.team else [self.brain]

    def mate(self, name):
        """An assistant for a teammate. Its questions say who asks."""
        def approve(req):
            req.note = f"{name} asks this." + ("\n" + req.note if req.note else "")
            return self.approve(req)
        return assistant.Assistant(approve, None, self.brain.auto, full=self.brain.full)

    def approve(self, req):
        with self.asking:
            if self.stopped:
                raise providers.Cancelled()
            return self._approve(req)

    def _approve(self, req):
        self._ready.clear()
        self.asked.emit(req)
        while not self._ready.wait(0.2):
            if self.stopped:
                raise providers.Cancelled()
        if self.stopped:
            raise providers.Cancelled()
        return self._answer

    def answer(self, what):
        self._answer = what
        self._ready.set()

    def run(self):
        if self.chat.get("vault"):        # never anywhere but on this computer or the server they picked
            sid = self.chat.get("server")
            at = remote.server(sid) if sid else None
            if sid and not at:
                return self.ended.emit(providers.ProviderError(
                    f"The AI on {self.chat['place']} isn't on right now, so nothing was sent. Turn it on and try again."))
            with remote.at(at):
                return self.answer_chat("local", self.chat["model"])
        self.answer_chat(*self.choice)

    def answer_chat(self, cid, model):
        err = None
        try:
            conn = connections.get(cid)
            if conn is None:
                raise providers.ProviderError("That AI isn't connected any more. Pick another "
                                              "one below.", settings=True)
            try:
                self.ask(conn, model)
            except providers.ProviderError as e:
                if self.brain.private or not e.away or not self.offline(e):
                    raise
        except Exception as e:  # noqa: BLE001 — shown in the chat
            err = e
        self.ended.emit(err)

    def ask(self, conn, model):
        local = conn["kind"] == "local"
        picks = [] if self.brain.private else self.chat.get("team") or []
        self.team = self.brain.team = None
        system, stream = self.chat["system"], providers.stream
        if self.chat.get("manager") and not self.brain.private:
            t = crew.Crew(self.brain, conn, model, self.chat, self.mate, self.tell, lambda: self.stopped)
            self.team = t
            system, stream = system + t.about(t.lead), t.stream(t.lead)
        else:
            ollama.stop_crew()            # (its memory is needed again)
        if picks and not self.team:
            t = team.Team(self.brain, conn, model, picks, self.mate, self.tell, lambda: self.stopped, self.memory)
            self.team = self.brain.team = t if len(t.members) > 1 else None
            system += t.about(t.lead) if self.team else ""
        try:
            self.brain.ask(conn, model, system, self.messages, self.event.emit,
                           self.chat.get("ctx") or (
                               connections.model_context(model) if local else None), stream)
        finally:
            if self.team:
                self.team.close()
        if local:
            self.slow = on_processor(model)

    def tell(self, kind, data):
        """From a teammate's thread, which may outlive this one for a moment."""
        try:
            self.event.emit(kind, data)
        except RuntimeError:
            pass

    def offline(self, why):
        """The online AI can't answer: the own one does. False when there's none, or it can't
        either."""
        have = connections.local_models()
        if not have or self.stopped:
            return False
        model, name, _ = have[0]
        self.messages[:] = providers.repair(self.messages)
        self.event.emit("offline", (name.partition(": ")[2] or name, str(why)))
        try:
            self.ask(connections.LOCAL, model)
        except providers.ProviderError:
            return False                  # what was wrong first is what they can fix
        return True


# --- pages ------------------------------------------------------------------------------------------

def on_processor(model):
    """Whether the AI ended up on the processor although there's a graphics card for it."""
    if remote.active():
        return False
    share = ollama.gpu_share(model)
    return share is not None and share < 0.5 and \
        hardware.detect(paths.root(), local=True).gpu is not None


class Settings(Page):
    """The AIs MCOS AI can use."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.fill()

    def fill(self):
        clear(self.lay)
        self.lay.addWidget(lab("Your AIs", "head"))
        have = connections.saved()
        local = connections.local_models()
        if not have and not local:
            self.lay.addWidget(lab("Pick at least one. You can add more and switch between them "
                                   "in any chat."))
        self.lay.addWidget(LocalCard(self.win, self))
        plan = next((c for c in have if c["kind"] == "chatgpt"), None)
        f, lay = box()
        lay.addWidget(lab("Your ChatGPT plan", "sub"))
        if plan and not plan.get("signed_out"):
            lay.addWidget(lab(f"✓ Signed in{' as ' + plan['account'] if plan.get('account') else ''}"
                              ". What MCOS AI uses counts towards your ChatGPT plan or credits.",
                              "soft"))
            lay.addLayout(row(btn("Manage usage", lambda: open_link(chatgpt.USAGE_PAGE), "line"),
                              btn("Refresh models", lambda: self.refresh_models(plan), "line"),
                              btn("Sign out", lambda: self.sign_out(plan), "line")))
        else:
            lay.addWidget(lab("Sign in on OpenAI's page to use the plan you already have. "
                              "Eligible usage counts towards your plan or credits.", "soft"))
            self.sign = btn("Continue with ChatGPT", lambda: self.sign_in(plan), "main")
            lay.addLayout(row(self.sign))
        self.lay.addWidget(f)
        f, lay = box()
        lay.addWidget(lab("API keys", "sub"))
        lay.addWidget(lab("For Claude, OpenAI, Gemini and others. You pay the company for what "
                          "you use, separately from a monthly plan. A Claude plan can't be used "
                          "here: Anthropic doesn't allow it in other apps. But you can hand a chat to Claude "
                          "with ＋ → Continue in Claude, and it works on it there with your plan.", "soft"))
        for c in have:
            if c["kind"] != "chatgpt":
                lay.addLayout(row(lab("✓ " + c["name"], wrap=False),
                                  btn("Refresh models", lambda c=c: self.refresh_models(c),
                                      "line"),
                                  btn("Remove", lambda c=c: self.remove(c), "line"), stretch=0))
        self.form = KeyForm(self.win, self, self.say, self.connected)
        lay.addWidget(self.form)
        self.lay.addWidget(f)
        for card in (pages.MemoryCard(), pages.SkillsCard(), pages.ConnectorsCard(), pages.TasksCard(),
                     pages.VoiceCard(self.win)):
            self.lay.addWidget(card)
        self.lay.addWidget(HomeCard(self.win))
        self.lay.addWidget(SecurityCard(self.win))
        self.lay.addWidget(GitHubCard(self))
        self.lay.addWidget(BrowsersCard())
        self.lay.addWidget(MinecraftCard(self))
        self.note = lab("", "soft")
        self.lay.addWidget(self.note)
        self.lay.addStretch(1)

    def say(self, text, bad=False):
        self.note.setObjectName("bad" if bad else "soft")
        self.note.style().polish(self.note)
        self.note.setText(text)
        later(0, self, lambda: self.ensureWidgetVisible(self.note))

    def connected(self, saved):
        self.fill()
        self.say(f"{saved['name']} is connected. Pick it under the message box.")

    def refresh_models(self, conn):
        self.say("Loading the newest models…")

        def done(_):
            self.fill()
            self.say("The list of models is up to date.")
        load_models(self.win, self, conn, done, lambda why: self.say(why, True))

    def sign_in(self, old):
        self.sign.setEnabled(False)
        self.say("Finish signing in in your browser. This page notices by itself.")

        def done(_):
            self.fill()
            self.say("Signed in.")

        def failed(why):
            self.sign.setEnabled(True)
            self.say(why, True)
        sign_in(self.win, self, old, done, failed)

    def sign_out(self, conn):
        def done(ok):
            self.fill()
            self.win.connections_changed()
            self.say("Signed out." if ok else "Signed out here, but OpenAI couldn't be reached. "
                     "You can also disconnect MCOS AI in ChatGPT's settings.")
        background(lambda w: chatgpt.sign_out(conn["id"]), done, lambda e: self.say(e, True))

    def remove_local(self, model, name):
        if QMessageBox.question(self, NAME, f"Delete {name} from {place()}? Your chats "
                                "stay.") != QMessageBox.StandardButton.Yes:
            return
        self.say("Deleting…")

        def work(w):
            for p in config.visible():
                if p.get("ollama_name") == model:
                    config.delete_profile(p["id"])
            if not connections.local_models():
                config.update(offline_ai=False)      # or it would come right back
            if not any(model in (p.get("ollama_name"), p.get("helper_ollama_name"))
                       for p in config.profiles()):
                ollama.start()
                ollama.delete(model)

        def done(_):
            self.fill()
            self.win.connections_changed()
        background(work, done, lambda e: (done(None), self.say(e, True)))

    def remove(self, conn):
        if QMessageBox.question(self, NAME, f"Remove {conn['name']} and forget its key? Your "
                                "chats stay.") == QMessageBox.StandardButton.Yes:
            connections.remove(conn["id"])
            self.fill()
            self.win.connections_changed()


class Conversation(Page):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.lay.addStretch(1)
        self.follow, self.made, self.pulls = True, {}, {}
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda _, top: bar.setValue(top) if self.follow else None)
        bar.valueChanged.connect(self._moved)

    def _moved(self, v):
        self.follow = v >= self.verticalScrollBar().maximum() - 40

    def add(self, w):
        self.lay.insertWidget(self.lay.count() - 1, w)
        return w

    def show_chat(self, chat):
        clear(self.lay)
        self.lay.addStretch(1)
        self.follow, self.made, self.pulls = True, {}, {}
        steps = {}
        for m in chat["messages"]:
            if m["role"] == "user":
                self.add_user(m)
            elif m["role"] == "assistant":
                if m.get("text", "").strip():
                    self.add(Answer(guard.shown(chat, m["text"])))
                for c in m.get("calls") or []:
                    steps[c["id"]] = self.add(Step.of_call(c))
                    steps[c["id"]].finish(False)
            elif m["id"] in steps:
                steps[m["id"]].finish(not m.get("error"), m["text"])
            if m.get("artifact"):
                self.add_made(m["artifact"])
        for ref in (chat.get("pulls") or [])[-3:]:
            self.add_pull(ref)
        if chat["messages"] and chat["messages"][-1]["role"] == "assistant":
            self.add_actions(chat)

    def add_user(self, m):
        f, lay = box("bubble", 12, 4)
        for x in m.get("files") or []:
            lay.addWidget(lab("📎 " + x["name"], "soft"))
        if m["text"]:
            text = guard.shown(self.win.chat or {}, m["text"])
            t = lab(text)
            t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(t)
            # short messages get a small bubble, long ones wrap
            need = max(t.fontMetrics().horizontalAdvance(x) for x in text.split("\n")) + 8
            t.setMinimumWidth(min(need, 480))
        f.setMaximumWidth(580)
        w = QWidget()
        r = QHBoxLayout(w)
        r.setContentsMargins(60, 6, 0, 6)
        r.addStretch(1)
        change = tool("Edit", lambda: self.win.edit(m), "small", "Change this message and go on from here")
        change.setFixedWidth(change.sizeHint().width())
        r.addWidget(change, 0, Qt.AlignmentFlag.AlignBottom)
        r.addWidget(f)
        w.enterEvent = lambda e: change.setText("Edit")       # only there with the mouse on it
        w.leaveEvent = lambda e: change.setText("")
        change.setText("")
        self.add(w)

    def add_made(self, aid):
        """A button that opens what was made; only the newest one for the same thing stays."""
        a = artifacts.load(aid)
        if a is None:
            return
        old = self.made.pop(aid, None)
        if old is not None:
            try:
                old.hide()
                old.deleteLater()
            except RuntimeError:
                pass
        self.made[aid] = self.add(btn(f"{a['title'].replace('&', '&&')}\n{pages.KINDS.get(a['kind'], '')}, click to open",
                                      lambda: self.win.show_artifact(aid), "card"))

    def add_pull(self, ref):
        """How a pull request is doing; there's one card for each, where it was last worked on."""
        old = self.pulls.pop(ref, None)
        if old is not None:
            old.hide()
            old.deleteLater()
        self.pulls[ref] = self.add(github_page.PullCard(self.win, ref))

    def add_actions(self, chat):
        last = next((m["text"] for m in reversed(chat["messages"])
                     if m["role"] == "assistant" and m.get("text")), "")
        last = guard.shown(chat, last)
        w = QWidget()
        r = row()
        r.setContentsMargins(0, 0, 0, 10)
        copy = tool("Copy", None)
        copy.clicked.connect(lambda: (QApplication.clipboard().setText(last),
                                      copy.setText("Copied")))
        r.insertWidget(0, copy)
        r.insertWidget(1, tool("Try again", self.win.retry))
        if not chat.get("vault"):
            to = tool("Continue in Claude ▾", None, "small", "Work on this chat with your own Claude plan")
            to.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            to.setMenu(self.win.claude_menu(QMenu(to)))
            r.insertWidget(1, to)
        if last:
            r.insertWidget(1, tool("Read aloud", lambda: self.win.talking.read(last), "small", "Click again to stop"))
        r.insertWidget(r.count() - 1, tool("Export", lambda: self.win.export(chat["id"]), "small",
                                           "Save this chat as a file" if chat.get("vault") else
                                           "Save this chat with every step and every page the AI opened"))
        w.setLayout(r)
        self.under = self.add(w)

    def drop_actions(self):
        w = getattr(self, "under", None)
        self.under = None
        if w is not None:
            try:
                w.hide()
                w.deleteLater()
            except RuntimeError:
                pass                      # went with the chat it was in

    def add_problem(self, e):
        f, lay = box("problem")
        lay.addWidget(lab(str(e)))
        buttons = [btn("Try again", self.win.retry, "line")]
        if getattr(e, "link", None):
            buttons.append(btn(e.link_text, lambda: open_link(e.link), "line"))
        if getattr(e, "settings", False):
            buttons.append(btn("Open Settings", self.win.open_settings, "line"))
        buttons.append(btn("Export", lambda: self.win.export(self.win.chat["id"]), "line",
                           "Save this chat as a file" if self.win.private() else
                           "Save this chat with every step and every page the AI opened"))
        lay.addLayout(row(*buttons))
        if getattr(e, "detail", ""):
            f.setToolTip(e.detail)
        self.under = self.add(f)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(NAME)
        self.setWindowIcon(QIcon.fromTheme("mcos-local-ai", QIcon.fromTheme("applications-science")))
        self.resize(1180, 780)
        self.worker = self.chat = self.live = self.thinking = self.step = None
        self.auto, self.signing = config.load().get("works_alone") is not False, False
        self.talking = Talking(self)
        self.talking.changed.connect(self.show_talking)
        self.talking.heard_level.connect(self.show_level)
        self.setup = Setup(self)
        self.setup.ready.connect(self.model_ready)
        self.setup.changed.connect(self.show_download)
        self.setup.idle.connect(lambda: self.keep_ready(bool(self.setup.error)))
        self.offline_timer = QTimer(self)
        self.offline_timer.timeout.connect(lambda: self.keep_ready())
        self.offline_timer.start(15 * 60 * 1000)
        self.host = home.Host()
        self.host.keep()                  # shares this PC's AI at home, if that's switched on
        self.allowed, self.pending = set(), ""
        self.memory, self.mates = {}, {}  # what teammates remember, and their steps in the chat
        self.waiting = []                 # messages for this chat, sent while the AI was busy
        self.system = assistant.system_prompt(own_browser.AVAILABLE)
        self.browser = own_browser.Browser() if own_browser.AVAILABLE else None
        if self.browser and mcbrowser.screen():
            web.through = own_browser.fetch       # the person sees every page an AI reads
            background(lambda w: mcbrowser.get(fresh=True), failed=lambda e: None)   # so it's there in time
        chats.import_old(self.system)
        self.choice = connections.default_choice()

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.make_side())
        self.splitter = QSplitter()
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        lay.addWidget(self.splitter, 1)
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(420)
        self.splitter.addWidget(self.stack)
        self.shelf = None                 # what the AI made

        # the chat page: greeting or conversation, with the message box under it
        self.chat_page = QWidget()
        self.chat_page.setObjectName("page")
        cl = QVBoxLayout(self.chat_page)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.lockbar = self.make_lockbar()
        cl.addWidget(self.lockbar)
        self.top_space, self.low_space = QWidget(), QWidget()
        cl.addWidget(self.top_space, 3)
        self.hello = lab("", "hello")
        self.hello.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self.hello)
        self.talk = Conversation(self)
        cl.addWidget(self.talk, 10)
        self.talkbar = self.make_talkbar()
        cl.addWidget(self.talkbar)
        holder = QHBoxLayout()
        holder.setContentsMargins(24, 14, 24, 4)
        self.composer = Composer(self)
        self.composer.setMaximumWidth(WIDTH)
        holder.addStretch(1)
        holder.addWidget(self.composer, 100)
        holder.addStretch(1)
        cl.addLayout(holder)
        self.foot = lab("", "soft")
        self.foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.foot.setContentsMargins(24, 2, 24, 10)
        cl.addWidget(self.foot)
        self.ideas = self.make_ideas()
        self.ideas.setMaximumWidth(WIDTH)
        holder = QHBoxLayout()
        holder.setContentsMargins(24, 0, 24, 0)
        holder.addStretch(1)
        holder.addWidget(self.ideas, 100)
        holder.addStretch(1)
        cl.addLayout(holder)
        cl.addWidget(self.low_space, 4)
        self.stack.addWidget(self.chat_page)

        for keys, slot in (("Ctrl+N", self.new_chat), ("Ctrl+K", lambda: self.search.setFocus()),
                           ("Ctrl+,", self.open_settings), ("Esc", self.escape)):
            QShortcut(QKeySequence(keys), self, slot)
        self.painter = QTimer(self)
        self.painter.setInterval(60)
        self.painter.timeout.connect(self.paint_text)
        self.ticker = QTimer(self)        # how long the current step takes
        self.ticker.setInterval(1000)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start()
        if block.blocked():
            page = Page()
            page.lay.addWidget(lab("MCOS AI was removed from this computer", "head"))
            page.lay.addWidget(lab('It was asked to make "AI art", which it doesn\'t do.'))
            page.lay.addStretch(1)
            self.stack.addWidget(page)
            self.stack.setCurrentWidget(page)
            self.side.setEnabled(False)
            return
        self.new_chat()
        self.keep_ready()
        background(lambda w: localai.widen(), failed=lambda e: None)
        # (the background service does this too; after an update that one is still the old one)
        threading.Thread(target=schedule.watch, daemon=True).start()

    # --- the side -------------------------------------------------------------------------------

    def make_side(self):
        self.side = side = QWidget()
        side.setObjectName("side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(258)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(4)
        brand = lab(NAME, "brand")
        brand.setContentsMargins(10, 0, 0, 8)
        lay.addWidget(brand)
        switch = QFrame()
        switch.setObjectName("switch")
        sl = QHBoxLayout(switch)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(3)
        self.here_btn = btn("This PC", lambda: self.set_home(False), "",
                            "Your own AI runs on this PC")
        self.home_btn = btn("Home PC", lambda: self.set_home(True), "",
                            "Your own AI runs on your home PC")
        for b in (self.here_btn, self.home_btn):
            b.setCheckable(True)
            sl.addWidget(b, 1)
        lay.addWidget(switch)
        lay.addSpacing(6)
        lay.addWidget(btn("＋  New chat", self.new_chat, "nav", "Ctrl+N"))
        self.private_btn = btn("🔒  Private chat", self.open_private, "nav")
        self.private_btn.setCheckable(True)
        lay.addWidget(self.private_btn)
        self.projects_btn = btn("Projects", self.open_projects, "nav")
        self.made_btn = btn("Artifacts", lambda: self._page(pages.MadePage(self)), "nav",
                            "Apps, charts and documents the AI made for you")
        self.github_btn = btn("GitHub", self.open_github, "nav", "Your issues, pull requests and repositories")
        for b in (self.projects_btn, self.made_btn, self.github_btn):
            b.setCheckable(True)
            lay.addWidget(b)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search chats")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.fill_chats)
        lay.addSpacing(6)
        lay.addWidget(self.search)
        recents = lab("Recents", "soft")
        recents.setContentsMargins(10, 10, 0, 2)
        lay.addWidget(recents)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.itemActivated.connect(self._open_item)
        self.list.itemClicked.connect(self._open_item)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.chat_menu)
        lay.addWidget(self.list, 1)
        self.down_btn = btn("", self.open_settings, "nav", "An AI is downloading to "
                            "this PC. Click to see it or stop it.")
        self.down_btn.hide()
        lay.addWidget(self.down_btn)
        self.set_btn = btn("Settings", self.open_settings, "nav")
        self.set_btn.setCheckable(True)
        lay.addWidget(self.set_btn)
        return side

    def make_ideas(self):
        """A few ways to start, under an empty chat."""
        w = QWidget()
        lay = row()
        lay.setContentsMargins(0, 8, 0, 0)
        for i, (text, start) in enumerate((
                ("Write", "Help me write "), ("Learn", "Explain in simple words: "),
                ("Code", "Make a small program that "), ("Look up", "Search the web for "),
                ("My computer", "On my computer, "))):
            lay.insertWidget(i, btn(text, lambda start=start: self.composer.begin(start), "line"))
        lay.insertStretch(0, 1)
        w.setLayout(lay)
        return w

    def make_lockbar(self):
        w = QWidget()
        w.setObjectName("private")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.lock_text = lab("", "soft")
        self.delete_btn = btn("Delete", self.delete_private, "line")
        self.lock_btn = btn("", self.escape, "line")
        lay = row(self.lock_text,
                  btn(support.HELP_LINK, lambda: QMessageBox.information(
                      self, support.HELP_LINK, support.HELP_NUMBERS), "line"),
                  self.delete_btn, self.lock_btn, stretch=0)
        lay.setContentsMargins(24, 8, 24, 8)
        w.setLayout(lay)
        return w

    def fill_chats(self):
        self.list.clear()
        for c in chats.rows(self.search.text()):
            cid, title = c["id"], c["title"]
            it = QListWidgetItem(("📌 " if c["pinned"] else "● " if c["new"] else "") + title)
            it.setData(Qt.ItemDataRole.UserRole, cid)
            it.setToolTip(title)
            it.setSizeHint(QSize(0, 36))
            self.list.addItem(it)
            if self.chat and cid == self.chat["id"] and \
                    self.stack.currentWidget() is self.chat_page:
                self.list.setCurrentItem(it)

    def _open_item(self, it):
        self.open_chat(it.data(Qt.ItemDataRole.UserRole))

    def open_chat(self, cid):
        if self.chat and self.chat["id"] == cid:
            return self.show_page(self.chat_page)
        if not self.leave_chat():
            return
        try:
            chat = chats.load(cid)
        except (OSError, ValueError):
            QMessageBox.information(self, NAME, "This chat can't be opened any more.")
            return self.fill_chats()
        if chat.pop("new", None):         # they've seen this scheduled task's answer now
            chats.change(cid, new=False)
        self.start_chat(chat)

    def chat_menu(self, pos):
        it = self.list.itemAt(pos)
        if not it:
            return
        cid = it.data(Qt.ItemDataRole.UserRole)
        c = next((c for c in chats.rows() if c["id"] == cid), None)
        if c is None:
            return self.fill_chats()
        menu = QMenu(self)
        menu.addAction("Unpin" if c["pinned"] else "Pin", lambda: self.set_chat(cid, pinned=not c["pinned"]))
        menu.addAction("Rename", lambda: self.rename_chat(cid, c["title"]))
        self.project_menu(menu.addMenu("Project"), c)
        menu.addAction("Save as file", lambda: self.save_as(cid))
        menu.addAction("Export with everything it did", lambda: self.export(cid))
        menu.addAction("Delete", lambda: self.delete_chat(cid, c["title"]))
        menu.exec(self.list.mapToGlobal(pos))

    def set_chat(self, cid, **what):
        """Changes something about a chat, also when it's the open one or not saved yet."""
        if self.chat and self.chat["id"] == cid:
            self.chat.update(what)
        try:
            chats.change(cid, **what)
        except (OSError, ValueError):
            pass                          # (a new chat is saved with its first message)
        self.fill_chats()
        self.refresh()

    def project_menu(self, menu, chat):
        """Which project a chat belongs to."""
        for p in projects.every():
            a = menu.addAction(p["name"].replace("&", "&&"), lambda pid=p["id"]: self.set_chat(chat["id"], project=pid))
            a.setCheckable(True)
            a.setChecked(p["id"] == chat.get("project"))
        menu.addAction("None", lambda: self.set_chat(chat["id"], project=None))
        menu.addAction("New project…", lambda: self.new_project(chat["id"]))

    def new_project(self, cid):
        name, ok = QInputDialog.getText(self, "New project", "Name:")
        if ok and name.strip():
            self.set_chat(cid, project=projects.new(name)["id"])

    def save_as(self, cid):
        chat = self.chat if self.chat and self.chat["id"] == cid else chats.load(cid)
        name = re.sub(r"[/\\:*?\"<>|]+", " ", chat.get("title") or "Chat").strip()
        path, _ = QFileDialog.getSaveFileName(self, "Save this chat", os.path.join(os.path.expanduser("~"), name + ".md"),
                                              "Text (*.md);;Word (*.docx);;PDF (*.pdf)")
        if not path:
            return
        try:
            (office.make if path.endswith(office.KINDS) else assistant.save_text)(path, chats.as_text(chat))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, NAME, f"This couldn't be saved: {e}")

    def export(self, cid):
        """The chat with every step and page, for someone who should see what went wrong."""
        try:
            chat = self.chat if self.chat and self.chat["id"] == cid else chats.load(cid)
        except (OSError, ValueError):
            return self.fill_chats()
        self.note("Getting the export ready…")

        private = bool(chat.get("vault"))

        def ready(made):
            if private and self.chat is not chat:
                return                    # they closed it meanwhile
            self.note("")
            title, text, checked = made
            path, _ = QFileDialog.getSaveFileName(self, "Export this chat", os.path.join(
                os.path.expanduser("~"), export.file_name(title)), "Text (*.md)")
            if not path:
                return
            try:
                assistant.save_text(path, text)
            except OSError as e:
                return QMessageBox.warning(self, NAME, f"This couldn't be saved: {e.strerror or e}")
            self.note(f"Saved as {assistant.shown(path)}. " + (
                "It isn't encrypted: whoever has the file can read it." if private else
                "The files and pages the AI read are in it too.")
                      + ("" if checked else " The small AI that looks for passwords isn't ready, so check it for "
                         "passwords before you send it."))

        def failed(why):
            if private and self.chat is not chat:
                return
            self.note("")
            QMessageBox.warning(self, NAME, f"This couldn't be exported: {why}")
        background(lambda w: export.make(chat, w.progress.emit), ready, failed, self.note)

    # --- Claude (claude_link.py): the person sends it there, and sends here what comes back ---

    def claude_menu(self, menu):
        menu.setToolTipsVisible(True)
        menu.addAction("In the browser", lambda: self.to_claude(False)).setToolTip(
            "Opens Claude Code on claude.ai with this chat filled in. You press send there")
        menu.addAction("Claude Code on this PC", lambda: self.to_claude(True)).setToolTip(
            "Opens Anthropic's own program with this chat. It can work on your files, and gives the result back")
        return menu

    def to_claude(self, program):
        chat, extra = self.chat, self.composer.box.toPlainText().strip()
        if self.private() or not chat or self.worker:
            return self.note("Wait until the AI is done, or stop it first." if self.worker else "")
        if not chat["messages"] and not extra:
            return self.note("Write what Claude should do first.")
        if program and not claude_link.program():
            return self.claude_missing("Claude Code isn't on this computer yet. Anthropic's page says how to get it.",
                                       "Open the page", lambda: open_link(claude_link.DOCS))
        if program and not claude_link.opens_links():
            start = claude_link.start_command()
            return self.claude_missing("Claude Code has to be used once before it can open a chat: sign in and say "
                                       "hello, then try this again.", "Open Claude Code",
                                       (lambda: subprocess.Popen(start, start_new_session=True)) if start else None)
        self.note("Getting this chat ready for Claude…")

        def work(w):
            h = claude_link.hand_over(chat, extra, w.progress.emit)
            if program:
                claude_link.connect_program()
            return h

        def ready(h):
            if self.chat is not chat:
                return
            self.note("")
            if not h["checked"] and QMessageBox.question(
                    self, NAME, "This chat may be about a password or key, and the small AI that looks for them isn't "
                    "ready. Open it in Claude anyway?") != QMessageBox.StandardButton.Yes:
                return claude_link.forget(h["id"])
            if program:
                claude_link.open_program(claude_link.for_program(h))
                self.note("Claude Code opens with this chat. Press Enter there to start it.")
            else:
                open_link(claude_link.for_web(h))
                self.note("Claude opens in your browser with this chat filled in. Press send there to start it.")

        def failed(why):
            self.note("")
            QMessageBox.warning(self, NAME, f"This couldn't be handed to Claude: {why}")
        background(work, ready, failed, self.note)

    def claude_missing(self, text, name, do):
        q = QMessageBox(QMessageBox.Icon.Information, NAME, text, QMessageBox.StandardButton.Close, self)
        go = q.addButton(name, QMessageBox.ButtonRole.AcceptRole) if do else None
        q.exec()
        if go and q.clickedButton() is go:
            do()

    def from_claude(self):
        """What came back goes into the message box of the chat it belongs to. It's only sent when the
        person does that."""
        if not self.chat or self.private() or self.stack.currentWidget() is not self.chat_page:
            return
        known, elsewhere = None, []
        for path, d in claude_link.waiting():
            if d["chat"] and d["chat"] != self.chat["id"]:
                known = known or {c["id"]: c["title"] for c in chats.rows()}
                if d["chat"] in known:
                    if (known[d["chat"]], d["chat"]) not in elsewhere:
                        elsewhere.append((known[d["chat"]], d["chat"]))
                    continue              # (else its chat was deleted: then it goes in this one)
            try:
                os.remove(path)
            except OSError:
                continue
            name = "Result from Claude Code" if d["source"] == "Claude Code" else f"From {d['source']}"
            self.composer.files.append({"name": f"{name}.md", "kind": "text", "data": d["text"]})
            self.composer.show_files()
            self.note(f"{name} is in the message box. Write what MCOS AI should do with it, or just send it.")
        if elsewhere != self.composer.elsewhere:
            self.composer.elsewhere = elsewhere
            self.composer.show_files()

    def rename_chat(self, cid, old):
        title, ok = QInputDialog.getText(self, "Rename chat", "Name:", text=old)
        if ok and title.strip():
            if self.chat and self.chat["id"] == cid:
                self.chat["title"] = title.strip()
            chats.rename(cid, title.strip())
            self.fill_chats()

    def delete_chat(self, cid, title):
        if QMessageBox.question(self, NAME, f"Delete \"{title}\"? This can't be undone.") != \
                QMessageBox.StandardButton.Yes:
            return
        if self.chat and self.chat["id"] == cid:
            if self.worker:
                self.stop()
            self.chat = None
            chats.delete(cid)
            return self.new_chat()
        chats.delete(cid)
        self.fill_chats()

    # --- moving between pages -------------------------------------------------------------------

    def show_page(self, w):
        old = self.stack.currentWidget()
        if w is not self.chat_page and not self.unsaved():       # (that one waits: it would be lost)
            self.lock()
        self.stack.setCurrentWidget(w)
        if self.shelf:
            self.shelf.setVisible(self.showing and w is self.chat_page)
        self.projects_btn.setChecked(isinstance(w, (pages.ProjectsPage, pages.ProjectPage)))
        self.made_btn.setChecked(isinstance(w, pages.MadePage))
        self.github_btn.setChecked(isinstance(w, github_page.GitHubPage))
        if old not in (w, self.chat_page):
            self.stack.removeWidget(old)
            old.deleteLater()
        self.private_btn.setChecked(isinstance(w, PrivatePage) or self.private())
        self.set_btn.setChecked(isinstance(w, Settings))
        if not isinstance(w, (Settings, WelcomePage)):
            self.signing = False
        # nothing to go to yet on the very first screen
        self.side.setVisible(not isinstance(w, WelcomePage) or bool(remote.active())
                             or bool(chats.listing()))
        self.fill_chats()

    def _page(self, w):
        self.stack.addWidget(w)
        self.show_page(w)

    def open_projects(self):
        self._page(pages.ProjectsPage(self))

    def open_github(self):
        self._page(github_page.GitHubPage(self))

    def open_project(self, pid):
        if projects.load(pid):
            self._page(pages.ProjectPage(self, pid))
        else:
            self.open_projects()

    def open_made(self, a):
        """From the list of artifacts: in its chat, if that's still there."""
        if a.get("chat") and any(c["id"] == a["chat"] for c in chats.rows()):
            self.open_chat(a["chat"])
        else:
            self.back_to_chat()
        if self.stack.currentWidget() is self.chat_page:
            self.show_artifact(a["id"])

    def open_settings(self):
        self._page(Settings(self))

    def back_to_chat(self):
        if self.chat is None:
            return self.new_chat()
        self.show_chat()
        self.refresh()

    def show_chat(self):
        """The chat, or the choice of an AI while there's none to talk to."""
        if self.choice is None and not self.private() and not self.chat["messages"]:
            return self._page(WelcomePage(self))
        self.show_page(self.chat_page)

    # --- an AI for when the online one can't answer -----------------------------------------------

    def keep_ready(self, failed=False):
        """What downloads by itself, one after the other. failed: the last one did, so it waits
        for the timer."""
        if not failed:
            self.keep_offline()
            self.keep_talker()
        self.keep_overseers()

    def keep_offline(self):
        """Whoever uses an online AI also gets a quick one on this computer, by itself. Not when
        they stopped or removed it."""
        if self.choice is None or self.choice[0] == "local" or remote.active() or \
                self.setup.job or self.setup.hopeless or \
                config.load().get("offline_ai") is False:
            return
        have = connections.local_models()
        if have:
            config.touch_model(have[0][0])       # so it isn't cleaned up as unused
        else:
            self.setup.start(offline=True)

    def keep_talker(self):
        """The person talks to Gemma. Where only other AIs were set up, it comes along by itself, once."""
        cfg, have = config.load(), connections.local_models()
        if self.choice and self.choice[0] == "local" and have and not self.setup.job and not remote.active() and \
                not cfg.get("pick_models") and cfg.get("talker") is not False and \
                not any(connections.talks(m) for m, _, _ in have):
            self.setup.start(talker=True)

    def watched(self):
        """The makers of the AIs that may answer now: the picked one and the one that steps in."""
        out = []
        if self.choice and (conn := connections.get(self.choice[0])):
            out.append(overseers.makers(conn, self.choice[1]))
            if self.choice[0] != "local":
                out += [overseers.makers(connections.LOCAL, m)
                        for m, _, _ in connections.local_models()[:1]]
        chat = self.chat or {}
        out += team.watched(crew.pool(chat) if chat.get("manager") else chat.get("team") or [])
        return out

    def keep_overseers(self):
        """The small AIs that decide what the answering one may do come along by themselves."""
        if self.setup.job or self.setup.guards_off or not self.choice:
            return
        have = overseers.installed()
        todo = []
        for m in self.watched():
            todo += overseers.needed(m, have | {o.tag for o in todo})
        if todo:
            self.setup.fetch_overseers(todo)

    def show_download(self):
        s = self.setup
        self.down_btn.setVisible(s.job is not None)
        self.down_btn.setText(("⬇  Security AI" if s.guards else "⬇  AI for offline use"
                               if s.offline else "⬇  Downloading an AI")
                              + ("…" if s.part is None else f": {s.part:.0%}"))
        if self.chat:
            self.refresh()

    # --- where the own AI runs ------------------------------------------------------------------

    def open_home(self):
        self._page(HomePage(self))
        self.refresh()

    def set_home(self, on):
        if bool(remote.active()) == on:
            return self.refresh()             # (the buttons follow what is, not the click)
        if self.worker or self.setup.job:
            QMessageBox.information(self, NAME, "MCOS AI is still busy. Wait until it's done, or stop "
                                    "it first.")
            return self.refresh()
        if on and not remote.linked():
            return self.open_home()
        remote.switch(on)
        self.home_switched()

    def home_switched(self):
        """The own AI runs somewhere else now: this chat goes on with the one there."""
        have = connections.local_models()
        if have:
            self.pick_model("local", have[0][0])
        else:
            self.choice = None
        self.setup.forget_error()
        if isinstance(self.stack.currentWidget(), PrivatePage):
            return self.open_private()        # it names the place
        self.back_to_chat()

    def model_ready(self, profile):
        empty = not self.chat or not self.chat["messages"]
        if self.choice is None or (empty and self.choice[0] == "local" and (
                "local", profile["ollama_name"]) in [(c["id"], m) for c, m, _ in connections.for_talking()]):
            self.pick_model("local", profile["ollama_name"])
        if self.worker is None:
            self.connections_changed()        # (a chat with another AI goes on with Gemma)
        page = self.stack.currentWidget()
        if isinstance(page, WelcomePage):
            self.back_to_chat()
        elif isinstance(page, Settings):
            page.fill()
            page.say(f"{profile['model_label']} is ready.")

    # --- private chats ----------------------------------------------------------------------------

    def own_ai(self):
        """Whether an AI at home answers: only those can have full autonomy."""
        conn = connections.get(self.choice[0]) if self.choice else None
        return bool(conn) and not connections.company(conn, self.choice[1])

    def pick_mate(self, pick):
        """Takes an AI into this chat's team, or out of it. None: nobody."""
        have = self.chat.get("team") or []
        self.chat["team"] = [] if pick is None else [p for p in have if p != pick] if pick in have \
            else have + [pick]
        if self.chat["messages"] and not self.worker:
            self.save_chat()
        self.refresh()
        self.keep_ready()

    def set_manager(self, on):
        """Has an AI manage agents in this chat and in new ones. In general that's Gemma; they can pick
        another one below."""
        self.chat["manager"] = on
        config.update(manager=on)
        self.choose_manager()
        if self.chat["messages"] and not self.worker:
            self.save_chat()
        self.refresh()
        self.keep_ready()

    def choose_manager(self):
        """Gemma answers in a chat with a manager, and in the others who answered before."""
        if self.managed:
            self.choice, self.managed = self.managed, None
        gemma = crew.manager() if self.chat.get("manager") and self.choice else None
        if gemma and not (self.choice[0] == "local" and "Google" in overseers.makers(connections.LOCAL, self.choice[1])):
            self.managed, self.choice = self.choice, ("local", gemma)

    managed = None                        # which AI answered before there was a manager

    def flip_online(self, cid):
        """Whether the manager may use this company's AIs in this chat."""
        without = self.chat.get("without") or []
        self.chat["without"] = [c for c in without if c != cid] if cid in without else without + [cid]
        self.keep_ready()

    def private(self):
        return bool(self.chat and self.chat.get("vault"))

    def unsaved(self):
        """A private chat without a passphrase: closing it is the end of it."""
        return self.private() and isinstance(self.chat["vault"], secure.Unsaved)

    def open_private(self):
        if self.leave_chat():
            self._page(PrivatePage(self))
        else:
            self.private_btn.setChecked(self.private())

    def start_private(self, vault, data, profile):
        msgs = [{"role": m["role"], "text": m["content"],
                 **({"calls": []} if m["role"] == "assistant" else {})}
                for m in data.get("messages") or []
                if m.get("role") in ("user", "assistant") and m.get("content")]
        self.start_chat({"id": None, "title": "Private chat", "messages": msgs, "vault": vault,
                         "system": support.system_for(profile["ollama_name"]),
                         "server": profile.get("server"),
                         "place": (remote.server(profile.get("server")) or {}).get("name") or "this PC",
                         "model": profile["ollama_name"], "ctx": int(profile.get("ctx") or 8192)})

    def lock(self):
        """Closes a private chat: what's on the screen and the key are gone. One without a passphrase
        is gone altogether."""
        if not self.private():
            return
        if self.worker:
            self.stop()
        self.drop_waiting()
        self.save_chat()
        self.chat["vault"].lock()
        self.chat = None
        self.composer.box.clear()
        self.talk.show_chat({"messages": []})

    def delete_private(self):
        if QMessageBox.question(self, NAME, "Delete this private chat? This can't be undone.") != \
                QMessageBox.StandardButton.Yes:
            return
        if self.worker:
            self.stop()
        vault = self.chat["vault"]
        vault.lock()
        secure.forget(vault.pid)
        config.delete_profile(vault.pid)
        self.new_chat()

    def escape(self):
        """At once, without asking: someone may be walking in."""
        if self.private() and self.stack.currentWidget() is self.chat_page:
            self.lock()
            self.new_chat()

    def save_chat(self):
        vault = self.chat.get("vault")
        if vault is None:
            return chats.save(self.chat)
        if vault.key:
            msgs = [m for m in self.chat["messages"] if m["role"] != "tool"]
            vault.save({"messages": [{"role": m["role"], "content": m["text"]} for m in msgs],
                        "shown": [["you" if m["role"] == "user" else "ai", m["text"]]
                                  for m in msgs]})

    showing = False

    def show_artifact(self, aid):
        """Opens what the AI made beside the chat."""
        if self.shelf is None:
            self.shelf = artifact_panel.Panel(self.close_shelf)
            self.shelf.hide()
            self.splitter.addWidget(self.shelf)
        if not self.shelf.show_one(aid):
            return
        self.showing = True
        if self.shelf.isHidden() and self.stack.currentWidget() is self.chat_page:
            self.shelf.show()
            w = self.splitter.width()
            self.splitter.setSizes([w // 2, w // 2])

    def close_shelf(self):
        self.showing = False
        if self.shelf:
            self.shelf.hide()

    def faults(self, aid):
        """The errors of an app the AI just made. From the AI's thread."""
        for _ in range(20):               # (the window opens it a moment later)
            if self.shelf and self.shelf.a and self.shelf.a["id"] == aid:
                time.sleep(0.2)
                return self.shelf.faults(aid) if self.showing else []
            time.sleep(0.05)
        return []

    # --- talking ----------------------------------------------------------------------------------

    def make_talkbar(self):
        w = QWidget()
        self.talk_text, self.level = lab("", "soft", False), QProgressBar()
        self.level.setTextVisible(False)
        self.level.setFixedSize(120, 6)
        self.level.setRange(0, 100)
        lay = row(self.talk_text, self.level, btn("Stop", self.talking.end, "line"))
        lay.insertStretch(0, 1)
        lay.setContentsMargins(24, 6, 24, 0)
        w.setLayout(lay)
        w.hide()
        return w

    def show_talking(self):
        t = self.talking
        self.talkbar.setVisible(bool(t.state) and (t.free or t.state != "thinking"))
        self.level.setVisible(t.state == "listening")
        self.talk_text.setText({"listening": "Listening. Just talk" if t.free else "Listening. Click ■ Done when you're finished",
                                "writing": "Writing it down…", "thinking": "Thinking…", "speaking": "Reading aloud"}.get(
                                    t.state, ""))
        self.composer.refresh()

    def show_level(self, x):
        self.level.setValue(int(x * 100))

    def note(self, text):
        """A line under the message box, until something else is there."""
        self.said = text
        self.refresh()
    said = ""

    # --- the chat ---------------------------------------------------------------------------------

    def connections_changed(self):
        if self.choice and self.choice not in [(c["id"], m) for c, m, _ in connections.for_talking()]:
            self.choice = connections.default_choice()
        self.refresh()
        self.keep_offline()

    def pick_model(self, cid, model):
        self.choice = (cid, model)
        connections.remember_choice(cid, model)
        self.refresh()
        self.keep_ready()

    def refresh(self):
        self.composer.refresh()
        empty = not self.chat or not self.chat["messages"]
        for w in (self.hello, self.top_space, self.low_space):
            w.setVisible(empty)
        self.talk.setVisible(not empty)
        private = self.private()
        self.lockbar.setVisible(private)
        unsaved = self.unsaved()
        self.lock_text.setText("🔒 Private chat. It isn't saved: when you close it, it's gone" if unsaved else
                               "🔒 Private chat, encrypted with your passphrase")
        self.lock_btn.setText("Close (Esc)" if unsaved else "Lock (Esc)")
        self.delete_btn.setVisible(not unsaved)
        self.ideas.setVisible(empty and not private)
        away = bool(remote.active())
        self.home_btn.setChecked(away or isinstance(self.stack.currentWidget(), HomePage))
        self.here_btn.setChecked(not self.home_btn.isChecked())
        self.home_btn.setToolTip(f"Your own AI runs on {remote.name()}" if remote.linked() else
                                 "Use the AI on your home PC")
        conn = connections.LOCAL if private else \
            connections.get(self.choice[0]) if self.choice else None
        who = connections.company(conn, "" if private else self.choice[1]) if conn else ""
        self.foot.setText(
            self.said or "" if not conn or self.said else "This AI runs on your own server. AI can make mistakes."
            if conn.get("own") else f"What you write and what it looks at is sent to {who}. AI can make mistakes."
            if who else f"This AI runs on {self.chat['place'] if private else place()}. AI can make mistakes."
            + (" It's slow because it runs on the processor: check the graphics card's driver."
               if self.slow else ""))

    slow = False
    warmed = None, 0                      # what the own AI got ready for, and when

    def leave_chat(self):
        """False when the AI is still working, or messages still wait, and the person wants to
        stay. A private chat is locked at once, without asking, unless it would be lost."""
        if self.unsaved() and self.chat["messages"] and QMessageBox.question(
                self, NAME, "This private chat isn't saved. Close it for good?") != QMessageBox.StandardButton.Yes:
            return False
        self.lock()
        if self.worker is None and not self.waiting:
            return True
        ask = "MCOS AI is still working in this chat. Stop it?" if self.worker else \
            "Leave this chat?"
        if self.waiting:
            ask += " Your waiting messages won't be sent."
        if QMessageBox.question(self, NAME, ask) != QMessageBox.StandardButton.Yes:
            return False
        self.stop()
        self.drop_waiting()
        return True

    def new_chat(self, project=None):
        if not self.leave_chat():
            return False
        self.start_chat(chats.new(assistant.system_prompt(own_browser.AVAILABLE), project))

    def start_chat(self, chat):
        self.chat, self.allowed, self.memory = chat, set(), {}
        if "manager" not in chat and not chat["messages"] and not chat.get("vault"):
            chat["manager"] = config.load().get("manager") is True
        self.choose_manager()
        self.drop_waiting()
        self.talking.end()
        self.said = ""
        if self.composer.editing:
            self.composer.forget_edit()
        self.close_shelf()
        hour = time.localtime().tm_hour
        part = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"
        p = projects.load(chat["project"]) if chat.get("project") else None
        self.hello.setText("What's on your mind?" if chat.get("vault") else p["name"] if p else
                           f"Good {part}, {person()}")
        self.talk.show_chat(chat)
        self.show_chat()
        self.refresh()
        self.composer.box.setFocus()

        def recalled(new):
            if new and self.chat is chat and self.worker is None:
                guard.restore(chat)
                self.talk.show_chat(chat)
        if chat.get("secrets"):
            background(lambda w: guard.recall(chat), recalled)

    def edit(self, m):
        if not self.worker and any(x is m for x in self.chat["messages"]):
            self.composer.edit(m, guard.shown(self.chat, m["text"]))

    def send(self, text, files, research=False, instead=None):
        """Sends it, or lets it wait its turn while the AI is busy. instead: the earlier message it
        replaces; what came after that one goes."""
        if self.worker:
            self.waiting.append({"text": text, "files": list(files), "research": research})
            self.composer.show_queue()
            return True
        if self.choice is None and not self.private():
            self._page(WelcomePage(self))
            return False
        at = next((i for i, x in enumerate(self.chat["messages"]) if x is instead), None)
        if at is not None:
            del self.chat["messages"][at:]
            export.forget_after(self.chat, at)
            self.memory = {}
            self.talk.show_chat(self.chat)
        m = {"role": "user", "text": text, "files": list(files), **({"research": True} if research and text else {})}
        if not self.chat["title"]:
            self.chat["title"] = chats.title_from(text, files)
        self.chat["messages"].append(m)
        self.talk.drop_actions()
        self.talk.follow = True
        self.talk.add_user(m)
        self.work()
        return True

    def send_now(self, m):
        self.stop()
        if self.send(m["text"], m["files"], m.get("research", False)):
            self.take_out(m)

    def send_next(self):
        if self.waiting:
            self.send_now(self.waiting[0])

    def take_out(self, m):
        self.waiting = [x for x in self.waiting if x is not m]
        self.composer.show_queue()

    def drop_waiting(self):
        self.waiting = []
        self.composer.show_queue()

    def warm(self):
        """They started typing: the own AI gets ready for the question."""
        if self.worker or not self.chat or self.private() or not self.choice or \
                self.choice[0] != "local":
            return
        chat, model = self.chat, self.choice[1]
        what = (chat["id"], model, ollama.api())
        if what == self.warmed[0] and time.monotonic() - self.warmed[1] < 300:
            return
        self.warmed = what, time.monotonic()
        brain = assistant.Assistant(lambda req: None, self.browser)
        brain.guard = guard.Guard(chat)       # (its project and tools are read along)
        args = (model, assistant.renewed(chat["system"], own_browser.AVAILABLE),
                list(chat["messages"]), chat.get("ctx") or connections.model_context(model))
        background(lambda w: brain.warm(*args), failed=lambda e: None)

    def retry(self):
        """Answers the last question again (or carries on after a problem)."""
        msgs = self.chat["messages"] if self.chat else []
        if self.worker or not msgs:
            return
        if self.choice is None and not self.private():
            return self._page(WelcomePage(self))
        if msgs[-1]["role"] == "assistant":
            while msgs and msgs[-1]["role"] != "user":
                msgs.pop()
        if not msgs:
            return
        self.talk.show_chat(self.chat)
        self.work()

    def work(self):
        new = [] if self.private() or self.choice[0] == "local" else \
            [m for m in self.chat["messages"] if m["role"] == "user" and not m.get("checked")]
        for m in new:
            for v, kind in guard.by_rules(m["text"]):
                guard.add(self.chat, v, kind)
        if not new:
            self.save_chat()              # (else once it's been looked at for passwords)
        choice = ("local", self.chat["model"]) if self.private() else self.choice
        self.worker = Worker(self.chat, choice, self.auto, self.allowed, self.browser,
                             self.memory, self.faults)
        self.worker.event.connect(self.on_event)
        self.worker.asked.connect(self.on_ask)
        self.worker.ended.connect(self.on_end)
        self.live = self.step = None
        self.shown_machines, self.mates = set(), {}
        self.pending = ""
        self.start_thinking()
        self.worker.start()
        self.refresh()
        self.fill_chats()
        if self.chat.get("manager"):
            self.gemma_tip()
        self.coder_tip()

    def gemma_tip(self):
        """There's a manager but no Gemma: one that runs well can be downloaded for it."""
        chat = self.chat
        if self.setup.job or crew.manager() or self.offered is chat or config.load().get("no_gemma"):
            return
        self.offered = chat

        def find(w):
            specs = hardware.detect(paths.root())
            models = [m for m in catalog.load() if m.get("maker") == "Google"]
            return specs, picker.recommend(models, specs, "chat", "smart", localai.CTX, want=1)[0]

        def show(found):
            if found[1] and self.chat is chat:
                c = found[1][0]
                self.offer(f"Gemma is the best manager for this. One that runs well on {place()} is there to download.",
                           f"Download it ({c.size / hardware.GB:.0f} GB)", lambda: self.setup.start(c, then=lambda p: (
                               self.model_ready(p), self.pick_model("local", p["ollama_name"]))),
                           lambda: config.update(no_gemma=True))
        background(find, show, failed=lambda e: None)

    offered = None

    def offer(self, text, yes, do, no):
        """A card in the chat with one suggestion."""
        f, lay = box("card")
        lay.addWidget(lab(text))

        def close(then):
            f.hide()
            f.deleteLater()
            then()
        lay.addLayout(row(btn(yes, lambda: close(do), "main"), btn("No thanks", lambda: close(no), "line")))
        self.talk.add(f)

    def coder_tip(self):
        """In a chat about code: one line when an own AI that's clearly better at it would run well. The chat
        stays with the AI they talk to, which has the other one write the code."""
        chat = self.chat
        if self.private() or self.choice[0] != "local" or self.setup.job or self.tipped is chat or \
                not coding.about(chat["messages"]):
            return
        self.tipped, model, boss = chat, self.choice[1], bool(chat.get("manager"))
        if boss:                          # (it isn't the manager who writes the code)
            model = max((n for n, _, _ in connections.local_models()), key=lambda n: strengths.own(n, "code"), default=model)

        def show(found):
            if not found or self.chat is not chat or not boss and self.choice != ("local", model) or \
                    found[1].model["id"] in (config.load().get("no_coder") or []):
                return
            specs, c = found
            name = c.model.get("ollama") or c.resolved.ollama_name
            here = any(n == name for n, _, _ in connections.local_models())

            def get():
                def ready(p=None):
                    if p:
                        self.model_ready(p)
                    if self.chat is chat and not chat.get("manager"):
                        self.set_manager(True)
                if here:
                    return ready()
                self.setup.start(c, then=ready)
            self.offer(f"{'You have' if here else 'There is'} an AI that's better at code and runs well on {place()}. "
                       "The one you talk to can have it write the code.", "Do that" if here else f"Download it ({c.size / hardware.GB:.0f} GB)", get, lambda: config.update(
                           no_coder=[*(config.load().get("no_coder") or []), c.model["id"]]))
        background(lambda w: coding.better(model), show, failed=lambda e: None)

    tipped = None

    def start_thinking(self):
        self.thinking = self.talk.add(Step("Thinking"))

    def end_thinking(self):
        if self.thinking is None:
            return
        if self.thinking.details.strip():
            self.thinking.finish()
        else:
            self.thinking.hide()
            self.thinking.deleteLater()
        self.thinking = None

    def paint_text(self):
        if self.live is not None:
            self.live.show_text(guard.shown(self.chat, self.pending))

    def tick(self):
        try:
            claude_link.window_is_open()
        except OSError:
            pass                          # (a full disk)
        self.from_claude()
        if self.worker is not None and self.ask_card is None:
            for step in (self.step, self.thinking, *self.mates.values()):
                if step is not None:
                    step._label()

    def on_event(self, kind, data):
        if self.sender() is not self.worker:
            return                        # it was stopped
        if kind == "thinking":
            if self.thinking is None:
                self.start_thinking()
            self.thinking.add(data)
        elif kind == "status":
            step = self.step or self.thinking
            if step:
                step.waiting(data)
        elif kind == "text":
            self.pending += data
            if self.live is None and self.pending.strip():
                self.end_thinking()
                self.live = self.talk.add(Answer())
                self.painter.start()
        elif kind == "checked":           # passwords in it are known now, so it can be saved
            self.chat["title"] = guard.shown(self.chat, guard.mask(
                self.chat, self.chat["title"], False))
            self.save_chat()
            self.fill_chats()
            hidden, company = data
            if hidden:
                self.talk.lay.insertWidget(self.talk.lay.indexOf(self.thinking) if self.thinking
                                           else self.talk.lay.count() - 1, lab(
                    f"🔒 {company} doesn't get {' or '.join(hidden)}, only a random stand-in.",
                    "soft"))
        elif kind == "output":
            if self.step:
                self.step.output(guard.shown(self.chat, data))
        elif kind == "stuck":
            self.talk.add(lab(f"⏱ {data}", "soft"))
            if not self.isActiveWindow():
                QApplication.alert(self)
        elif kind == "machine":           # once for each: a button to see it live
            if data not in self.shown_machines:
                self.shown_machines.add(data)
                self.talk.add(btn(f"🖥  Watch \"{data[2]}\" live", lambda: machines.open_window(data), "line",
                                  "Click or type in it to take over"))
        elif kind == "team":
            self.on_team(*data)
        elif kind == "crew":
            self.on_crew(*data)
        elif kind == "artifact":
            self.show_artifact(data)
            self.talk.add_made(data)
        elif kind == "pull":
            self.talk.add_pull(data)
        elif kind == "declined":
            who, why = data
            self.talk.add(lab(f"✋ {who} said no: {why}", "soft"))
        elif kind == "offline":           # the own AI takes over: what came so far is dropped
            self.painter.stop()
            if self.live is not None:
                self.live.hide()
                self.live.deleteLater()
            if self.step:
                self.step.finish(False, "Stopped.")
            self.live, self.step, self.pending = None, None, ""
            self.end_thinking()
            name, why = data
            export.log(self.chat, len(self.chat["messages"]), what="problem", text=f"The own AI took over: {why}")
            why = why.partition(". ")[0].rstrip(".") + "."
            self.talk.add(lab(f"{why} {name} on {place()} answers this one instead.", "soft"))
            self.start_thinking()
        elif kind == "message":
            self.end_thinking()
            if self.live is None and data["text"].strip():
                self.live = self.talk.add(Answer())
            if self.live is not None:
                self.live.show_text(guard.shown(self.chat, data["text"]))
            self.painter.stop()
            self.live, self.pending = None, ""
            self.save_chat()
        elif kind == "call":
            self.end_thinking()
            self.step = self.talk.add(Step.of_call(data))
        elif kind == "result":
            if self.step:
                self.step.finish(not data["error"], data["text"])
            self.step = None
            self.save_chat()
            self.start_thinking()

    def on_team(self, name, what, data):
        """What a teammate does: one line for each piece of work, with the details inside."""
        step = self.mates.get(name)
        if self.step:
            self.step.heard()
        if what == "working":
            if step:
                step.finish()
            self.mates[name] = self.talk.add(Step(name, " ".join(data.partition("\n")[2].split())[:70], data))
        elif what == "message":
            to, text = data
            text = guard.shown(self.chat, " ".join(text.split()))
            self.talk.add(lab(f"💬 {name} → {to}: {text[:300]}{'…' if len(text) > 300 else ''}", "soft"))
        elif step is None:
            return
        elif what == "status":
            step.waiting(f"{name}: {data}")
        elif what == "call":
            title, arg = STEPS.get(data["name"], (data["name"], ""))
            about = " ".join(str(data["args"].get(arg, "")).split())[:100] if arg else ""
            step.wait = ""
            step.add(guard.shown(self.chat, f"\n\n• {title}{': ' + about if about else ''}"))
            step._label()
        elif what == "result" and data["error"]:
            step.add("\n   " + guard.shown(self.chat, data["text"][:300]))
        elif what == "done":
            ok, text = data
            step.finish(ok, guard.shown(self.chat, text))
            del self.mates[name]

    def on_crew(self, group, what, data):
        """What a manager's agents do: one line for each group, with everything inside."""
        key = ("crew", group)
        step = self.mates.get(key)
        if self.step:
            self.step.heard()
        if what == "start":
            name, ai, task = data
            step = self.mates[key] = self.talk.add(Step(name, " ".join(task.split())[:70], f"{ai}\n\n{task}\n"))
            step.plain, step.parts, step.ready, step.now = step.title, 0, 0, ""
            return
        if step is None:
            return
        hide = lambda t: guard.shown(self.chat, t)  # noqa: E731
        step.heard()
        if what == "now":                 # (not kept, there's too much of it)
            step.now = f" · {data[0]}: {hide(data[1])}"
        elif what == "parts":
            step.parts += data[0]
            step.add("\n\nShared out:\n" + "\n".join(f"{i}. {hide(p)}" for i, p in enumerate(data[1], 1)))
        elif what == "part":
            who, ok, text = data
            step.ready += 1
            step.add(f"\n\n{'✓' if ok else '✕'} {who}: {hide(text)}")
        elif what == "note":
            step.add(f"\n\n{hide(data)}")
        elif what == "call":
            who, call = data
            step.now = ""
            title, arg = STEPS.get(call["name"], (call["name"], ""))
            about = " ".join(str(call["args"].get(arg, "")).split())[:100] if arg else ""
            step.add(hide(f"\n• {who}: {title}{': ' + about if about else ''}"))
        elif what == "done":
            ok, text = data
            step.title = step.plain + (f" · {step.ready} of {step.parts} parts done" if step.parts else "")
            step.finish(ok, hide(text))
            del self.mates[key]
            return
        step.details = step.details[-60000:]      # (hundreds of agents write a lot)
        step.title = step.plain + (f" · {step.ready} of {step.parts} parts done" if step.parts else "") + step.now
        step._label()

    def on_ask(self, req):
        w = self.worker
        if self.sender() is not w:
            return
        card = self.talk.add(AskCard(req))
        self.talk.follow = True
        self.ask_card = card

        def answer(what):
            self.ask_card = None
            card.hide()
            card.deleteLater()
            w.answer(what)
        card.answered.connect(answer)
        self.show_page(self.chat_page)
        if not self.isActiveWindow():
            QApplication.alert(self)

    ask_card = None
    shown_machines = frozenset()

    def on_end(self, err):
        if self.sender() is self.worker:
            self.finish(err)
            if err is None:               # (after a problem or a stop they wait for the person)
                self.send_next()

    def finish(self, err):
        self.painter.stop()
        self.end_thinking()
        if self.ask_card is not None:
            self.ask_card.hide()
            self.ask_card.deleteLater()
            self.ask_card = None
        if self.step:
            self.step.finish(False, "Stopped.")
        for step in self.mates.values():
            step.finish(False, "Stopped.")
        self.mates = {}
        if err is not None and self.pending.strip():
            # keep what was written before it stopped
            self.chat["messages"].append({"role": "assistant", "text": self.pending,
                                          "calls": []})
            if self.live is not None:
                self.live.show_text(guard.shown(self.chat, self.pending))
        self.live, self.step, self.pending = None, None, ""
        if self.worker not in _ending:
            self.worker.wait()
        self.slow = self.worker.slow
        self.worker = None
        # anything a stopped step left open is closed, so the chat can go on
        self.chat["messages"][:] = providers.repair(self.chat["messages"])
        if err is not None and not self.private():
            stopped = isinstance(err, providers.Cancelled)
            export.log(self.chat, len(self.chat["messages"]), what="problem",
                       text="The person stopped it." if stopped else f"Problem: {err}",
                       detail="" if stopped else getattr(err, "detail", "") or type(err).__name__)
        self.save_chat()
        if err is None or isinstance(err, providers.Cancelled):
            self.talk.add_actions(self.chat)
        elif isinstance(err, providers.ProviderError):
            self.talk.add_problem(err)
        else:
            e = providers.ProviderError("Something went wrong in MCOS AI. Try again.",
                                        detail=f"{err.__class__.__name__}: {err}")
            self.talk.add_problem(e)
        self.refresh()
        self.fill_chats()
        self.talking.answered(None if err is not None else guard.shown(self.chat, next(
            (m["text"] for m in reversed(self.chat["messages"]) if m["role"] == "assistant"), "")))

    def stop(self):
        """Stops at once. The AI's thread may still hang on the network for a moment: it ends
        by itself, and nothing it still says is shown or saved."""
        w = self.worker
        if w is None:
            return
        w.stopped = True
        w._ready.set()
        self.chat["messages"] = list(self.chat["messages"])
        _ending.add(w)
        w.finished.connect(lambda: _ending.discard(w))
        self.finish(providers.Cancelled())

    # --- the window -----------------------------------------------------------------------------------

    def changeEvent(self, e):
        # minimising locks a private chat (one that isn't saved would be lost)
        if e.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self.private() and \
                not self.unsaved():
            later(0, self, self.new_chat)
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.chat:
            self.fill_chats()             # a scheduled task may have added one
        super().changeEvent(e)

    def closeEvent(self, e):
        if (self.worker or self.waiting or self.unsaved()) and not self.leave_chat():
            return e.ignore()
        self.signing = False
        if self.setup.job:
            self.setup.job.stop = True
        self.host.stop()
        self.talking.end()
        self.talking.stop_download()
        voice.stop()
        if self.shelf and self.shelf.view:
            self.shelf.view.setPage(None)
        super().closeEvent(e)


def person():
    """The person's first name from their account, for the greeting."""
    try:
        import pwd
        full = pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip()
    except (KeyError, ImportError):
        full = ""
    name = (full or getpass.getuser()).split(" ")[0]
    return name[:1].upper() + name[1:]


def main():
    try:     # the browser part must be loaded before the app starts (if it's installed)
        import PyQt6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        pass
    app = QApplication(sys.argv)
    was_dark = dark_mode.is_dark(app)
    dark_mode.apply_color_scheme(app)
    app.setProperty("made_dark", dark_mode.is_dark(app) and not was_dark)
    app.setApplicationName(NAME)
    app.setDesktopFileName("mcos-local-ai")
    look(app)
    app.styleHints().colorSchemeChanged.connect(lambda _: look(app))
    w = Window()
    w.show()
    code = app.exec()
    own_browser.close()
    if vm.running():
        vm.stop()
    for t in list(_ending):
        if not t.wait(2000):              # still stuck on the network: don't hang or crash
            sys.stdout.flush()
            os._exit(code)
    return code


def look(app):
    f = QFont(app.font())
    if f.pointSizeF() < 10:
        f.setPointSizeF(10.5)
    app.setFont(f)
    p = app.palette()                     # (links in formatted text take their colour from here)
    p.setColor(QPalette.ColorRole.Link, QColor(colours()["accent"]))
    app.setPalette(p)
    app.setStyleSheet(STYLE.format(**colours()))
