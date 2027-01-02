# SPDX-License-Identifier: GPL-3.0-or-later
"""What makes the assistant good at programming (coding.py), and its safe computer's rarer moments."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import assistant, catalog, coding, connections, hardware, ollama, osdep, picker, providers, ratings, vm  # noqa: E402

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

    def setUp(self):
        p = mock.patch.object(vm, "possible", lambda: True)
        p.start()
        self.addCleanup(p.stop)

    def go(self, *answers, run=lambda c, *more: (0, "fine"), ask="compile it"):
        msgs, saw, answers, self.before = [said(ask)], [], list(answers), []

        def stream(conn, model, system, messages, tools, event, cancelled, ctx):
            saw.append(messages[-1]["text"])
            self.before.append(messages[-2] if len(messages) > 1 else None)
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

    def test_changed_makefile_is_run_too(self):
        """A small AI changed only the Makefile and said that the test passes. It never ran it."""
        with mock.patch.object(vm, "read_file", lambda *a: "cc a.c"), mock.patch.object(vm, "write_file", lambda *a: (0, "")), \
                mock.patch.object(vm, "mistakes", lambda p: ""), mock.patch.object(assistant.Assistant, "bring", lambda *a: ""):
            _, saw = self.go(("safe_edit", {"path": "/home/ai/work/calc/Makefile", "old": "cc", "new": "cc -Wall"}), "I built it and it passes.",
                             ("safe_computer", {"command": "make"}), "It builds now.")
        self.assertIn("after you last ran it", saw[2])

    def test_two_things_in_turns_are_getting_nowhere_too(self):
        with self.assertRaisesRegex(assistant.providers.ProviderError, "without getting any further"):
            self.go(*[("safe_computer", {"command": c}) for _ in range(9) for c in ("one", "two")])

    def test_does_what_it_says_but_not_forever(self):
        _, saw = self.go(*["Now I will compile the program."] * (1 + coding.NUDGES))
        self.assertIn("Do it now", saw[1])
        _, saw = self.go("Let me create the primes.c file with the right code:\n\n", "Done.")
        self.assertIn("Do it now", saw[1])
        self.go("Which compiler do you want? I can also let me pick one?")

    def test_knows_where_its_project_is(self):
        ran = []
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe, a.at_work = True, "game"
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
            self.assertTrue(a.run("list_folder", {"path": "/not/there"})[1])
            self.assertIn("ran cd /home/ai/work/calc && make", a.run("run_command", {
                "command": "cd /home/ai/work/calc && make", "why": "x"})[0])

    def test_a_game_nobody_played(self):
        """The coder's game compiled, and its first jump never ended."""
        write = ("safe_write", {"path": "src/Game.java", "content": "import javax.swing.*;\npublic class Game {}"})
        build = ("safe_computer", {"command": "cd src && javac Game.java && ls -l Game.class"})
        test = ("safe_computer", {"command": "javac GameTest.java && java GameTest"})
        with mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""), mock.patch.object(vm, "exists", lambda p: True):
            _, saw = self.go(write, build, "It's ready.", ("safe_computer", {"command": "javac GameTest.java"}), "It's ready.", test, "It's ready.")
            self.assertIn("only know that it builds", saw[3])
            self.assertIn("only know that it builds", saw[5], "compiling a test isn't running it")
            self.go(write, test, "It's ready.")
            self.go(("safe_write", {**write[1], "content": "class Game {}"}), build, "It's ready.")      # (no window)
        for command, tried in (("python3 test_game.py", True), ("./gradlew test", True), ("test -f latest.jar", False), ("ls GameTest.java", False),
                               ("cd testing-repo && java Game", False), ("python3 -m pytest", True)):
            chat = [said("a game"), {"role": "assistant", "text": "", "calls": [{"id": "1", "name": write[0], "args": write[1]}, {"id": "2", "name": "safe_computer", "args": {"command": command}}]},
                    {"role": "tool", "id": "1", "text": ""}, {"role": "tool", "id": "2", "text": ""}]
            self.assertEqual(coding.untried(chat), not tried, command)

    def test_gives_up_without_trying(self):
        """Asked for the game, a small AI explained why it can't be made, and asked whether a clicker would do."""
        no = "I can't create a full game like that.\n\nWould you like a simple clicker instead?"
        msgs, saw = self.go(no, ("safe_computer", {"command": "make"}), "It's made.", ask="make a game in java")
        self.assertIn("you didn't try", saw[1])
        self.go(no, no, no, ask="make a game in java")       # (but not forever)
        self.go(no, ask="how does this java code work?")

    def test_says_so_when_it_will_not_test(self):
        """A real one was told four times to try its game, and answered four times that it's ready."""
        write = ("safe_write", {"path": "Game.java", "content": "import javax.swing.*;"})
        with mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""), mock.patch.object(vm, "exists", lambda p: True):
            msgs, _ = self.go(write, ("safe_computer", {"command": "javac Game.java"}), *["It's ready!"] * (1 + coding.NUDGES))
        self.assertTrue(msgs[-1]["text"].endswith(coding.NOBODY))
        self.assertEqual(sum(coding.NOBODY in m["text"] for m in msgs), 1)

    def test_makes_a_package(self):
        a, ran = assistant.Assistant(lambda r: None, auto=True), []
        a.safe = True

        def run(c, *more):
            ran.append(c)
            return 0, "Made: dino-1.0.0-1-x86_64.pkg.tar.zst, dino.jar"
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "run", run), \
                mock.patch.object(vm, "exists", lambda p: "gone" not in p), mock.patch.object(assistant.finished, "made", lambda n: {}):
            text = a.do_make_package({"path": "~/work/dino", "name": "Dino; rm x"})
            self.assertIn("path /home/ai/work/dino/made/dino-1.0.0-1-x86_64.pkg.tar.zst and a new folder", text)
            self.assertIn("MCOS_NAME=Dino-rm-x python3 -c", ran[-1])
            self.assertTrue(a.do_make_package({"path": "gone"})[1])
            self.assertTrue(a.do_make_package({"path": "/etc"})[1])
            with mock.patch.object(assistant.finished, "made", lambda n: {"/x.zst": "it crashed"}):
                self.assertTrue(a.do_make_package({"path": "dino"})[1])

    def test_writes_its_own_pkgbuild(self):
        a = assistant.Assistant(lambda req: "once")
        with mock.patch.object(a, "start_safe", return_value=None), mock.patch.object(a, "bring", return_value=""), \
                mock.patch.object(a, "put_safe", return_value="Saved"):
            self.assertIn("make_package", a.do_safe_write({"path": "dino/PKGBUILD", "content": "x"}))
            self.assertEqual(a.do_safe_write({"path": "dino/Main.java", "content": "x"}), "Saved")

    def test_hints(self):
        self.assertIn("xvfb-run", coding.hints("java.awt.HeadlessException"))
        self.assertIn("make_package", coding.hints("==> ERROR: Integrity checks are missing for: source"))
        self.assertEqual(coding.hints("fine"), "")

    def test_lost_fractions(self):
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe = True
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "run", lambda c, *m: (0, "A.java:2: warning: [lossy-conversions] x")):
            self.assertIn("Make the variable a double", a.do_safe_computer({"command": "make"})[0])

    def test_code_in_a_message(self):
        """A small AI wrote the right code and "Let me run it" four times, and never called a tool."""
        chat = [said("Fix calc"), {"role": "assistant", "text": "", "calls": [{"id": "1", "name": "safe_read", "args": {"path": "calc/calc.c"}}]},
                {"role": "tool", "id": "1", "name": "safe_read", "text": "…"}]

        def told(text):
            return coding.unfinished([*chat, {"role": "assistant", "text": text, "calls": []}])
        run = "```bash\ncd calc && make test\n```\n\nLet me execute this command."
        self.assertIn("safe_computer now, with command: cd calc && make test", told(run))
        self.assertIn("safe_edit now, for example with path calc/calc.c", told("```c\nreturn a + b;\n```\n" + run))
        self.assertIn("only said what", told("Let me run it."))

    def test_which_of_the_places(self):
        """A small AI sent the same edit six times, because it wasn't told what would be the right one."""
        text = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a + b\n"
        with self.assertRaises(ValueError) as e:
            coding.replace(text, "    return a + b\n", "    return a * b\n")
        self.assertIn("in line 6, old is:\ndef mul(a, b):\n    return a + b", str(e.exception))
        self.assertIn("in line 2, old is:\ndef add(a, b):\n    return a + b", str(e.exception))
        self.assertIn("def mul(a, b):\n    return a * b", coding.replace(text, "def mul(a, b):\n    return a + b", "def mul(a, b):\n    return a * b"))
        with self.assertRaises(ValueError):
            coding.replace("x\nx\nx\n", "x", "y")

    def test_two_computers_in_one_command(self):
        """A coder copied from the safe computer to the person's folders with cp for half an hour."""
        a, home, ran = assistant.Assistant(lambda r: "once", auto=True), os.path.expanduser("~"), []
        a.safe = True
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "exists", lambda p: True), \
                mock.patch.object(vm, "run", lambda c, *m: ran.append(c) or (0, "")):
            text, bad = a.run("run_command", {"command": f"cp -r /home/ai/work/game/out {home}/game/released && ls", "why": "x"})
            self.assertTrue(bad)
            self.assertIn("safe_computer_copy", text)
            self.assertEqual(ran, [])
            for fine in ("cp -r /home/ai/work/game/out /home/ai/work/x", "cd /home/ai/work && ls ~/not-there-at-all"):
                self.assertIn("ran in the safe computer", a.run("run_command", {"command": fine, "why": "x"})[0])
            self.assertEqual(len(ran), 2)

    def test_reads_on(self):
        """"Read on with line 324", and the AI asked read_file for page 324: it got the start again, twelve times."""
        a = assistant.Assistant(lambda r: "once", auto=True)
        a.safe, a.output = True, 200
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "exists", lambda p: True), \
                mock.patch.object(vm, "read_file", lambda p: "\n".join(f"line {n}" for n in range(1, 101))):
            def first(**more):
                return a.run("read_file", {"path": "/home/ai/work/a.txt", **more})[0].split(":")[0]
            self.assertEqual([first(), first(page=1), first(page=70), first(page=900)], ["1", "1", "70", "100"])
            end = a.run("read_file", {"path": "/home/ai/work/a.txt"})[0].split("line ")[-1].strip(")")
            self.assertEqual(first(page=2), end, "page 2 starts where the first one ended")

    def test_agents_install_nothing_on_the_persons_computer(self):
        a = assistant.Assistant(lambda r: "once", auto=True, full=True)
        a.safe = a.coding = True
        a.person = lambda: [said("make a game")]
        text, bad = a.run("run_command", {"command": "sudo pacman -S --noconfirm --needed gradle", "why": "x"})
        self.assertTrue(bad)
        self.assertIn("safe_computer", text)

    def test_brings_the_project_along(self):
        d = tempfile.mkdtemp()
        os.mkdir(d + "/calc")
        a = assistant.Assistant(lambda r: "once", auto=True)
        a.safe, a.messages, there = True, [said(f"My project in {d}/calc doesn't compile.")], []
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "exists", lambda p: p in there), \
                mock.patch.object(vm, "copy_in", lambda p: there.append(os.path.basename(p))), \
                mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""), \
                mock.patch.object(vm, "run", lambda c, *m: (0, "")):
            a.run("safe_computer", {"command": "mkdir /home/ai/work/other"})
            self.assertEqual(there, [])
            self.assertIn("is now /home/ai/work/calc", a.run("safe_write", {"path": "calc/a.c", "content": "x"})[0])
            self.assertNotIn("is now", a.run("safe_computer", {"command": "cd /home/ai/work/calc && make"})[0])
        self.assertEqual(there, ["calc"])

    def test_looks_whether_it_is_there(self):
        d = tempfile.mkdtemp()
        chat = [said(f"Fix {d}, then copy it to {d}/new."), {"role": "assistant", "text": f"I copied it to `{d}/new`.", "calls": []}]
        self.assertIn(f"nothing at {d}/new.", coding.unfinished(chat))
        self.assertIn(f"nothing at {d}/new.", coding.unfinished([chat[0], {**chat[1], "text": "It's done."}]))
        self.assertIsNone(coding.unfinished([said(f"What was in {d}/new?"), {**chat[1], "text": "I don't know."}]))
        os.mkdir(d + "/new")
        self.assertIsNone(coding.unfinished(chat))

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

    def test_its_announcement_is_not_shown_to_it_again(self):
        """Seeing it, a small AI said the same again until it was given up on."""
        later = "Let me fix both and build again:\n\n"
        msgs, saw = self.go(("safe_computer", {"command": "one"}), later, later,
                            ("safe_computer", {"command": "two"}), later, later,
                            ("safe_computer", {"command": "three"}), "Done.")
        self.assertIn("Let me fix both", saw[2])
        self.assertEqual(self.before[2]["role"], "tool")       # what stands before the note
        self.assertEqual(self.before[3]["role"], "tool")
        self.assertEqual(msgs[-1]["text"], "Done.")            # each step may need its own push

    def test_a_lost_tool_call_is_written_again(self):
        """Ollama leaves out a call it can't read, without a word. It shows in how much the AI wrote."""
        class Answer(list):
            def __enter__(self): return self
            def __exit__(self, *a): pass

        def answer(text, tokens, tools=True):
            lines = [json.dumps({"message": {"content": text}}).encode(),
                     json.dumps({"done": True, "eval_count": tokens}).encode()]
            with mock.patch.object(ollama, "request", lambda *a, **k: Answer(lines)), \
                    mock.patch.object(providers.ratings, "note"):
                return providers._ollama_answer({"model": "m", **({"tools": [1]} if tools else {})}, [],
                                                lambda *a: None, lambda: False)[0]
        said = "I'll change the Makefile and run the test:\n\n"
        self.assertTrue(answer(said, 90)["broken"])
        self.assertTrue(answer("", 40)["broken"])
        for text, tokens, tools in ((said, 12, True), (said, 90, False), ("好的，我来修改文件。" * 9, 100, True), ("", 3, True)):
            self.assertNotIn("broken", answer(text, tokens, tools))
        long = [json.dumps({"message": {"content": said}, "done": True, "done_reason": "length", "eval_count": 5000}).encode()]
        with mock.patch.object(ollama, "request", lambda *a, **k: Answer(long)):       # it never stopped in the call
            msg, thought = providers._ollama_answer({"model": "m", "tools": [1]}, [], lambda *a: None, lambda: False)
        self.assertEqual((msg["text"], msg["broken"], thought), (said, True, False))
        tools = [{"name": "x", "description": "", "parameters": {}}]
        for model, most in (("hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M", 5461), ("something", None)):
            self.assertEqual(providers._ollama_body(model, "s", [], tools, 16384)["options"].get("num_predict"), most)
        a, saw, turns = assistant.Assistant(lambda r: None, auto=True), [], [
            {"role": "assistant", "text": "Here it comes", "calls": [], "broken": True},
            {"role": "assistant", "text": "Done", "calls": []}]

        def stream(conn, model, system, messages, *more):
            saw.append(messages[-1]["text"])
            return turns.pop(0)
        msgs = [{"role": "user", "text": "Hello", "files": []}]
        with mock.patch.object(a, "wake"):
            a.ask(connections.LOCAL, "m", "s", msgs, lambda *e: None, ctx=16384, stream=stream)
        self.assertIn("couldn't be read", saw[1])
        self.assertIn("Here it comes", saw[1])
        self.assertEqual([m["text"] for m in msgs], ["Hello", "Here it comes", "Done"])
        self.assertNotIn("broken", msgs[1])

    def test_runs_what_it_changed(self):
        with mock.patch.object(vm, "write_file", lambda *a: (0, "")), mock.patch.object(vm, "mistakes", lambda p: ""):
            _, saw = self.go(("safe_write", {"path": "a.c", "content": "x"}), "It works.",
                             ("safe_computer", {"command": "make"}), "It works.")
            self.assertIn("after you last ran it", saw[2])
            self.go(("safe_write", {"path": "notes.md", "content": "x"}), "Written.")

    def test_paths_start_at_home_like_commands(self):
        home = os.path.realpath(os.path.expanduser("~"))
        self.assertEqual(assistant.real("a/b.c"), os.path.join(home, "a", "b.c"))
        self.assertEqual(assistant.real("/etc"), os.path.realpath(os.path.join(home, "/etc")))
        self.assertEqual(assistant.real(""), home)

    def test_a_project_goes_in_once(self):
        a, d = assistant.Assistant(lambda r: "once"), tempfile.mkdtemp()
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "copy_in") as put:
            for there, bad in ((False, False), (True, True)):
                with mock.patch.object(vm, "exists", lambda p, t=there: t):
                    self.assertEqual(a.run("safe_computer_put", {"path": d})[1], bad)
            put.assert_called_once()

    @unittest.skipUnless(osdep.LINUX, "Windows and Mac get them in vm.install_tools")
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
