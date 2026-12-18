# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Use a browser or a computer for me" profile: a browser inside the window that the AI
drives with a mouse and keyboard while the person watches (and can take over or stop)."""

import os
import threading

from PyQt6.QtCore import QBuffer, QEvent, QObject, QPoint, QPointF, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                             QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                             QVBoxLayout, QWidget)

from . import computer, config, ollama, paths

try:
    from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:          # package not installed: the page says what to install
    QWebEngineView = None

HOME = "https://duckduckgo.com/"
SCREEN = (1280, 800)

KEYS = {"enter": Qt.Key.Key_Return, "return": Qt.Key.Key_Return, "tab": Qt.Key.Key_Tab,
        "esc": Qt.Key.Key_Escape, "escape": Qt.Key.Key_Escape,
        "backspace": Qt.Key.Key_Backspace, "delete": Qt.Key.Key_Delete,
        "space": Qt.Key.Key_Space, "up": Qt.Key.Key_Up, "down": Qt.Key.Key_Down,
        "left": Qt.Key.Key_Left, "right": Qt.Key.Key_Right, "home": Qt.Key.Key_Home,
        "end": Qt.Key.Key_End, "pageup": Qt.Key.Key_PageUp, "pagedown": Qt.Key.Key_PageDown,
        "page_up": Qt.Key.Key_PageUp, "page_down": Qt.Key.Key_PageDown,
        "f5": Qt.Key.Key_F5}
MODS = {"ctrl": Qt.KeyboardModifier.ControlModifier,
        "control": Qt.KeyboardModifier.ControlModifier,
        "shift": Qt.KeyboardModifier.ShiftModifier, "alt": Qt.KeyboardModifier.AltModifier,
        "super": Qt.KeyboardModifier.MetaModifier, "meta": Qt.KeyboardModifier.MetaModifier,
        "cmd": Qt.KeyboardModifier.ControlModifier}
BUTTONS = {"left": Qt.MouseButton.LeftButton, "right": Qt.MouseButton.RightButton,
           "middle": Qt.MouseButton.MiddleButton}

DESCRIBE_JS = """(function(x, y) {
  var e = document.elementFromPoint(x, y); var out = "";
  for (var i = 0; e && i < 4; i++, e = e.parentElement) {
    var t = (e.getAttribute && (e.getAttribute("aria-label") || e.getAttribute("title"))) ||
            e.value || e.innerText || "";
    if (/^(A|BUTTON|INPUT|LABEL)$/.test(e.tagName) || e.getAttribute("role") == "button")
      return (t || "").toString().slice(0, 120);
    if (!out) out = (t || "").toString().slice(0, 120);
  }
  return out;
})(%d, %d)"""
FOCUS_JS = """(function() { var e = document.activeElement; if (!e || !e.getBoundingClientRect)
  return [0, 0]; var r = e.getBoundingClientRect();
  return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]; })()"""


class _Gui(QObject):
    """Runs a function on the window's thread and waits for it (the AI works in a thread)."""
    call = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda job: job())

    def run(self, fn, wait_js=False):
        done, box = threading.Event(), {}

        def job():
            try:
                if wait_js:
                    fn(lambda v: (box.update(v=v), done.set()))
                    return
                box["v"] = fn()
            except Exception as e:  # noqa: BLE001
                box["e"] = e
            done.set()
        self.call.emit(job)
        if not done.wait(30):
            raise TimeoutError("the browser didn't answer")
        if "e" in box:
            raise box["e"]
        return box.get("v")


