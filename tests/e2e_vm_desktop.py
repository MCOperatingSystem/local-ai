#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The AI's own computer with a desktop, for real (run by CI, needs internet and KVM):
installs the desktop, takes screenshots, moves the mouse and types through QEMU like the AI
does, and checks inside that the mouse landed and the letters arrived."""

import os
import sys
import tempfile
import time

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import vm, vm_desktop  # noqa: E402

X = "DISPLAY=:0 XAUTHORITY=$HOME/.Xauthority "


def wait_for(cmd, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        code, out = vm.run(cmd, 30)
        if code == 0:
            return out
        time.sleep(3)
    raise AssertionError(f"timed out: {cmd}: {out}")


try:
    vm_desktop.start(progress=lambda s: print(s, flush=True)
                     if not s.endswith(" s)") or s.endswith("0 s)") else None)
    assert vm_desktop.has_desktop()
    print(wait_for(X + "xdotool getdisplaygeometry"))
    wait_for("pgrep -x xfdesktop || pgrep -x xfce4-panel")
    time.sleep(5)
    s = vm_desktop.VmScreen()
    png = s.screenshot()
    print("screen:", s.size(), len(png), "bytes")
    assert png[:4] == b"\x89PNG" and s.size()[0] >= 800, s.size()
    open(os.path.join(tempfile.gettempdir(), "vm-desktop.png"), "wb").write(png)

    # the mouse goes exactly where the AI says
    w, h = s.size()
    for x, y in ((w // 2, h // 2), (100, 200)):
        s.move(x, y)
        time.sleep(1)
        loc = vm.run(X + "xdotool getmouselocation")[1]
        print("move", (x, y), "->", loc.strip())
        got = dict(p.split(":") for p in loc.split() if ":" in p)
        assert abs(int(got["x"]) - x) <= 2 and abs(int(got["y"]) - y) <= 2, loc

    # typing arrives in a window, in order, with shifted symbols and Enter
    vm.run("rm -f /tmp/typed; " + X + "setsid xfce4-terminal --disable-server "
           "-x bash -c 'read -r line; printf %s \"$line\" > /tmp/typed' >/dev/null 2>&1 &")
    wait_for(X + "xdotool search --class xfce4-terminal")
    time.sleep(3)
    wid = vm.run(X + "xdotool search --class xfce4-terminal | tail -1")[1].strip()
    vm.run(X + f"xdotool windowactivate --sync {wid}")
    time.sleep(1)
    text = "Hello World 123 a-b_c (x) @home!"
    s.type(text + "\n")
    out = wait_for("cat /tmp/typed", 30)
    print("typed ->", repr(out))
    assert out == text, out

    # a click arrives: xdotool selectwindow waits for one mouse click and names the window
    vm.run("rm -f /tmp/sel; " + X + "setsid bash -c 'xdotool selectwindow > /tmp/sel' "
           ">/dev/null 2>&1 &")
    time.sleep(2)
    s.click(w // 2, h // 2)
    out = wait_for("test -s /tmp/sel && cat /tmp/sel", 20)
    print("clicked window:", out.strip())
    print("all good")
finally:
    try:
        print(open(vm.d("console.log"), errors="replace").read()[-2000:])
    except OSError:
        pass
    vm.stop()
