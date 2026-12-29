# SPDX-License-Identifier: GPL-3.0-or-later
"""The AI's own computer with a desktop it uses by mouse and keyboard.

It's the same virtual machine as for coding (vm.py), with a small desktop (Xfce +
Firefox) added once. The AI sees its screen and moves its mouse and keyboard through QEMU's
control socket (QMP), like a person in front of it: nothing on this computer is reachable
from inside."""

import json
import socket
import threading
import time

from . import osdep, vm

# Wayland (labwc), not X: no X server to keep in step with, and the screen QEMU shows is the
# whole picture, pointer included (software cursor).
if vm.ARM:   # (Debian's names)
    PACKAGES = "labwc foot firefox-esr wtype wlr-randr fonts-dejavu fonts-noto-core"
    FIREFOX = "firefox-esr"
else:
    PACKAGES = "labwc foot firefox wtype wlr-randr ttf-dejavu noto-fonts"
    FIREFOX = "firefox"
MARKER = ".mcos-desktop-2"
WIDTH, HEIGHT = 1280, 800
ABS_MAX = 0x7FFF

MENU = f"""<?xml version="1.0"?>
<openbox_menu><menu id="root-menu" label="">
  <item label="Firefox"><action name="Execute" command="{FIREFOX}"/></item>
  <item label="Terminal"><action name="Execute" command="foot"/></item>
</menu></openbox_menu>
"""

SETUP = f"""set -e
{vm.REFRESH}
{vm.INSTALL} {PACKAGES}
sudo mkdir -p /etc/systemd/system/getty@tty1.service.d
printf '[Service]\\nExecStart=\\nExecStart=-/sbin/agetty --autologin {vm.USER} --noclear %%I $TERM\\n' \\
  | sudo tee /etc/systemd/system/getty@tty1.service.d/autologin.conf >/dev/null
mkdir -p ~/.config/labwc
cat > ~/.config/labwc/menu.xml <<'MENU'
{MENU}MENU
cat > ~/.config/labwc/autostart <<'AUTO'
wlr-randr --output Virtual-1 --custom-mode {WIDTH}x{HEIGHT} || wlr-randr --output Virtual-1 --mode {WIDTH}x{HEIGHT}
{FIREFOX} &
AUTO
cat > ~/.config/labwc/environment <<'ENV'
WLR_RENDERER=pixman
WLR_NO_HARDWARE_CURSORS=1
MOZ_ENABLE_WAYLAND=1
ENV
grep -q labwc ~/.bash_profile 2>/dev/null || cat >> ~/.bash_profile <<'PROFILE'
if [ -z "$WAYLAND_DISPLAY" ] && [ "$(tty)" = /dev/tty1 ]; then
  export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1
  exec labwc > ~/.labwc.log 2>&1
fi
PROFILE
touch ~/{MARKER}
sudo systemctl daemon-reload
sudo systemctl restart getty@tty1
"""


WAYLAND = "export XDG_RUNTIME_DIR=/run/user/$(id -u) WAYLAND_DISPLAY=wayland-0; "


def has_desktop():
    return vm.run(f"test -f ~/{MARKER}", timeout=20)[0] == 0


def start(progress=lambda s: None):
    """Starts the AI's computer and gives it a desktop (the first time takes a while)."""
    vm.start(progress=progress)
    if not has_desktop():
        progress("Installing a desktop and Firefox in the AI's computer (once, a few "
                 "minutes)…")
        code, out = vm.run(SETUP, timeout=3600)
        if code:
            raise vm.VmError("Installing the desktop failed:\n" + out[-1500:])


# Keys by the names the model uses -> QEMU key codes.
QCODES = {"enter": "ret", "return": "ret", "tab": "tab", "esc": "esc", "escape": "esc",
          "backspace": "backspace", "delete": "delete", "space": "spc", "up": "up",
          "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
          "pageup": "pgup", "pagedown": "pgdn", "page_up": "pgup", "page_down": "pgdn",
          "ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt",
          "super": "meta_l", "meta": "meta_l", "win": "meta_l", "cmd": "ctrl",
          "insert": "insert", "menu": "menu", "printscreen": "print"}
QCODES.update({f"f{i}": f"f{i}" for i in range(1, 13)})
CHARS = {" ": "spc", "-": "minus", "=": "equal", "[": "bracket_left", "]": "bracket_right",
         "\\": "backslash", ";": "semicolon", "'": "apostrophe", "`": "grave_accent",
         ",": "comma", ".": "dot", "/": "slash", "\n": "ret", "\t": "tab"}
SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8",
           "(": "9", ")": "0", "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";",
           '"': "'", "~": "`", "<": ",", ">": ".", "?": "/"}


def char_keys(ch):
    """(qcode, shift) for a character a US keyboard can type, else None."""
    shift = False
    if ch in SHIFTED:
        ch, shift = SHIFTED[ch], True
    elif ch.isascii() and ch.isalpha() and ch.isupper():
        ch, shift = ch.lower(), True
    if ch.isascii() and ch.isalnum():
        return ch, shift
    if ch in CHARS:
        return CHARS[ch], shift
    return None