class BrowserScreen:
    """computer.Agent's screen: the browser in the window."""

    def __init__(self, view):
        self.view, self.gui, self._mouse = view, _Gui(), (0, 0)

    def _target(self):
        return self.view.focusProxy() or self.view

    def size(self):
        return self.gui.run(lambda: (self.view.width(), self.view.height()))

    def screenshot(self):
        def grab():
            img = self.view.grab().toImage().scaled(
                self.view.width(), self.view.height(),
                transformMode=Qt.TransformationMode.SmoothTransformation)
            buf = QBuffer()
            buf.open(QBuffer.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            return bytes(buf.data())
        return self.gui.run(grab)

    def _mouse_event(self, kind, x, y, button, buttons):
        pos = QPointF(x, y)
        ev = QMouseEvent(kind, pos, QPointF(self.view.mapToGlobal(QPoint(int(x), int(y)))),
                         button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self._target(), ev)

    def move(self, x, y):
        self._mouse = (x, y)
        self.gui.run(lambda: self._mouse_event(QEvent.Type.MouseMove, x, y,
                                               Qt.MouseButton.NoButton,
                                               Qt.MouseButton.NoButton))

    def click(self, x, y, button="left", count=1):
        b = BUTTONS.get(button, Qt.MouseButton.LeftButton)
        self._mouse = (x, y)

        def do():
            self.view.setFocus()
            self._mouse_event(QEvent.Type.MouseMove, x, y, Qt.MouseButton.NoButton,
                              Qt.MouseButton.NoButton)
            for i in range(count):
                self._mouse_event(QEvent.Type.MouseButtonPress if i == 0 else
                                  QEvent.Type.MouseButtonDblClick, x, y, b, b)
                self._mouse_event(QEvent.Type.MouseButtonRelease, x, y, b,
                                  Qt.MouseButton.NoButton)
        self.gui.run(do)

    def drag(self, x1, y1, x2, y2):
        b = Qt.MouseButton.LeftButton

        def do():
            self._mouse_event(QEvent.Type.MouseButtonPress, x1, y1, b, b)
            for i in range(1, 11):
                self._mouse_event(QEvent.Type.MouseMove, x1 + (x2 - x1) * i / 10,
                                  y1 + (y2 - y1) * i / 10, Qt.MouseButton.NoButton, b)
            self._mouse_event(QEvent.Type.MouseButtonRelease, x2, y2, b,
                              Qt.MouseButton.NoButton)
        self._mouse = (x2, y2)
        self.gui.run(do)

    def mouse(self):
        return self._mouse

    def scroll(self, x, y, dy):
        def do():
            ev = QWheelEvent(QPointF(x, y), QPointF(self.view.mapToGlobal(QPoint(x, y))),
                             QPoint(0, 0), QPoint(0, int(dy)), Qt.MouseButton.NoButton,
                             Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                             False)
            QApplication.sendEvent(self._target(), ev)
        self.gui.run(do)

    def _key(self, key, mods=Qt.KeyboardModifier.NoModifier, text=""):
        t = self._target()
        QApplication.sendEvent(t, QKeyEvent(QEvent.Type.KeyPress, key, mods, text))
        QApplication.sendEvent(t, QKeyEvent(QEvent.Type.KeyRelease, key, mods, text))

    def type(self, text):
        def do():
            for ch in text:
                if ch == "\n":
                    self._key(Qt.Key.Key_Return, text="\r")
                else:
                    self._key(Qt.Key.Key_unknown if not ch.isalnum() else
                              Qt.Key(ord(ch.upper())) if ch.isascii() else Qt.Key.Key_unknown,
                              text=ch)
        self.gui.run(do)

    def keys(self, names):
        mods = Qt.KeyboardModifier.NoModifier
        key, text = None, ""
        for n in names:
            low = str(n).lower()
            if low in MODS:
                mods |= MODS[low]
            elif low in KEYS:
                key = KEYS[low]
            elif len(n) == 1:
                key, text = Qt.Key(ord(n.upper())), n
        if key is None:
            return
        txt = text if mods == Qt.KeyboardModifier.NoModifier else ""
        if key == Qt.Key.Key_Return:
            txt = "\r"
        self.gui.run(lambda: self._key(key, mods, txt))

    def _js(self, code):
        return self.gui.run(lambda cb: self.view.page().runJavaScript(code, 0, cb),
                            wait_js=True)

    def describe(self, x, y):
        try:
            z = self.gui.run(lambda: self.view.zoomFactor()) or 1
            return str(self._js(DESCRIBE_JS % (int(x / z), int(y / z))) or "")
        except Exception:  # noqa: BLE001
            return ""

    def focus_point(self):
        try:
            p = self._js(FOCUS_JS) or [0, 0]
            return int(p[0]), int(p[1])
        except Exception:  # noqa: BLE001
            return 0, 0


class ComputerPage(QWidget):
    asked = pyqtSignal(str, object)
    logged = pyqtSignal(str)
    finished = pyqtSignal(str)

    def __init__(self, win, cfg, top_bar):
        super().__init__()
        self.win, self.cfg = win, cfg
        self.model = cfg["ollama_name"]
        self.worker, self.stop_flag = None, False
        lay = QVBoxLayout(self)
        lay.addLayout(top_bar)
        if QWebEngineView is None:
            lay.addWidget(QLabel("The browser part of Qt is missing. Install the package "
                                 "python-pyqt6-webengine (Arch), python3-pyqt6.qtwebengine "
                                 "(Debian/Ubuntu) or python3-pyqt6-webengine (Fedora)."))
            lay.addStretch(1)
            return
        nav = QHBoxLayout()
        back = QPushButton("◀")
        nav.addWidget(back)
        self.url = QLineEdit()
        nav.addWidget(self.url, 1)
        lay.addLayout(nav)
        split = QSplitter()
        lay.addWidget(split, 1)
        os.makedirs(os.path.join(paths.root(), "browser"), exist_ok=True)
        self.profile = QWebEngineProfile("mcos-local-ai", self)
        self.profile.setPersistentStoragePath(os.path.join(paths.root(), "browser"))
        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.setMinimumSize(640, 400)
        self.view.resize(*SCREEN)
        split.addWidget(self.view)
        back.clicked.connect(self.view.back)
        self.url.returnPressed.connect(self.go)
        self.view.urlChanged.connect(lambda u: self.url.setText(u.toString()))
        self.view.load(QUrl(cfg.get("home") or HOME))

        side = QWidget()
        sl = QVBoxLayout(side)
        sl.addWidget(QLabel("<b>What should the AI do?</b>"))
        self.task = QPlainTextEdit()
        self.task.setPlaceholderText("e.g. Find the opening hours of the library in my town")
        self.task.setMaximumHeight(110)
        sl.addWidget(self.task)
        row = QHBoxLayout()
        self.go_btn = QPushButton("Start")
        self.go_btn.setProperty("primary", True)
        self.go_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        row.addWidget(self.go_btn)
        row.addWidget(self.stop_btn)
        sl.addLayout(row)
        self.status = QLabel("You can use the browser yourself too. The AI asks you before "
                             "it sends, buys, deletes or signs in anything.")
        self.status.setWordWrap(True)
        sl.addWidget(self.status)
        self.log = QListWidget()
        self.log.setWordWrap(True)
        sl.addWidget(self.log, 1)
        split.addWidget(side)
        split.setSizes([900, 340])
        self.logged.connect(self._log)
        self.asked.connect(self._ask)
        self.finished.connect(self._finished)

    def go(self):
        u = self.url.text().strip()
        if u and "://" not in u:
            u = ("https://" + u) if "." in u and " " not in u else \
                HOME + "?q=" + QUrl.toPercentEncoding(u).data().decode()
        self.view.load(QUrl(u))

    def _log(self, text):
        self.log.addItem(text)
        self.log.scrollToBottom()

    def _ask(self, question, reply):
        """reply: [answer, threading.Event] filled for the AI's thread."""
        if question.startswith("The AI wants to"):
            ok = QMessageBox.question(self, "Local AI", question) == \
                QMessageBox.StandardButton.Yes
            reply[0] = "yes" if ok else None
        else:
            text, ok = QInputDialog.getText(self, "The AI asks", question)
            reply[0] = (text or "yes") if ok else None
        reply[1].set()

    def ask(self, question):
        reply = [None, threading.Event()]
        self.logged.emit("❓ " + question)
        self.asked.emit(question, reply)
        while not reply[1].wait(0.5):
            if self.stop_flag:
                return None
        return reply[0]

    def start(self):
        task = self.task.toPlainText().strip()
        if not task or self.worker:
            return
        self.stop_flag = False
        self.go_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.status.setText("🟢 The AI is working. Press Stop to take over.")
        self._log("▶ " + task)
        config.touch_model(self.model)
        screen = BrowserScreen(self.view)

        def work():
            try:
                ollama.start()
                agent = computer.Agent(self.model, screen, self.logged.emit, self.ask,
                                       lambda: self.stop_flag)
                out = agent.run(task)
            except computer.Stopped:
                out = "Stopped. You have the browser."
            except Exception as e:  # noqa: BLE001
                out = f"Something went wrong: {e}"
            self.finished.emit(out)
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def stop(self):
        self.stop_flag = True
        self.status.setText("Stopping after this step…")

    def _finished(self, text):
        self.worker = None
        self._log("■ " + text)
        self.status.setText(text)
        self.go_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    def shutdown(self):
        self.stop_flag = True
