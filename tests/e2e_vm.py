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
from mcos_local_ai import agent, github, osdep, pull_requests, vm  # noqa: E402


def show_logs():
    """What the machine and its network said, for when it doesn't work."""
    if osdep.LINUX:
        print(subprocess.run("ip -br address; ip route", shell=True, capture_output=True, text=True).stdout)
    if vm.port():
        r = subprocess.run(vm.ssh_cmd() + ["ls -ld " + vm.WORK + "; systemctl list-jobs --no-pager"],
                           capture_output=True, text=True, timeout=200)
        print("login:", r.returncode, r.stdout, r.stderr)
    try:
        with open(vm.d("console.log"), errors="replace") as f:
            text = f.read()
    except OSError:
        return
    print("\n".join(line for line in text.splitlines() if re.search("ci-info|etwork|enp|eth0", line)))
    print(text[-3000:])


print("kvm:", vm.kvm(), "network:", vm.network_mode(), "missing:", vm.missing_tools())
if vm.missing_tools() and vm.installable():       # (Windows and Mac: the app gets QEMU itself)
    vm.install_tools(print)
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
    # the compilers are there from the start
    if vm.network_mode() == "internet":
        why = vm.prepare(tell=lambda t: print(t, end="", flush=True))
        assert why is None, why
        assert vm.prepare() is None
        code, out = vm.run("printf 'int main(){return 7;}' > a.c && gcc a.c && ./a.out; echo rc=$?; "
                           "g++ --version && cmake --version && node --version && rg --version && pip --version")
        print(out)
        assert code == 0 and "rc=7" in out
    # files go in, are read and changed, and mistakes are noticed
    mine = os.path.join(tempfile.mkdtemp(), "my project")
    os.makedirs(os.path.join(mine, "node_modules"))
    with open(os.path.join(mine, "it's.py"), "w", newline="\n") as f:
        f.write("print('one')\n")
    vm.copy_in(mine)
    assert vm.run("ls 'my project'")[1].strip() == "it's.py"
    assert vm.read_file("my project/it's.py") == "print('one')\n"
    assert vm.write_file("~/work/my project/it's.py", "print('two'\n")[0] == 0
    assert "SyntaxError" in vm.mistakes("my project/it's.py"), vm.mistakes("my project/it's.py")
    assert vm.write_file("my project/it's.py", "print('two')\n")[0] == 0 and not vm.mistakes("my project/it's.py")
    for part, name in (("my project", "it's.py"), ("my project/it's.py", "it's.py")):
        got = tempfile.mkdtemp()
        vm.copy_out(got, part)
        assert os.listdir(got) == [name], os.listdir(got)
    # a project from GitHub (here a folder): it goes in as it is there, and the AI's commits come out again
    if not osdep.LINUX:
        site = tempfile.mkdtemp().replace("\\", "/")

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *args], check=True,
                                  capture_output=True, text=True).stdout
        git("init", "-q", "-b", "main", site + "/first")
        for name, text in (("start.sh", "#!/bin/sh\necho started\n"), ("dos.txt", "one\r\n")):
            with open(f"{site}/first/{name}", "w", newline="") as f:
                f.write(text)
            git("-C", site + "/first", "-c", "core.autocrlf=false", "add", name)
        git("-C", site + "/first", "update-index", "--chmod=+x", "start.sh")
        git("-C", site + "/first", "commit", "-qm", "first")
        os.makedirs(site + "/anna")
        git("clone", "-q", "--bare", site + "/first", site + "/anna/game.git")
        pull_requests.SITE = "file://" + ("" if site.startswith("/") else "/") + site + "/"
        github.token, github.user, github.email = lambda: "x", lambda: "anna", lambda: "a@example.com"
        github.api = lambda *a, **k: {"default_branch": "main"}
        github.parse_repo = lambda t: "anna/game"
        place = pull_requests.Safe(vm.WORK + "/game")
        about = pull_requests.clone("anna/game", place)
        assert "start.sh" in about, about
        code, out = vm.run("cd game && git status --porcelain && ./start.sh && stat -c %a dos.txt start.sh && "
                           "echo two >> dos.txt && git commit -qam second && echo new > new.txt")
        print("from GitHub:", code, out)
        assert code == 0 and out.split() in (["started", "644", "755"], ["started", "664", "775"]), out
        assert pull_requests.commit_all(place, "third", new=True) == []
        work = pull_requests.prepare(place, "Better")
        print(work.files)
        assert "+two" in work.changes and "new.txt" in work.files, work
        pull_requests.push(work)
        assert git("-C", site + "/anna/game.git", "show", "mcos-ai/better:new.txt") == "new\n"
    # a build that's cut off is really over, and doesn't lock out the next one
    code, out = vm.run("flock lock sh -c 'while :; do :; done'", timeout=5)
    print("cut off:", code, out)
    assert code == 124
    code, out = vm.run("flock -w 5 lock echo built", timeout=60)
    print("next build:", code, out)
    assert code == 0 and "built" in out
    # one that waits for an answer nobody can type is noticed, one that computes silently is left alone
    why, seen = [], []
    code, out = vm.run("echo 'Sure? [y/N]'; sleep 500", timeout=400, quiet=60, tell=seen.append,
                       stopped=why.append)
    print("stuck:", code, why, seen)
    assert code == 124 and why == ["stuck"] and "Sure?" in "".join(seen)
    code, out = vm.run("timeout 90 sh -c 'while :; do :; done'; echo done", timeout=400, quiet=60)
    print("silent work:", code, out)
    assert code == 0 and "done" in out
    # a server left in the background doesn't keep the AI waiting
    code, out = vm.run("sleep 500 & echo started", timeout=100)
    assert code == 0 and "started" in out
    if vm.network_mode() == "internet":
        code, out = vm.run("curl -sS -m 60 -o /dev/null -w '%{http_code}' https://geo.mirror.pkgbuild.com/")
        print("internet:", code, out)
        assert out.strip().endswith("200"), out
        gw = vm.run("ip route | awk '/default/ {print $3; exit}'")[1].strip()
        code, out = vm.run(f"curl -fsS -m 30 http://{gw}:{host_port}/ ; echo rc=$?")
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
