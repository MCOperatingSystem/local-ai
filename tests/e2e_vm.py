#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding helper's computer for real (run by CI, needs internet and ideally KVM):
starts the VM, runs commands as the AI would, checks it can't reach this computer's own
services, copies the files out."""

import http.server
import os
import re
import subprocess
import sys
import tempfile
import threading

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import agent, vm  # noqa: E402


def show_logs():
    """What the machine and its network said, for when it doesn't work."""
    print(subprocess.run("ip -br address; ip route", shell=True, capture_output=True, text=True).stdout)
    for name in ("console.log", "passt.log"):
        try:
            with open(vm.d(name), errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        print(f"--- {name}")
        print("\n".join(line for line in text.splitlines() if re.search("ci-info|network|enp|eth0", line)))
        print(text[-3000:])


print("kvm:", vm.kvm(), "network:", vm.network_mode(), "missing:", vm.missing_tools())
assert not vm.missing_tools()

# a service on this computer that the VM must NOT reach
srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
host_port = srv.server_address[1]

try:
    vm.start(memory_mb=2048, cpus=2, progress=lambda s: print(s, flush=True)
             if not s.endswith(" s)") or s.endswith("0 s)") else None)
    for cmd in ("id", "sudo id -u", "pwd", "uname -sr"):
        print(cmd, "->", vm.run(cmd))
    assert vm.run("sudo id -u")[1].strip() == "0"
    assert vm.run("pwd")[1].strip() == vm.WORK
    print(agent.run_tool("write_file", {"path": "hello/main.py", "content": "print('hi')\n"}))
    out = agent.run_tool("run_command", {"command": "python3 hello/main.py || cat hello/main.py"})
    print(out)
    assert "hi" in out
    if vm.network_mode() == "internet":
        code, out = vm.run("curl -sS -m 60 -o /dev/null -w '%{http_code}' https://geo.mirror.pkgbuild.com/")
        print("internet:", code, out)
        assert out.strip().endswith("200"), out
        gw = vm.run("ip route | awk '/default/ {print $3; exit}'")[1].strip()
        code, out = vm.run(f"curl -sS -m 30 http://{gw}:{host_port}/ ; echo rc=$?")
        print("host service through gateway:", out)
        assert "rc=0" not in out, "the VM reached this computer's own service"
    dest = tempfile.mkdtemp()
    vm.copy_out(dest)
    print("copied:", os.listdir(dest))
    assert os.path.exists(os.path.join(dest, "hello", "main.py"))
    print("all good")
finally:
    show_logs()
    vm.stop()
