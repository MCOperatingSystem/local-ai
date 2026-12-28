# SPDX-License-Identifier: GPL-3.0-or-later
"""What makes the assistant good at programming (coding.py), and its safe computer's rarer moments."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import assistant, catalog, coding, connections, hardware, ollama, picker, ratings, vm  # noqa: E402

GB = hardware.GB
QWEN = "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:Q4_K_M"
SMALL = "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M"
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../data/catalog.json")) as f:
    MODELS = json.load(f)["models"]


def said(text, **more):
    return {"role": "user", "text": text, "files": [], **more}


def pc(vram, ram):
    gpus = [hardware.Gpu("card", vram * GB, "nvidia", True)] if vram else []
    return hardware.Specs(ram_total=ram * GB, ram_available=ram * GB, cpu_name="", cpu_threads=8, gpus=gpus,
                          disk_free=500 * GB)


class About(unittest.TestCase):
    def test_what_is_about_code(self):
        for t in ("compile my project", "make me a small game", "why does this python script crash", "fix the mod",
                  "write a C++ class", "look at my github repo", "there's a bug, debug it"):
            self.assertTrue(coding.about([said(t)]), t)
        for t in ("what's the zip code of Boston", "what's the greenhouse code word?", "hi", "plan my birthday",
                  "what's the dress code", "how many people live in Peru?", "open the mcos store"):
            self.assertFalse(coding.about([said(t)]), t)
        self.assertTrue(coding.about([said("what's wrong?", files=[{"name": "main.rs", "kind": "text", "data": ""}])]))
        # it stays about code while the AI works on it
        self.assertTrue(coding.about([said("x"), {"role": "assistant", "text": "", "calls": [
            {"id": "1", "name": "safe_write", "args": {}}]}] + [said("go on")] * 5))

    def test_an_own_ai_gets_fewer_tools_and_the_rules(self):
        a = assistant.Assistant(lambda r: None)
        a.safe = a.store = True
        a.about_code("x", [said("compile this")], None)
        names = [t["name"] for t in a.tools]
        self.assertIn("safe_edit", names)
        self.assertNotIn("country_facts", names)
        self.assertIn("safe_edit", a.whole("rules"))
        a.about_code("x", [said("compile this and schedule it every day")], None)
        self.assertIn("schedule_task", [t["name"] for t in a.tools])
        a.company = "OpenAI"
        self.assertIn("country_facts", [t["name"] for t in a.tools])
        a.company = ""
        a.about_code("x", [said("hi")], None)
        self.assertIn("country_facts", [t["name"] for t in a.tools])
        self.assertEqual(a.whole("rules").count("programming"), 0)

    def test_memory_and_a_better_ai(self):
        with mock.patch.object(catalog, "load", lambda refresh=True: MODELS), \
                mock.patch.object(coding.remote, "active", lambda: None):
            for specs, model, want in ((pc(16, 32), SMALL, 65536), (pc(8, 64), QWEN, 32768), (pc(0, 8), SMALL, 16384)):
                with mock.patch.object(ratings, "specs", lambda s=specs: s):
                    self.assertEqual(coding.memory(model, 16384), want, (specs.vram / GB, model))
                    self.assertEqual(coding.memory("somebody/thing", 16384), 16384)

            def find(models, specs, use, prefer, ctx, want):
                return picker.rank(models, specs, use, prefer, ctx)
            with mock.patch.object(ratings, "specs", lambda: pc(24, 64)):
                self.assertEqual(coding.better(SMALL, find)[1].model["id"], "qwen3.8-27b")
                self.assertIsNone(coding.better("qwen3.8:27b", find))
                self.assertIsNone(coding.better("their/own", find))


class Edits(unittest.TestCase):
    def test_replace(self):
        text = "def f():\n    if x:\n        return 1  \n    return 2\n"
        self.assertEqual(coding.replace(text, "return 2", "return 3"), text.replace("2", "3"))
        # wrong indentation and spaces at the end
        self.assertEqual(coding.replace(text, "if x:\n    return 1", "if x:\n    y()\n    return 1"),
                         "def f():\n    if x:\n        y()\n        return 1\n    return 2\n")
        self.assertEqual(coding.replace("a\r\n  b\r\nc", "b\nc", "d\ne"), "a\r\n  d\r\n  e\r")
        self.assertEqual(coding.replace("a\nb \nc", "b\nc", ""), "a")
        with self.assertRaisesRegex(ValueError, "2 times"):
            coding.replace("a\na\n", "a", "b")
        with self.assertRaisesRegex(ValueError, "2:     if x:"):
            coding.replace(text, "if x :\n  return 7", "")
        self.assertRaises(ValueError, coding.replace, text, "", "x")

    def test_clip_keeps_errors(self):
        text = "\n".join([f"compiling {i}" for i in range(3000)] + ["main.c:7: error: expected ';'"]
                         + [f"linking {i}" for i in range(3000)])
        out = coding.clip(text, 6000)
        self.assertIn("main.c:7: error", out)
        self.assertLess(len(out), 6200)
        self.assertEqual(coding.clip("short", 6000), "short")


class Steps(unittest.TestCase):
    """A made-up AI and safe computer."""

    def go(self, *answers, run=lambda c, *more: (0, "fine")):
        msgs, saw, answers = [said("compile it")], [], list(answers)

        def stream(conn, model, system, messages, tools, event, cancelled, ctx):
            saw.append(messages[-1]["text"])
            a = answers.pop(0)
            return {"role": "assistant", "text": a if isinstance(a, str) else "",
                    "calls": [] if isinstance(a, str) else [{"id": str(len(saw)), "name": a[0], "args": a[1]}]}
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe = True
        with mock.patch.object(vm, "running", lambda: True), mock.patch.object(vm, "ready", lambda: True), \
                mock.patch.object(vm, "missing_tools", lambda: []), \
                mock.patch.object(vm, "prepare", lambda *a: None), mock.patch.object(vm, "run", run), \
                mock.patch.object(a, "wake"), mock.patch.object(assistant.machines, "there", lambda: False):
            a.ask(connections.LOCAL, "m", "s", msgs, lambda *e: None, ctx=16384, stream=stream)
        self.assertEqual(answers, [])
        return msgs, saw

    def test_goes_on_until_it_builds(self):
        codes = [(1, "main.c:1: error"), (0, "built")]
        msgs, saw = self.go(("safe_computer", {"command": "make"}), "It doesn't build.",
                            ("safe_computer", {"command": "make"}), "It builds now.", run=lambda c, *m: codes.pop(0))
        self.assertIn("the last command failed", saw[2])
        self.assertFalse(any("Note from MCOS AI" in m["text"] for m in msgs))     # not in the chat
        self.assertEqual(msgs[-1]["text"], "It builds now.")

    def test_does_what_it_says_but_not_forever(self):
        _, saw = self.go(*["Now I will compile the program."] * (1 + coding.NUDGES))
        self.assertIn("Do it now", saw[1])
        _, saw = self.go("Let me create the primes.c file with the right code:\n\n", "Done.")
        self.assertIn("Do it now", saw[1])
        self.go("Which compiler do you want? I can also let me pick one?")

    def test_knows_where_its_project_is(self):
        ran = []
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe, a.copied = True, "game"
        with mock.patch.object(a, "start_safe", lambda: None), \
                mock.patch.object(vm, "run", lambda c, *m: (ran.append(c), (1, "no file"))[1]):
            self.assertIn("cd /home/ai/work/game &&", a.do_safe_computer({"command": "make"})[0])
            self.assertNotIn("(This ran", a.do_safe_computer({"command": "cd game \\u0026\\u0026 make"})[0])
        self.assertEqual(ran[1], "cd game && make")

    def test_finds_files_of_the_other_computer(self):
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe = True
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "run", lambda c, *m: (0, "ran " + c)), \
                mock.patch.object(vm, "read_file", lambda *m: "text"):
            self.assertIn("ran ls -la -- /home/ai/work/calc", a.run("list_folder", {"path": "/home/ai/work/calc"})[0])
            self.assertEqual(a.run("read_file", {"path": "/home/ai/work/a.c"}), ("1: text", False))

    def test_changes_what_it_says(self):
        with mock.patch.object(vm, "copy_in"), mock.patch.object(vm, "exists", lambda p: False), \
                mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""):
            put = ("safe_computer_put", {"path": tempfile.mkdtemp()})
            _, saw = self.go(put, "I fixed it.", ("safe_write", {"path": "a.c", "content": "x"}),
                             ("safe_computer", {"command": "make"}), "I fixed it.")
            self.assertIn("none of your tools", saw[2])
            self.go(put, "It's in there now.")

    def test_goes_on_when_it_says_nothing(self):
        msgs, saw = self.go(("safe_computer", {"command": "ls"}), "", "There's nothing in there.")
        self.assertIn("without saying anything", saw[2])
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "tool", "assistant"])

    def test_runs_what_it_changed(self):
        with mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""):
            _, saw = self.go(("safe_write", {"path": "a.c", "content": "x"}), "It works.",
                             ("safe_computer", {"command": "make"}), "It works.")
            self.assertIn("after you last ran it", saw[2])
            self.go(("safe_write", {"path": "notes.md", "content": "x"}), "Written.")

    def test_paths_start_at_home_like_commands(self):
        home = os.path.realpath(os.path.expanduser("~"))
        self.assertEqual(assistant.real("a/b.c"), home + "/a/b.c")
        self.assertEqual(assistant.real("/etc"), "/etc")
        self.assertEqual(assistant.real(""), home)

    def test_a_project_goes_in_once(self):
        a, d = assistant.Assistant(lambda r: "once"), tempfile.mkdtemp()
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "copy_in") as put:
            for there, bad in ((False, False), (True, True)):
                with mock.patch.object(vm, "exists", lambda p, t=there: t):
                    self.assertEqual(a.run("safe_computer_put", {"path": d})[1], bad)
            put.assert_called_once()

    def test_missing_programs_are_installed(self):
        a = assistant.Assistant(lambda r: "once")
        did, missing = [], ["passt"]

        def run(command, *args, **more):
            did.append(command)
            missing.clear()
            return 0, ""
        with mock.patch.object(vm, "missing_tools", lambda: list(missing)), mock.patch.object(vm, "running", lambda: False), \
                mock.patch.object(vm, "install_command", lambda: "apt-get install -y passt"), \
                mock.patch.object(assistant, "run_command", run), mock.patch.object(vm, "start"), \
                mock.patch.object(vm, "prepare", lambda *a: None), mock.patch.object(vm, "run", lambda *a: (0, "ok")):
            self.assertEqual(a.run("safe_computer", {"command": "ls"}), ("exit code 0\nok", False))
        self.assertEqual(did, ["sudo apt-get install -y passt"])

    def test_a_broken_one_is_replaced(self):
        a, starts = assistant.Assistant(lambda r: "once"), []

        def start(**k):
            starts.append(1)
            if len(starts) < 3:
                raise vm.VmHangs("too long")
        with mock.patch.object(vm, "missing_tools", lambda: []), mock.patch.object(vm, "running", lambda: False), \
                mock.patch.object(vm, "start", start), mock.patch.object(vm, "stop"), \
                mock.patch.object(vm, "set_aside") as aside, mock.patch.object(vm, "prepare", lambda *a: None), \
                mock.patch.object(vm, "run", lambda *a: (0, "ok")):
            text, bad = a.run("safe_computer", {"command": "ls"})
        aside.assert_called_once()
        self.assertFalse(bad)
        self.assertIn("fresh one", text)


class Runner(unittest.TestCase):
    def test_too_old(self):
        with mock.patch.object(ollama, "binary", lambda: "/x"), mock.patch.object(ollama, "install") as new, \
                mock.patch.object(ollama, "_start_here"), mock.patch.object(ollama, "up", lambda a: False), \
                mock.patch.object(ollama, "_renewed", []), mock.patch.object(ollama.remote, "active", lambda: None), \
                mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": tempfile.mkdtemp()}):
            self.assertFalse(ollama.renew("out of memory"))
            self.assertTrue(ollama.renew("error loading model: unknown model architecture: 'qwen9'"))
            self.assertFalse(ollama.renew("unknown model architecture"))         # once
            new.assert_called_once()


if __name__ == "__main__":
    unittest.main()
