#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A real small model works on GitHub from its real safe computer: it fixes an issue with a pull request, and then a
failed check of that pull request. GitHub is made up, git is real. Run by CI, needs internet and KVM."""

import base64
import os
import subprocess
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_github  # noqa: E402

from mcos_local_ai import assistant, connections, github, ollama, overseers, vm  # noqa: E402

real = types.SimpleNamespace(work=vm.WORK, ssh=vm.ssh_cmd, running=vm.running, start=assistant.Assistant.start_safe)
MODEL = "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M"
TEST = ("from calc import add, mul\n\nassert add(2, 3) == 5\nassert mul(4, 5) == 20\n{}print('all tests passed')\n")
LOG = """2026-12-01T10:00:02.0000000Z ##[group]Run python3 test.py
2026-12-01T10:00:03.0000000Z Traceback (most recent call last):
2026-12-01T10:00:03.0000000Z   File "test.py", line 5, in <module>
2026-12-01T10:00:03.0000000Z     assert mul(4, 0) == 0
2026-12-01T10:00:03.0000000Z ZeroDivisionError: division by zero
2026-12-01T10:00:04.0000000Z ##[error]Process completed with exit code 1.
"""


class GitHub(test_github.Base):
    def runTest(self):
        pass

    def setUp(self):
        super().setUp()
        # the real safe computer again
        vm.WORK, vm.ssh_cmd, vm.running, assistant.Assistant.start_safe = real.work, real.ssh, real.running, real.start
        overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own

    def api(self, path, **more):
        """Its files are the real ones."""
        bare, _, query = path.partition("?")
        if bare.startswith("/repos/anna/game/contents") and more.get("method", "GET") == "GET":
            name, ref = bare.removeprefix("/repos/anna/game/contents").strip("/"), query.partition("ref=")[2] or "main"
            try:
                if name:
                    return {"content": base64.b64encode(self.git("-C", self.origin, "show", f"{ref}:{name}").encode()).decode()}
                return [{"name": n, "type": "file"} for n in self.git("-C", self.origin, "ls-tree", "--name-only", ref).split()]
            except subprocess.CalledProcessError:
                raise github.GitHubError("GitHub has nothing there") from None
        if bare == "/repos/anna/game/readme":
            raise github.GitHubError("GitHub has nothing there")
        if bare == "/repos/anna/game/pulls/7/files":
            return [{"filename": "calc.py", "status": "modified", "additions": 4, "deletions": 0, "patch":
                     "@@ -1,2 +1,6 @@\n def add(a, b):\n     return a + b\n+\n+\n+def mul(a, b):\n+    return a / (1 / b)"}]
        return super().api(path, **more)

    def put(self, **files):
        for name, text in files.items():
            self.commit(self.first, f"{name}.py", text)
        self.git("-C", self.first, "push", "-qf", self.origin, "HEAD:main")

    def ask(self, text):
        a = assistant.Assistant(lambda req: "once", auto=True)
        msgs, began = [{"role": "user", "text": text, "files": []}], time.monotonic()

        def show(kind, data):
            if kind == "call":
                print("  ->", data["name"], str(data["args"])[:300].replace("\n", "\\n"), flush=True)
            elif kind == "result":
                print("  <-", data["text"][-300:].replace("\n", "\\n"), flush=True)
        print("\n>", text, flush=True)
        a.ask(connections.LOCAL, MODEL, assistant.system_prompt(False), msgs, show, ctx=16384)
        print(f"  {time.monotonic() - began:.0f} s: {msgs[-1]['text'][:500]}", flush=True)

    def works(self, branch, test):
        """Whether what's on GitHub now passes the test."""
        to = os.path.join(self.home, f"check-{time.time()}")
        try:
            self.git("clone", "-q", "-b", branch, self.origin, to)
        except subprocess.CalledProcessError:
            return False
        with open(os.path.join(to, "test.py"), "w") as f:
            f.write(test)
        r = subprocess.run([sys.executable, "test.py"], cwd=to, capture_output=True, text=True, timeout=30)
        print("  the test on GitHub:", r.returncode, r.stdout, r.stderr[-300:], flush=True)
        return r.returncode == 0

    def an_issue(self):
        self.put(calc="def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a + b\n", test=TEST.format(""))
        self.answers["/repos/anna/game/issues/3"] = {
            "number": 3, "title": "mul() adds instead of multiplying", "state": "open", "created_at": "2026-12-01",
            "body": "mul(4, 5) gives 9, it should be 20. test.py shows it.", "comments": 0, "user": {"login": "ben"}}
        self.ask("Work on this issue and open a pull request that fixes it: https://github.com/anna/game/issues/3")
        made = next((b for m, p, b in self.posts if p.endswith("/pulls")), None)
        return bool(made) and self.works(made["head"], TEST.format(""))

    def a_failed_check(self):
        self.put(calc="def add(a, b):\n    return a + b\n", test=TEST.format("assert mul(4, 0) == 0\n"))
        self.git("-C", self.first, "checkout", "-qB", "better")
        self.commit(self.first, "calc.py", "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a / (1 / b)\n")
        self.git("-C", self.first, "push", "-qf", self.origin, "better:refs/heads/mcos-ai/better", "better:refs/pull/7/head")
        self.checks = [self.check()]
        self.answers["/repos/anna/game/actions/jobs/5/logs"] = LOG
        self.ask("The checks of this pull request fail. Find out why, fix it and send the fix to the same pull request. "
                 "The checks there take hours, so don't wait for them: https://github.com/anna/game/pull/7")
        return self.works("mcos-ai/better", TEST.format("assert mul(4, 0) == 0\n"))


failed = []
try:
    first = GitHub()
    first.setUp()
    ollama.start(print)
    assert ollama.pull(MODEL), "pull failed"
    for name in ("an_issue", "a_failed_check"):
        for _ in range(2):              # (it's a very small model)
            first.posts, first.answers = [], {}
            try:
                if vm.running():
                    vm.run("rm -rf ~/work/*")
                if getattr(first, name)():
                    break
            except Exception as e:  # noqa: BLE001
                print("  failed:", repr(e), flush=True)
            first.git("-C", first.first, "checkout", "-q", "main")
        else:
            failed.append(name)
    print("\ndidn't work:", failed or "none")
    assert not failed
finally:
    vm.stop()
