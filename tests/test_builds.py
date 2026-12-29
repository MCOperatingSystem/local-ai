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

from mcos_local_ai import assistant, builds, machines, packer, pull_requests, vm  # noqa: E402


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
        self.assertEqual((job["target"], job["by"], job["finished"], job["path"]), ("windows", "MCOS AI", True, os.path.join(self.dir, "game")))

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

    def github(self, conclusions):
        """GitHub's computers, made up: what the build of each system came to."""
        self.patch(machines, "links", lambda: [])
        self.patch(pull_requests, "ready", lambda: True)
        self.patch(pull_requests, "push", lambda *a: None)
        self.patch(builds, "commits", lambda *a: pull_requests.Work("me/game", self.dir + "/none", "mcos-ai/build-1", "a" * 40, "main", "", "", None))
        self.sent = []
        self.patch(builds, "with_workflow", lambda work, command, targets=(): self.sent.append((command, targets)) or work)
        self.patch(builds.github_view, "wait_run", lambda *a: (5, "ok" if set(conclusions.values()) == {"success"} else "failed"))
        self.patch(builds.github_view, "read", lambda what: "error: this project has no Android app in it")
        self.patch(builds.github, "api", lambda path, **k: {"private": True, "jobs": [
            {"id": n, "name": t, "conclusion": c} for n, (t, c) in enumerate(conclusions.items())]})

        def download(repo, run, folder):
            for t, c in conclusions.items():
                if c == "success":
                    os.makedirs(f"{folder}/{t}")
                    with open(f"{folder}/{t}/game-{t}.zip", "w") as f:
                        f.write("x")
        self.patch(builds.github_view, "download", download)
        self.patch(os.path, "expanduser", lambda p, was=os.path.expanduser: self.dir + p[1:] if p.startswith("~") else was(p))

    def test_packages_for_everything(self):
        """Nobody chips in: GitHub's computers do it, and what failed is said, not hidden."""
        self.github({"linux": "success", "windows": "success", "mac": "success", "android": "failure"})
        text, bad = self.ai.do_build_project({"path": self.dir + "/game", "target": "Windows, Debian, macOS and Android"})
        self.assertFalse(bad)
        self.assertEqual(self.sent, [("", ["windows", "linux", "mac", "android"])])
        self.assertIn("Made for windows, linux, mac", text)
        self.assertIn(os.path.join("windows", "game-windows.zip"), text)
        self.assertIn("NOT made for android, the build failed:\nerror: this project has no Android app", text)
        self.assertIn(os.path.join("linux", "game-linux.zip"), self.ai.do_build_project({"path": self.dir + "/game", "target": "linux"}))

    def test_nothing_was_made(self):
        self.github({"linux": "failure", "windows": "failure"})
        text, bad = self.ai.do_build_project({"path": self.dir + "/game", "target": "linux,windows"})
        self.assertTrue(bad)
        self.assertEqual(text.count("NOT made for"), 2)

    def test_targets(self):
        for text, want in (("", []), ("linux", ["linux"]), ("all", list(builds.ALL)), ("exe, apk", ["windows", "android"]),
                           ("fedora/debian", ["linux"]), ("amiga", None)):
            self.assertEqual(builds.systems(text), want, text)

    def test_the_workflow_for_packages(self):
        text = builds.packing("mcos-ai/build-1", list(builds.ALL))
        with contextlib.suppress(ImportError):
            import yaml
            jobs = yaml.safe_load(text)["jobs"]
            self.assertEqual({k: j["runs-on"] for k, j in jobs.items()}, builds.PACKED)
            for j in jobs.values():
                for s in j["steps"]:
                    self.assertEqual(subprocess.run(["bash", "-n"], input=s.get("run", ""), text=True, capture_output=True).stderr, "")

    def test_the_packer_finds_what_can_be_started(self):
        """The person's game: a broken Gradle project for Android next to a small Java program that works."""
        self.put("g/core/src/main/java/a/Big.java", "package a; class Big {}")
        self.put("g/src/Game.java", "class Game { public static void main(String[] a) {} }")
        self.put("g/lib/src/b/c/Tool.java", "package b.c;\nclass Tool { static void main(String[] a) {} }")
        self.put("g/settings.gradle", 'rootProject.name = "Dino Runner!"')
        was = os.getcwd()
        self.addCleanup(os.chdir, was)
        os.chdir(self.dir + "/g")
        self.assertEqual(packer.mains(), [
            ("src", "Game", os.path.normpath("src/Game.java")),
            (os.path.normpath("lib/src"), "b.c.Tool", os.path.normpath("lib/src/b/c/Tool.java"))])
        self.assertEqual((packer.title(), packer.version()), ("Dino-Runner", "1.0.0"))
        with self.assertRaisesRegex(packer.No, "no Android app"):
            packer.android("android")

    def test_who_gets_the_tool(self):
        names = [t["name"] for t in self.ai.tools]
        self.assertNotIn("build_project", names)
        self.ai.builds = "network"
        self.assertIn("build_project", [t["name"] for t in self.ai.tools])
        self.handler.work = ["render"]
        self.assertFalse(builds.ready())


if __name__ == "__main__":
    unittest.main()
