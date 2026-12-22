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

W = vm_desktop.WAYLAND
SLOW = 1 if vm.kvm() else 8      # without KVM everything in it takes this much longer


def wait_for(cmd, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout * SLOW:
        code, out = vm.run(cmd, 30)
        if code == 0:
            return out
        time.sleep(3)
    raise AssertionError(f"timed out: {cmd}: {out}")


try:
    vm_desktop.start(progress=lambda s: print(s, flush=True)
                     if not s.endswith(" s)") or s.endswith("0 s)") else None)
    assert vm_desktop.has_desktop()
    wait_for("test -S /run/user/$(id -u)/wayland-0")
    time.sleep(10 * SLOW)
    # Firefox out of the way, or its window takes the typing (it's "firefox-esr" on Debian)
    wait_for(f"! pkill -x {vm_desktop.FIREFOX}", 30)
    time.sleep(2 * SLOW)
    s = vm_desktop.VmScreen()
    png = s.screenshot()
    print("screen:", s.size(), len(png), "bytes")
    assert png[:4] == b"\x89PNG" and s.size()[0] >= 800, s.size()
    w, h = s.size()

    # typing arrives in a window, in order, with shifted symbols and Enter
    vm.run("rm -f /tmp/typed /tmp/ready; " + W + "setsid foot --maximized bash -c "
           "'touch /tmp/ready; read -r line; printf %s \"$line\" > /tmp/typed' >/dev/null 2>&1 &")
    wait_for("test -e /tmp/ready", 30)
    time.sleep(4 * SLOW)
    text = "Hello World 123 a-b_c (x) @home!"
    s.type(text + "\n")
    out = wait_for("cat /tmp/typed", 30)
    print("typed ->", repr(out))
    assert out == text, out

    # clicks land where the AI says: the terminal reports each click's text cell
    script = (r'touch /tmp/ready; printf "\e[?1000h\e[?1006h"; IFS= read -rsd M -t 600 a; '
              r'IFS= read -rsd M -t 600 b; printf %s "$a|$b" > /tmp/clicks')
    vm.run("rm -f /tmp/clicks /tmp/ready; " + W + "setsid foot --maximized bash -c " + vm._q(script) +
           " >/dev/null 2>&1 &")
    wait_for("test -e /tmp/ready", 30)
    time.sleep(4 * SLOW)
    s.click(w * 0.3, h * 0.5)
    time.sleep(0.5)
    s.click(w * 0.7, h * 0.5)
    out = wait_for("cat /tmp/clicks", 30)
    print("clicks ->", repr(out))
    import re
    cells = [tuple(map(int, m)) for m in re.findall(r"<\d+;(\d+);(\d+)", out)]
    first, second = cells[0], cells[-1]
    assert second[0] > first[0] + 10 and abs(second[1] - first[1]) <= 1, cells
    open(os.path.join(tempfile.gettempdir(), "vm-desktop.png"), "wb").write(s.screenshot())
    print("all good")
finally:
    try:
        print(open(vm.d("console.log"), errors="replace").read()[-2000:])
        print(vm.run("ps -eo etimes,pcpu,args --sort=-pcpu | head -15; tail -30 ~/.labwc.log")[1])
    except OSError:
        pass
    vm.stop()
