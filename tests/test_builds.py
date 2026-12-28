# SPDX-License-Identifier: GPL-3.0-or-later
"""Compiling on the network's computers: what the AI's tool asks Server Link for and what it tells the AI,
with a stand-in for Server Link, and the commit that goes to GitHub's Macs. (Real builds are tested in
Server Link: tests/e2e_kinds.py.)"""

import contextlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from mcos_local_ai import assistant, builds, machines, pull_requests, vm  # noqa: E402


class ServerLink(http.server.BaseHTTPRequestHandler):
    work, asked, error, out, targets = ["build"], [], "", "", {"linux": {}, "windows": {}}

    def do_GET(self):
        if self.path == "/places":
            return self.answer({"places": [{"device": "x", "name": "Big PC", "work": self.work}]})
        self.job(["working", "failed" if self.error else "done"][min(1, len(self.asked) - 2)])

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.asked.append((self.path, d, sorted(os.listdir(d["path"])) if d.get("path") else None))
        if self.path == "/work/look":
            return self.answer({"targets": self.targets, "command": "make", "target": d["target"] or "linux", "cannot": ""})
        self.job("working")

    def job(self, state):
        if self.command == "GET":
            self.asked.append(("poll", {}, None))
        self.answer({"id": "abc", "name": "game", "state": state, "error": self.error, "out": self.out, "log": os.path.join(self.out, "build log.txt"),
                     "note": "", "started": 1, "ended": 9, "warnings": None, "helpers": [{"name": "Big PC", "note": "Building", "count": 1, "gone": False}]})

    def answer(self, d):
        raw = json.dumps(d).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (ServerLink,), {"asked": [], "out": self.dir + "/out"}))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.link = machines.Link({"host": f"127.0.0.1:{self.server.server_address[1]}", "token": "t"})
        self.patch(machines, "links", lambda: [self.link])
        os.makedirs(self.dir + "/out")
        self.put("out/game.jar", "jar")
        self.put("out/build log.txt", "a\nMain.java:3: error: ';' expected\nb\n")
        self.put("game/Makefile", "x")
        self.ai = assistant.Assistant(lambda r: "once")
        self.ai.safe = False

    def patch(self, *args, **kwargs):
        p = mock.patch.object(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def put(self, name, text):
        os.makedirs(os.path.dirname(os.path.join(self.dir, name)), exist_ok=True)
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    @property
    def handler(self):
        return self.server.RequestHandlerClass

    def test_a_project_of_the_person(self):
        said = self.ai.do_build_project({"path": self.dir + "/game", "target": "windows"})
        self.assertIn("game.jar (3 bytes)", said)
        self.assertIn("on Big PC", said)
        self.assertNotIn("build log", said)
        path, job, _ = next(x for x in self.handler.asked if x[0] == "/work")
        self.assertEqual((job["target"], job["by"], job["finished"], job["path"]), ("windows", "MCOS AI", True, self.dir + "/game"))

    def test_errors_come_back(self):
        self.handler.error = "Main.java:3: error: ';' expected"
        said, bad = self.ai.do_build_project({"path": self.dir + "/game"})
        self.assertTrue(bad)
        self.assertIn("Main.java:3: error", said)

    def test_from_the_safe_computer(self):
        """A copy from this moment is sent (others may go on changing it), and the files go back in there."""
        self.ai.safe, back = True, []
        self.patch(self.ai, "start_safe", lambda: None)
        self.patch(vm, "copy_out", lambda dest, path, skip=(): (os.makedirs(dest), open(dest + "/copied", "w").close()))
        self.patch(vm, "run", lambda *a, **k: (0, ""))
        self.patch(vm, "copy_in", lambda path, skip=(), into=".": back.append((os.path.basename(path), into, sorted(os.listdir(path)))))
        said = self.ai.do_build_project({"path": "/home/ai/work/game", "target": "windows"})
        self.assertIn("/home/ai/work/built/game-windows", said)
        self.assertEqual(back[0][:2], ("game-windows", "built"))
        jobs = [x for x in self.handler.asked if x[0] == "/work"]
        self.assertEqual((jobs[0][2], jobs[0][1]["finished"]), (["copied"], False))
        self.ai.do_build_project({"path": "/home/ai/work/game", "target": "windows"})
        jobs = [x for x in self.handler.asked if x[0] == "/work"]
        self.assertEqual(jobs[0][1]["keep"], jobs[1][1]["keep"])       # (only what changed is compiled)
        self.assertNotEqual(jobs[0][1]["path"], jobs[1][1]["path"])

    def test_stopping(self):
        self.ai.cancelled = lambda: True
        self.assertEqual(self.ai.do_build_project({"path": self.dir + "/game"}), ("The build was stopped.", True))
        self.assertEqual(self.handler.asked[-1][0], "/work/abc/stop")

    def test_a_mac_first_then_github(self):
        self.handler.targets = {"ios": {}}
        with mock.patch.object(pull_requests, "ready", return_value=False):
            said, bad = self.ai.do_build_project({"path": self.dir + "/game", "target": "ios"})
        self.assertIn("Only a Mac can build this", said)
        self.assertNotIn("/work", [x[0] for x in self.handler.asked])
        self.handler.work = ["mac"]
        self.assertIn("game.jar", self.ai.do_build_project({"path": self.dir + "/game", "target": "ios"}))

    def test_the_commit_for_github(self):
        def git(*args):
            return subprocess.run(["git", "-C", self.dir + "/repo", "-c", "user.name=x", "-c", "user.email=x@example.org", *args], check=True,
                                  capture_output=True, text=True).stdout.strip()
        self.put("repo/.github/workflows/release.yml", "on: push")
        self.put("repo/main.swift", "print(1)")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "x")
        work = pull_requests.Work("me/app", self.dir + "/repo/.git", "mcos-ai/build-1", git("rev-parse", "HEAD"), "main", "", "", None)
        new = builds.with_workflow(work, "swift build\nls")
        self.assertEqual(git("ls-tree", "-r", "--name-only", new.commit).split(), [".github/workflows/mcos-ai-build.yml", "main.swift"])
        self.assertEqual(git("rev-parse", new.commit + "^"), work.commit)
        text = git("show", new.commit + ":.github/workflows/mcos-ai-build.yml")
        with contextlib.suppress(ImportError):
            import yaml
            steps = yaml.safe_load(text)["jobs"]["build"]["steps"]
            self.assertTrue(steps[1]["run"].endswith("swift build\nls\n"))
            for s in steps[1:3]:
                self.assertEqual(subprocess.run(["bash", "-n"], input=s["run"], text=True, capture_output=True).stderr, "")
            compile(steps[2]["run"].split("END_OF_COLLECT'\n")[1].split("END_OF_COLLECT")[0], "collect", "exec")

    def test_who_gets_the_tool(self):
        names = [t["name"] for t in self.ai.tools]
        self.assertNotIn("build_project", names)
        self.ai.builds = "network"
        self.assertIn("build_project", [t["name"] for t in self.ai.tools])
        self.handler.work = ["render"]
        self.assertFalse(builds.ready())


if __name__ == "__main__":
    unittest.main()
