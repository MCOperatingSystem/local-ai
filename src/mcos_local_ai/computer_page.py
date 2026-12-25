# SPDX-License-Identifier: GPL-3.0-or-later
"""Screens the AI can see and use: a browser inside the window that it
drives with a mouse and keyboard while the person watches (and can take over or stop)."""

import json
import os
import threading
import time

from PyQt6.QtCore import (QBuffer, QEvent, QObject, QPoint, QPointF, Qt, QTimer, pyqtSignal)
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QPixmap, QWheelEvent
from PyQt6.QtWidgets import (QApplication, QLabel, QSizePolicy)

from . import paths, vm_desktop

try:
    from PyQt6.QtWebEngineCore import QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:          # package not installed: the page says what to install
    QWebEngineView = None

HOME = "https://duckduckgo.com/"
BROWSER_HINT = ("You can use the browser yourself too. The AI asks you before it sends, buys, "
                "deletes or signs in anything.")
VM_HINT = ("This is the AI's own computer. Press Stop, then click and type on it to take over. "
           "The AI asks you before it sends, buys, deletes or signs in anything.")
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


_profile = None


def shared_profile():
    """The app's one browser profile (cookies and sign-ins), used by every browser in it: two
    profiles writing the same files would break them."""
    global _profile
    if _profile is None:
        os.makedirs(os.path.join(paths.root(), "browser"), exist_ok=True)
        _profile = QWebEngineProfile("mcos-local-ai", QApplication.instance())
        _profile.setPersistentStoragePath(os.path.join(paths.root(), "browser"))
        _profile.setCachePath(os.path.join(paths.root(), "browser", "cache"))
        # keep every login, also "session" cookies, so sites stay signed in for the AI
        _profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        _profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    return _profile


def _history_file():
    return os.path.join(paths.root(), "browser", "history.json")