class Qmp:
    """A tiny client for QEMU's control socket."""

    def __init__(self, path):
        self.path, self.sock, self.lock = path, None, threading.Lock()

    def _connect(self):
        if osdep.LINUX:
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(20)
            s.connect(self.path)
        else:
            with open(vm.d("qmp-port")) as f:
                s = socket.create_connection(("127.0.0.1", int(f.read())), 20)
        self.sock, self.buf = s, b""
        self._read()                       # greeting
        self._send({"execute": "qmp_capabilities"})

    def _read(self):
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("the AI's computer closed its control link")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def _send(self, msg):
        self.sock.sendall(json.dumps(msg).encode() + b"\n")
        while True:
            r = self._read()
            if "return" in r:
                return r["return"]
            if "error" in r:
                raise vm.VmError(r["error"].get("desc", "QEMU error"))
            # anything else is an event: skip it

    def cmd(self, name, **args):
        with self.lock:
            for attempt in (0, 1):
                try:
                    if self.sock is None:
                        self._connect()
                    return self._send({"execute": name, **({"arguments": args} if args else {})})
                except OSError:
                    self.close()
                    if attempt:
                        raise

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None


def _btn(button, down):
    return {"type": "btn", "data": {"down": down, "button": button}}


def _key(code, down):
    return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": code}}}


class VmScreen:
    """computer.Agent's screen: the AI's own computer."""

    def __init__(self, qmp=None):
        self.qmp = qmp or Qmp(vm.d("qmp.socket"))
        self._mouse, self._size = (0, 0), (WIDTH, HEIGHT)
        self.shot_path = vm.d("screen.png")
        # ARM machines have no PS/2: the keyboard is on USB, which remembers only 16 presses and
        # drops the rest, so give the machine time to read them
        self.pace = (0.02 if vm.kvm() else 0.1) if vm.ARM else 0

    def screenshot(self):
        try:
            self.qmp.cmd("screendump", filename=self.shot_path, format="png")
            with open(self.shot_path, "rb") as f:
                png = f.read()
        except vm.VmError:                  # QEMU older than 7.1: PPM only
            self.qmp.cmd("screendump", filename=self.shot_path + ".ppm")
            png = _ppm_to_png(self.shot_path + ".ppm")
        self._size = _png_size(png) or self._size
        return png

    def size(self):
        return self._size

    def _abs(self, x, y):
        w, h = self._size
        return [{"type": "abs", "data": {"axis": "x",
                                         "value": round(x * ABS_MAX / max(1, w - 1))}},
                {"type": "abs", "data": {"axis": "y",
                                         "value": round(y * ABS_MAX / max(1, h - 1))}}]

    def send(self, events):
        self.qmp.cmd("input-send-event", events=events)
        if self.pace:
            time.sleep(self.pace * len(events))

    def move(self, x, y):
        self._mouse = (x, y)
        self.send(self._abs(x, y))

    def button(self, button, down):
        self.send([_btn(button, down)])

    def click(self, x, y, button="left", count=1):
        self.move(x, y)
        for _ in range(count):
            self.send([_btn(button, True)])
            self.send([_btn(button, False)])

    def drag(self, x1, y1, x2, y2):
        self.move(x1, y1)
        self.send([_btn("left", True)])
        for i in range(1, 11):
            self.send(self._abs(x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10))
        self.send([_btn("left", False)])
        self._mouse = (x2, y2)

    def mouse(self):
        return self._mouse

    def scroll(self, x, y, dy):
        self.move(x, y)
        wheel = "wheel-up" if dy > 0 else "wheel-down"
        for _ in range(max(1, min(20, abs(int(dy)) // 100))):
            self.send([_btn(wheel, True)])
            self.send([_btn(wheel, False)])

    def press(self, codes):
        self.send([_key(c, True) for c in codes])
        self.send([_key(c, False) for c in reversed(codes)])

    def type(self, text):
        other = ""
        for ch in text:
            k = char_keys(ch)
            if k is None:
                other += ch
                continue
            if other:
                self._type_other(other)
                other = ""
            self.press(["shift", k[0]] if k[1] else [k[0]])
        if other:
            self._type_other(other)

    def _type_other(self, text):
        """Letters a US keyboard can't type (é, ü, emoji…): typed inside by wtype."""
        vm.run(WAYLAND + "wtype -- " + vm._q(text), 30)

    def keys(self, names):
        codes = []
        for n in names:
            low = str(n).lower()
            if low in QCODES:
                codes.append(QCODES[low])
            elif len(str(n)) == 1 and char_keys(str(n)):
                codes.append(char_keys(str(n))[0])
        if codes:
            self.press(codes)

    def describe(self, x, y):
        return ""          # no page text to read here: the model asks first itself

    def focus_point(self):
        return self._mouse


def _png_size(png):
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def _ppm_to_png(path):
    from PyQt6.QtCore import QBuffer
    from PyQt6.QtGui import QImage
    img = QImage(path)
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())