def load_history():
    """Pages visited in the app's browser, newest first."""
    try:
        with open(_history_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def add_history(url, title, keep=500):
    hist = [h for h in load_history() if h.get("url") != url]
    hist.insert(0, {"url": url, "title": title, "time": int(time.time())})
    os.makedirs(os.path.dirname(_history_file()), exist_ok=True)
    tmp = _history_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(hist[:keep], f)
    os.replace(tmp, _history_file())


def clear_history():
    try:
        os.remove(_history_file())
    except FileNotFoundError:
        pass


EDITABLE_JS = """(function() { var e = document.activeElement;
  while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
  if (!e) return false; var t = (e.tagName || "").toUpperCase();
  if (t == "IFRAME") return true;   // can't look inside other sites' frames: let it type
  return t == "TEXTAREA" || t == "SELECT" || !!e.isContentEditable ||
    (t == "INPUT" && !/^(button|submit|checkbox|radio|image|reset|file|range|color)$/i.test(e.type));
})()"""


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
        # the AI's mouse pointer, drawn over the page so the person sees where it points
        self.dot = QLabel(view)
        self.dot.setFixedSize(16, 16)
        self.dot.setStyleSheet("background: rgba(230, 40, 40, 200); border: 2px solid white;"
                               " border-radius: 8px;")
        self.dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.dot.hide()

    def _point(self, x, y):
        self.dot.move(int(x) - 8, int(y) - 8)
        self.dot.show()
        self.dot.raise_()

    def _target(self):
        return self.view.focusProxy() or self.view

    def size(self):
        return self.gui.run(lambda: (self.view.width(), self.view.height()))

    def screenshot(self):
        def grab():
            shown = self.dot.isVisible()
            self.dot.hide()
            img = self.view.grab().toImage().scaled(
                self.view.width(), self.view.height(),
                transformMode=Qt.TransformationMode.SmoothTransformation)
            buf = QBuffer()
            buf.open(QBuffer.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            self.dot.setVisible(shown)
            return bytes(buf.data())
        return self.gui.run(grab)

    def _mouse_event(self, kind, x, y, button, buttons):
        self._point(x, y)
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

    def can_type(self):
        """False when no text box has the keyboard (typing would go nowhere)."""
        try:
            return bool(self._js(EDITABLE_JS))
        except Exception:  # noqa: BLE001
            return True

    def focus_point(self):
        try:
            p = self._js(FOCUS_JS) or [0, 0]
            return int(p[0]), int(p[1])
        except Exception:  # noqa: BLE001
            return 0, 0


# Keys the person presses on the AI's computer (when taking over) -> QEMU key codes.
QT_QCODES = {Qt.Key.Key_Return: "ret", Qt.Key.Key_Enter: "kp_enter", Qt.Key.Key_Tab: "tab",
             Qt.Key.Key_Backtab: "tab", Qt.Key.Key_Escape: "esc",
             Qt.Key.Key_Backspace: "backspace", Qt.Key.Key_Delete: "delete",
             Qt.Key.Key_Space: "spc", Qt.Key.Key_Up: "up", Qt.Key.Key_Down: "down",
             Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Home: "home",
             Qt.Key.Key_End: "end", Qt.Key.Key_PageUp: "pgup", Qt.Key.Key_PageDown: "pgdn",
             Qt.Key.Key_Shift: "shift", Qt.Key.Key_Control: "ctrl", Qt.Key.Key_Alt: "alt",
             Qt.Key.Key_Meta: "meta_l", Qt.Key.Key_Super_L: "meta_l",
             Qt.Key.Key_Insert: "insert", Qt.Key.Key_Minus: "minus", Qt.Key.Key_Equal: "equal",
             Qt.Key.Key_BracketLeft: "bracket_left", Qt.Key.Key_BracketRight: "bracket_right",
             Qt.Key.Key_Backslash: "backslash", Qt.Key.Key_Semicolon: "semicolon",
             Qt.Key.Key_Apostrophe: "apostrophe", Qt.Key.Key_QuoteLeft: "grave_accent",
             Qt.Key.Key_Comma: "comma", Qt.Key.Key_Period: "dot", Qt.Key.Key_Slash: "slash"}
QT_QCODES.update({Qt.Key(Qt.Key.Key_F1.value + i): f"f{i + 1}" for i in range(12)})
QT_QCODES.update({Qt.Key(Qt.Key.Key_A.value + i): chr(97 + i) for i in range(26)})
QT_QCODES.update({Qt.Key(Qt.Key.Key_0.value + i): str(i) for i in range(10)})
QT_BUTTONS = {Qt.MouseButton.LeftButton: "left", Qt.MouseButton.RightButton: "right",
              Qt.MouseButton.MiddleButton: "middle"}


def qcode_for(event):
    """QEMU key for a key the person pressed (shifted symbols map to their base key)."""
    code = QT_QCODES.get(Qt.Key(event.key()))
    if code is None and event.text():
        k = vm_desktop.char_keys(event.text())
        code = k[0] if k else None
    return code


class LiveView(QLabel):
    """The AI's computer's screen, refreshed about once a second. The person can click and
    type on it to take over (the AI should be stopped first)."""
    shot = pyqtSignal(bytes)

    def __init__(self):
        super().__init__("The AI's computer isn't running yet.")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(640, 400)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.screen, self.busy, self.pix = None, False, None
        self.shot.connect(self._show)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def attach(self, screen):
        self.screen = screen
        self.timer.start(500)
        self.refresh()

    def refresh(self):
        if self.screen is None or self.busy or not self.isVisible():
            return
        self.busy = True

        def grab():
            try:
                self.shot.emit(self.screen.screenshot())
            except Exception:  # noqa: BLE001  (VM stopped / restarting: try again later)
                self.shot.emit(b"")
        threading.Thread(target=grab, daemon=True).start()

    def _show(self, png):
        self.busy = False
        if not png:
            return
        pix = QPixmap()
        pix.loadFromData(png, "PNG")
        self.pix = pix
        self.setPixmap(pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation))

    def _to_vm(self, pos):
        """Point on this label -> point on the AI's screen, or None if outside it."""
        if not self.pix or self.screen is None:
            return None
        shown = self.pixmap().size()
        x0 = (self.width() - shown.width()) / 2
        y0 = (self.height() - shown.height()) / 2
        fx, fy = (pos.x() - x0) / shown.width(), (pos.y() - y0) / shown.height()
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            return None
        w, h = self.screen.size()
        return fx * (w - 1), fy * (h - 1)

    def _safe(self, fn, *a):
        if self.screen is not None:
            threading.Thread(target=lambda: _quiet(fn, *a), daemon=True).start()

    def mouseMoveEvent(self, e):
        p = self._to_vm(e.position())
        if p:
            self._safe(self.screen.move, *p)

    def mousePressEvent(self, e):
        self.setFocus()
        p = self._to_vm(e.position())
        if p and e.button() in QT_BUTTONS:
            self._safe(lambda: (self.screen.move(*p),
                                self.screen.button(QT_BUTTONS[e.button()], True)))

    def mouseReleaseEvent(self, e):
        if e.button() in QT_BUTTONS:
            self._safe(self.screen.button, QT_BUTTONS[e.button()], False)

    def wheelEvent(self, e):
        p = self._to_vm(e.position())
        if p:
            self._safe(self.screen.scroll, *p, e.angleDelta().y())

    def keyPressEvent(self, e):
        code = qcode_for(e)
        if code and self.screen is not None:
            self._safe(self.screen.send, [vm_desktop._key(code, True)])

    def keyReleaseEvent(self, e):
        code = qcode_for(e)
        if code and self.screen is not None and not e.isAutoRepeat():
            self._safe(self.screen.send, [vm_desktop._key(code, False)])

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.pix:
            self.setPixmap(self.pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))


def _quiet(fn, *a):
    try:
        fn(*a)
    except Exception:  # noqa: BLE001
        pass
