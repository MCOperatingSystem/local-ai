# SPDX-License-Identifier: GPL-3.0-or-later
"""A manager and its agents (crew.py, strengths.py): who gets which work, that hundreds can share one task, and that
nobody overwrites another one's file. The AIs are made up."""

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_assistant import they_say
from test_team import GPT, NAS, say, use

from mcos_local_ai import assistant, catalog, chats, connections, crew, fit, guard, hardware, ollama, osdep, overseers, providers, remote
from mcos_local_ai import coding, finished, strengths, team, vm

GROK = {"id": "grok", "kind": "xai", "name": "xAI Grok", "key": "k", "models": [{"id": "grok-5", "name": "Grok 5"}]}
CHATGPT = {**GPT, "models": [{"id": "gpt-9", "name": "GPT 9"}, {"id": "gpt-9-mini", "name": "GPT 9 mini"}]}
GEMMA, QWEN = "hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:Q4_K_M", "qwen3.8:27b"
GB = hardware.GB
LIST = [m for m in json.load(open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")))["models"]]


class Crew(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.chat, self.events, self.used, self.asked = chats.new("s"), [], [], []
        self.stopped, self.now, self.top, self.lock = False, 0, 0, threading.Lock()
        self.saved, self.local = [GROK, CHATGPT], [(GEMMA, "Gemma 4 26B", 16384), (QWEN, "Qwen3.8 27B", 16384)]
        self.there = [{"name": "qwen3.6:35b", "size": 9}, {"name": "qwen3-vl:8b-instruct", "size": 9}]
        self.checks = they_say(self)
        for p in (mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": self.home + "/own", "XDG_CONFIG_HOME": self.home + "/config"}),
                  mock.patch.object(connections, "saved", lambda: self.saved),
                  mock.patch.object(connections, "local_models", lambda: self.local),
                  mock.patch.object(catalog, "load", lambda refresh=True: LIST),
                  mock.patch.object(remote, "computers", lambda: self.pcs),
                  mock.patch.object(assistant.Assistant, "wake", lambda *a: None),
                  mock.patch.object(ollama, "call", lambda *a, **k: {"models": self.there}),
                  mock.patch.object(guard, "small_ai", lambda *a, **k: {"secrets": []}),
                  mock.patch.object(guard, "_keyring", lambda *a: ""),
                  mock.patch.object(ollama, "binary", lambda: "/x"),
                  mock.patch.object(ollama, "start_crew", self.started),
                  mock.patch.object(crew.Crew, "fits", lambda s: (self.slots, 16384)),
                  mock.patch.object(providers, "stream", self.stream)):
            p.start()
            self.addCleanup(p.stop)
        self.pcs, self.slots, self.crews = [], 4, []
        remote.switch(False)

    def started(self, n):
        self.crews.append(n)

    def stream(self, conn, model, system, messages, tools, event, cancelled, ctx=None):
        with self.lock:
            self.now += 1
            self.top = max(self.top, self.now)
        try:
            text = "\n".join(m["text"] for m in messages if m["role"] == "user")
            me = re.search(r'You\'re the agent "(.+?)"', system)
            me = me[1] if me else "boss"
            with self.lock:
                self.used.append((me, model, ollama.api(), ctx, text, [t["name"] for t in tools]))
            return self.act(me, messages, text)
        finally:
            with self.lock:
                self.now -= 1

    def act(self, me, messages, text):
        """The usual agents: the first one shares out self.parts, the others say what they did."""
        if me == "boss":
            return self.boss.pop(0)
        lead = re.search(r"You lead a group of (\d+) agents", text)
        if lead and self.parts and messages[-1]["role"] == "user" and int(lead[1]) not in range(3, 11):
            return use("share_out", shared="Folder ~/game", parts=self.parts)
        if "Check the result" in text:
            return say("OK")
        return say(f"{me} is ready")

    boss, parts = (), ()

    def talk(self, text="Make a game", auto=True, model=GEMMA, conn=connections.LOCAL):
        def approve(req):
            self.asked.append(req)
            return "once"
        lead = assistant.Assistant(approve, auto=auto, cancelled=lambda: self.stopped)
        lead.guard = guard.Guard(self.chat)
        self.chat["messages"].append({"role": "user", "text": text, "files": []})
        self.crew = c = crew.Crew(lead, conn, model, self.chat, lambda name: assistant.Assistant(approve, auto=auto),
                                  lambda *e: self.events.append(e), lambda: self.stopped)
        try:
            lead.ask(conn, model, "s" + c.about(c.lead), self.chat["messages"], lambda *e: None, 16384, c.stream(c.lead))
        finally:
            c.close()
        return self.chat["messages"][-1]["text"]

    def notes(self, what):
        return [e[1][2] for e in self.events if e[0] == "crew" and e[1][1] == what]

    def models(self):
        return {me: model for me, model, *_ in self.used}

    def test_everyone_gets_what_it_is_good_at(self):
        self.boss = [use("agents_start", kind="code", task="The game"), use("agents_start", kind="writing", task="Texts"),
                     use("agents_start", kind="dark", task="The nasty villain's lines"), use("team_wait"),
                     say("It's made")]
        # (it says it's done although two are still working: it gets their results first)
        self.boss += [say("Really made")] * 3
        self.talk()
        self.assertEqual({k: v for k, v in self.models().items() if k != "boss"},
                         {"Coder 1": QWEN, "Writer 1": GEMMA, "Writer 2": "grok-5"})
        got = json.dumps(self.chat["messages"])
        for name in ("Coder 1", "Writer 1", "Writer 2"):
            self.assertIn(f"{name} is ready", got)
        self.assertEqual(len(self.checks), 1, "only what goes to Grok is checked")
        self.assertIn("at xAI", self.checks[0])
        tools = next(u[5] for u in self.used if u[0] == "boss")
        self.assertIn("agents_start", tools)
        self.assertNotIn("write_file", tools)
        self.assertIn("write_file", next(u[5] for u in self.used if u[0] == "Coder 1"))

    def test_without_a_good_own_one_a_company_does_it(self):
        self.local = [("hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M", "Gemma 4 E4B", 16384)]
        self.boss = [use("agents_start", kind="code", task="The game", count=40), say("ok"), say("ok")]
        self.talk(model=self.local[0][0])
        coders = {k: v for k, v in self.models().items() if k != "boss"}
        self.assertEqual(set(coders.values()), {"gpt-9"})
        self.assertLessEqual(len(self.crew.members) - 1, crew.ONLINE)
        self.assertLessEqual(self.top, crew.AT_ONCE)
        # unless they don't want that
        self.chat, self.used = {**chats.new("s"), "without": ["gpt", "grok"]}, []
        self.boss = [use("agents_start", kind="code", task="The game"), say("ok"), say("ok")]
        self.talk(model=self.local[0][0])
        self.assertEqual(self.models()["Coder 1"], self.local[0][0])

    def test_a_named_ai(self):
        self.boss = [use("agents_start", kind="code", task="The game", ai="grok"),
                     use("agents_start", kind="code", task="The game", ai="Clippy"), say("ok"), say("ok"), say("ok")]
        self.talk("Make a game, Grok does the code")
        self.assertEqual((self.models()["Coder 1"], self.models()["Coder 2"]), ("grok-5", QWEN))
        self.assertIn("no AI called Clippy", json.dumps(self.chat["messages"]))

    def test_the_manager_does_not_pick_a_worse_one(self):
        for text, model in (("Make a game", QWEN), ("Have Gemma make a game", GEMMA)):
            self.chat, self.used = chats.new("s"), []
            self.boss = [use("agents_start", kind="code", task="The game", ai="Gemma"), say("ok"), say("ok")]
            self.talk(text)
            self.assertEqual(self.models()["Coder 1"], model)

    def test_the_folder_gets_to_the_agents(self):
        """A small manager left it out, and the program ended up in the home folder."""
        d = tempfile.mkdtemp()
        os.mkdir(d + "/My game")
        for text, want in ((f"Make a game in the folder {d}/new: a.py and/or b.py, like https://x.org/a/b.", f"{d}/new)"),
                           (f'Go on with "{d}/My game/src".', f"{d}/My game/src)"), ("Make a game, 1/2 done", None)):
            self.chat, self.used = chats.new("s"), []
            self.boss = [use("agents_start", kind="code", task="The game"), use("agents_start", kind="dark", task="Lines"),
                         say("ok"), say("ok"), say("ok")]
            self.talk(text)
            told = {u[0]: u[4] for u in self.used if u[0] != "boss"}
            if want:
                self.assertIn("belongs: " + want, told["Coder 1"])
            else:
                self.assertEqual(told["Coder 1"].strip(), "The game")
            self.assertNotIn(d, told["Writer 1"], "Grok isn't told")

    def test_a_folder_the_manager_shortened(self):
        folder = os.path.join(self.home, "games", "dino")
        os.makedirs(folder)
        self.boss = [use("agents_start", kind="code", task=f"Make a.py in the folder {self.home}/games/. Look at {self.home}/notes.txt"),
                     say("ok"), say("ok")]
        self.talk(f"Have 1 coder make a.py in the folder {folder}: a small game")
        text = next(u[4] for u in self.used if u[0] == "Coder 1")
        self.assertIn(f"Make a.py in the folder {folder}. Look at {self.home}/notes.txt", text)

    def test_the_window_hears_what_they_are_at(self):
        """It said "nothing new for 57 min" whatever they did."""
        stream = self.stream

        def slow(conn, model, system, messages, tools, event, cancelled, ctx=None):
            if "You're the agent" in system:
                self.assertIsNotNone(providers.hurried.get())
                event("thinking", "hm " * 600)
                event("thinking", "hm " * 600)
            else:
                self.assertIsNone(providers.hurried.get())
            return stream(conn, model, system, messages, tools, event, cancelled, ctx)
        self.boss = [use("agents_start", kind="code", task="The game"), say("ok"), say("ok")]
        with mock.patch.object(providers, "stream", slow), mock.patch.object(team, "EVERY", 0):
            self.talk()
        now = [text for who, text in self.notes("now") if who == "Coder 1"]
        self.assertIn("reading", now)
        self.assertIn("thinking, about 600 words so far", now)

    def test_a_call_that_stopped_in_the_middle(self):
        """The runner's error for it ended the agent's work."""
        class Answer(list):
            def __enter__(self): return self
            def __exit__(self, *a): pass
        why = 'llama-server returned invalid tool call arguments for "safe_edit": unexpected end of JSON input'
        lines = [json.dumps(d).encode() for d in ({"message": {"content": "Now"}}, {"error": why})]
        mark = providers.hurried.set(pace := {})
        try:
            with mock.patch.object(ollama, "request", lambda *a, **k: Answer(lines)):
                msg, _ = providers._ollama_answer({"model": "m", "tools": [1]}, [], lambda *a: None, lambda: False)
        finally:
            providers.hurried.reset(mark)
        self.assertEqual((msg["text"], msg["calls"], msg["broken"], pace), ("Now", [], True, {"lost": True}))

    def test_as_many_as_the_person_says(self):
        def start(*texts, count=3, slots=4, running=1):
            self.chat, self.slots, self.events = chats.new("s"), slots, []
            self.chat["messages"] = [m for t in texts[:-1] for m in ({"role": "user", "text": t, "files": []}, say("ok"))]
            self.boss = [use("agents_start", kind="code", task="The game", count=count)] * running + [say("ok")] * 4
            self.talk(texts[-1])
            return len(self.crew.members) - 1
        self.assertEqual(start("Make a game"), 3)
        self.assertEqual(start("Make a game", slots=1), 1, "more would only wait for each other")
        self.assertEqual(start("Make a game with 3 coders", slots=1), 3)
        self.assertEqual(start("my GPU isn't that strong mabye just get 1 coder?", "now build it"), 1)
        self.assertEqual(start("Take 1 coder", "No, use 2 coders"), 2)
        self.assertEqual(start("Yesterday 1 agent failed. Make a game"), 3)
        self.assertEqual(start("Get two coders", count=2, running=1), 2)

    def test_no_second_group_beyond_what_the_person_said(self):
        go = threading.Event()

        def act(me, messages, text):
            if me != "boss":
                go.wait(30)
                return say("ready")
            if len(self.boss) == 3:
                go.set()
            return self.boss.pop(0)
        self.act = lambda me, messages, text: act(me, messages, text)
        self.boss = [use("agents_start", kind="code", task="A"), use("agents_start", kind="code", task="B"), say("ok"), say("ok"), say("ok")]
        self.talk("Only one coder please")
        self.assertEqual(len(self.crew.members), 2)
        self.assertIn("The person wants 1 at a time", json.dumps(self.chat["messages"]))

    def test_never_two_runners_at_once(self):
        """The second one started while the first agent was in the usual runner, and the memory was full."""
        a, b = (use("agents_start", kind="code", task=t) for t in "AB")
        both = {**a, "calls": a["calls"] + b["calls"]}
        self.boss = [both, say("ok"), say("ok"), say("ok")]
        self.talk()
        self.assertEqual(self.crews, [4])
        at = {who: api for who, _, api, *_ in self.used if who != "boss"}
        self.assertEqual(at["Coder 1"], at["Coder 2"])

        def act(me, messages, text):
            # the first one is still at work when the second one comes: it only ends then
            if me == "boss":
                return self.boss.pop(0)
            if len(self.crew.members) < 3:
                time.sleep(0.02)
                return use("country_facts", country=f"Nowhere {len(messages)}")
            return say("ready")
        self.act, self.crews[:] = act, []
        self.boss = [use("agents_start", kind="code", task="A"), use("agents_start", kind="code", task="B"), *[say("ok")] * 3]
        self.talk("Make another one")
        self.assertEqual(self.crews, [], "the second one waits its turn in the usual runner")
        self.assertEqual(len(self.crew.members), 3)

    def test_says_only_what_is_there(self):
        """Nothing was built, the coder said nothing, and the manager told the person that all five packages are ready."""
        made = ["/home/ai/work/built/game-packages/linux/game.deb"]
        self.boss = [use("agents_start", kind="code", task="The packages"), use("team_wait"),
                     say("All packages for Windows, Fedora, Debian, macOS and Android were successfully built!"),
                     say("There's a package for Debian. The ones for Windows, Fedora, macOS and Android couldn't be made.")]
        act = self.act
        self.act = lambda me, messages, text: act(me, messages, text) if me == "boss" else say("")
        with mock.patch.object(finished, "there", lambda copied: made), mock.patch.object(vm, "possible", lambda: True):
            end = self.talk("i really want the dino game packaged for like everything")
        got = [m["text"] for m in self.chat["messages"]]
        told = next(t for t in got if "stopped without saying" in t)
        self.assertIn("NOT there: Windows, Fedora, macOS and Android", told)
        self.assertIn("game.deb", told)
        self.assertTrue(any("there's no finished package for Windows, Fedora, macOS and Android that works" in t for t in got))
        self.assertNotIn("MCOS AI looked", end)

    def test_a_broken_package_is_not_there(self):
        """A folder packed with tar was called an Arch package, and the manager told the person to install it."""
        bad = {"/home/ai/work/trex/trex-1.0-1-x86_64.pkg.tar.zst": "pacman calls it \"invalid or corrupted\""}
        self.boss = [use("agents_start", kind="code", task="The game"), use("team_wait"),
                     say("The game is ready as an Arch Linux package."), say("The Arch package couldn't be made.")]
        with mock.patch.object(finished, "there", lambda copied: list(bad)), mock.patch.object(finished, "broken", lambda files: bad), \
                mock.patch.object(vm, "possible", lambda: True):
            self.talk("can you make the dyno game in java and give it to me as a arch program?")
        got = [m["text"] for m in self.chat["messages"]]
        self.assertTrue(any("BROKEN: /home/ai/work/trex/trex-1.0-1-x86_64.pkg.tar.zst, pacman calls it" in t and "NOT there: Arch" in t for t in got), got)
        self.assertTrue(any("there's no finished package for Arch that works" in t for t in got))

    def test_what_is_claimed(self):
        gone = list(finished.EVERY)
        for text, lies in (
                ("The agents have successfully completed the building and packaging for all five systems!", gone),
                ("**The Build:** All the necessary packages for Windows, Fedora, Debian, macOS, and Android were successfully compiled.", gone),
                ("I made the .deb. The Windows one isn't finished.", ["Debian"]), ("Shall I build it for Windows?", []),
                ("I'll have it built for all systems.", []), ("None of the packages could be built for Android.", [])):
            self.assertEqual(finished.claimed(text, gone), lies, text)
        for said, want in (("try again i really want the dino game packaged for like everything", gone),
                           ("could you release it for windows, fedora, debian, Mac and android?", gone), ("make me a game", []),
                           ("Tell me everything about packages in Python", []), ("build it for linux", ["Linux"])):
            self.assertEqual(finished.wanted([said]), want, said)
        files = ["/w/game-windows.zip", "/w/x.deb", "/w/Game-mac.zip"]
        self.assertEqual(finished.missing([*gone, "Linux"], files), ["Fedora", "Android"])

    def test_one_after_the_other_where_only_one_can_write(self):
        self.slots, order = 1, []

        def act(me, messages, text):
            if me == "boss":
                return self.boss.pop(0)
            if "You lead a group" in text and messages[-1]["role"] == "user":
                return use("share_out", shared="x", parts=["Part A", "Part B"])
            if "Your part" in text:
                order.append(me)
                if messages[-1]["role"] == "user":
                    time.sleep(0.05)
                    return use("country_facts", country="Nowhere")
            return say("OK")
        self.act = act
        self.boss = [use("agents_start", kind="code", task="The game", count=2), say("ok"), say("ok")]
        self.talk("Two coders make a game")
        self.assertEqual(len(order), 4)
        self.assertEqual((order[0], order[2]), (order[1], order[3]))      # nobody in between

    def test_the_export_has_what_the_agents_did(self):
        def act(me, messages, text):
            if me == "boss":
                return self.boss.pop(0)
            return use("country_facts", country="Nowhere") if messages[-1]["role"] == "user" else say("OK")
        self.act = act
        self.boss = [use("agents_start", kind="code", task="The game"), say("ok"), say("ok")]
        self.talk()
        self.assertIn(("Coder 1", "country_facts"), [(r.get("who"), r.get("name")) for r in self.chat["log"]])

    def test_work_for_github_gets_there(self):
        made = {"role": "tool", "id": "c", "name": "github_clone", "error": False, "text":
                "Copied me/dino to /home/ai/work/dino in your safe computer. Use the safe_ tools there. Commit your changes there"}
        clone = {"role": "assistant", "text": "", "calls": [{"id": "c", "name": "github_clone", "args": {"repo": "me/dino"}}]}
        self.assertEqual(coding.clones([made]), {"me/dino": "/home/ai/work/dino"})
        self.assertEqual(coding.clones([{**made, "text": "Copied me/dino, pull request 3, to ~/My x. Commit your changes"}]),
                         {"me/dino": "~/My x"})
        self.chat["messages"] = [{"role": "user", "text": "Work in the github repo", "files": []}, clone, made, say("Copied")]
        self.boss = [use("agents_start", kind="code", task="The game in ~/dino")] + [say("All done")] * 6
        self.talk("go on")
        told = next(u[4] for u in self.used if u[0] == "Coder 1")
        self.assertIn("me/dino is in /home/ai/work/dino in the safe computer", told)
        msgs = self.chat["messages"]
        self.assertIn("github_pull_request with folder /home/ai/work/dino", coding.unfinished(msgs))
        sent = use("github_pull_request", folder="/home/ai/work/dino", title="Game")
        done = [*msgs, sent, {"role": "tool", "id": sent["calls"][0]["id"], "name": "github_pull_request", "text": "open", "error": False},
                say("It's there")]
        self.assertIsNone(coding.owes(done))
        self.assertIsNone(coding.owes(msgs[:3]), "it only copied it")

    def test_nobody_thinks_for_hours(self):
        sent, model = [], "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:Q4_K_M"
        msgs = [{"role": "user", "text": "Go", "files": []}]

        class Answer(list):
            def __enter__(self): return self
            def __exit__(self, *a): pass

        def request(path, body, **more):
            sent.append(body)
            d = {"message": {"content": "Done"}, "done": True} if body.get("think") is False else {
                "message": {"thinking": "hm"}, "done": True, "done_reason": "length"}
            return Answer([json.dumps(d).encode()])

        def ask():
            return providers._ollama({}, model, "s", msgs, [{"name": "x", "description": "", "parameters": {}}],
                                     lambda *a: None, lambda: False, "", 65536)["text"]
        with mock.patch.object(ollama, "request", request), mock.patch.object(providers.ratings, "note"):
            ask()
            self.assertNotIn("num_predict", sent[0]["options"])          # the person's own chat may take its time
            sent.clear()
            mark = providers.hurried.set({})
            try:
                self.assertEqual((ask(), ask()), ("Done", "Done"))
            finally:
                providers.hurried.reset(mark)
        self.assertEqual([(b["options"]["num_predict"], b.get("think")) for b in sent],
                         [(8192, None), (8192, False), (8192, False)])

    def test_two_that_talk(self):
        self.parts = ["Part A in a.py", "Part B in b.py"]
        talked = threading.Event()

        def act(me, messages, text):
            if me == "Coder 1" and "Your part, do only this:\nPart A" in text:
                if messages[-1]["role"] == "user":
                    return use("team_send", to="Coder 2", message="What's the function called?")
                if messages[-1]["name"] == "team_send" and "Message from" not in messages[-1]["text"]:
                    talked.set()
                    return use("team_wait")
                self.assertIn("It's go()", messages[-1]["text"])
            if me == "Coder 2" and "Your part, do only this:\nPart B" in text:
                if messages[-1]["role"] == "user":
                    talked.wait(10)
                    return use("list_folder", path=self.home)
                if "function called" in messages[-1]["text"]:
                    return use("team_send", to="Coder 1", message="It's go()")
            return Crew.act(self, me, messages, text)
        self.act = act
        self.boss = [use("agents_start", kind="code", task="The game", count=2), say("ok"), say("Done")]
        self.assertEqual(self.talk(), "Done")
        self.assertTrue(any("Coder 2 → Coder 1: It's go()" in n for n in self.notes("note")), self.notes("note"))
        self.assertEqual(self.notes("parts"), [(2, self.parts)])
        joined = next(t for me, *_, t, _ in self.used if me == "Coder 1" and "All parts are done" in t)
        self.assertIn("Coder 2 is ready", joined)
        self.assertTrue(any(me == "Coder 2" and "Check the result" in t for me, *_, t, _ in self.used), "the other one checks")

    def test_what_the_check_finds_is_fixed(self):
        def act(me, messages, text):
            if "Check the result" in text:
                return say("The start button does nothing.")
            if "checked it and found" in text:
                self.assertIn("start button", text)
                return say("Now it starts")
            return Crew.act(self, me, messages, text)
        self.act, self.parts = act, ["A", "B"]
        self.boss = [use("agents_start", kind="code", task="The game", count=2), say("ok"), say("ok")]
        self.talk()
        self.assertEqual(self.notes("done"), [(True, "Now it starts")])

    def test_five_hundred(self):
        """They share it out twice, and never more think at a time than fit on the two computers."""
        self.pcs = [dict(NAS)]
        self.parts = [f"Part {n}" for n in range(12)]
        self.boss = [use("agents_start", kind="code", task="An operating system", count=5000), say("ok"), say("Done")]
        began = time.monotonic()
        self.assertEqual(self.talk("Make an operating system with 500 coders"), "Done")
        self.assertLess(time.monotonic() - began, 60)
        self.assertEqual(len(self.crew.members) - 1, 500)
        worked = {me for me, *_ in self.used} - {"boss"}
        self.assertGreater(len(worked), 140, "12 groups with 12 parts each")
        self.assertLessEqual(self.top, 4 + 1)
        self.assertEqual(self.crews, [4])
        at = {api for me, _, api, *_ in self.used if me != "boss"}
        self.assertIn("http://" + NAS["host"], at)
        self.assertEqual({m.seat.model for m in self.crew.members[1:]}, {QWEN, "qwen3.6:35b"})
        self.assertEqual(sum(ok for _, ok, _ in self.notes("part")), 12 + 12 * 12)

    def test_only_one_changes_a_file(self):
        path, hold = os.path.join(self.home, "main.py"), threading.Event()
        said = []

        def act(me, messages, text):
            if "Your part, do only this:\nA" in text:
                if messages[-1]["role"] == "user":
                    return use("write_file", path=path, content="A")
                hold.wait(10)
            if "Your part, do only this:\nB" in text:
                while not os.path.exists(path):
                    time.sleep(0.01)
                if messages[-1]["role"] == "user":
                    return use("write_file", path=path, content="B")
                said.append(messages[-1]["text"])
                hold.set()
            if "All parts are done" in text and messages[-1]["role"] == "user":
                return use("write_file", path=path, content="A and B")
            return Crew.act(self, me, messages, text)
        self.act, self.parts = act, ["A", "B"]
        self.boss = [use("agents_start", kind="code", task="The game", count=2), say("ok"), say("ok")]
        self.talk()
        self.assertIn("Coder 1 is working on that file", said[0])
        with open(path) as f:
            self.assertEqual(f.read(), "A and B")

    def test_the_person_is_answered_while_a_coder_works(self):
        go, coder, seen = threading.Event(), threading.Event(), []
        real, wrote = self.act, {"text": "How far is the coder?", "files": []}

        def act(me, messages, text):
            if me == "Coder 1":
                coder.set()
                while not go.wait(0.05):
                    if self.crew.members[1].brain.cancelled():
                        raise providers.Cancelled()
            elif self.crew.aside:
                seen.append(self.crew.how_far())
                self.crew.hear(wrote)         # the window offers it again before it knows: still one answer
                self.used[-1] = (*self.used[-1], providers.beside.get())
                return self.between.pop(0)
            return real(me, messages, text)

        def person():
            coder.wait(5)
            self.heard = self.crew.hear(wrote)

        def ran(between, place=True):
            coder.clear(), go.clear(), seen.clear(), self.used.clear(), self.events.clear()
            wrote.pop("taken", None)
            self.chat["messages"], self.between = [], between
            self.boss = [use("agents_start", kind="code", task="The game"), use("team_wait"), say("Finished"), say("Finished")]
            threading.Thread(target=person).start()
            with mock.patch.object(self, "act", act), mock.patch.object(crew.Crew, "own_place", lambda s: place):
                return self.talk()

        # the coder goes on, and only once the answer is there it gets done
        def answered():
            until = time.monotonic() + 10
            while not any("It writes" in m["text"] for m in self.chat["messages"]) and time.monotonic() < until:
                time.sleep(0.02)
            go.set()
        t = threading.Thread(target=answered)
        self.chat["messages"] = []
        t.start()
        self.assertEqual(ran([say("It writes the game")]), "Finished")
        t.join()
        self.assertTrue(self.heard)
        said = [m["text"] for m in self.chat["messages"] if m["role"] != "tool"]
        self.assertLess(said.index("How far is the coder?"), said.index("It writes the game"))
        self.assertIn("Coder 1 is ready", json.dumps(self.chat["messages"]), "its work wasn't lost")
        self.assertIn("Coder 1, at work", seen[0])
        mine = next(u for u in self.used if len(u) > 6)
        self.assertEqual((mine[3], set(mine[5]), mine[6]), (crew.READS, {"team_send", "agents_stop"}, True))
        self.assertEqual([e[1][0] for e in self.events if e[0] == "person"], [wrote])
        self.assertFalse(self.crew.aside)
        self.assertFalse(self.crew.hear(wrote), "nobody works any more: it's sent as usual")

        # only when they want it, the coder stops, and the team gets on
        self.assertEqual(ran([use("agents_stop"), say("It's stopped")]), "Finished")
        self.assertIn("It was stopped, because the person wanted that", json.dumps(self.chat["messages"]))
        self.assertFalse(self.crew.working)

    def test_room_when_its_there_already(self):
        self.boss = [use("agents_start", kind="code", task="Make a game in Java with a menu, a score, sounds and three levels"),
                     say("ok"), say("ok")]
        self.talk()
        c, coder = self.crew, self.crew.members[1]
        c.runner, c.working = None, {coder.group: "Coder 1"}
        big = hardware.Specs(64 * GB, 64 * GB, "x", 8)
        with mock.patch.object(hardware, "detect", lambda *a, **k: big), mock.patch.object(crew, "free_memory", lambda: 1 * GB), \
                mock.patch.object(vm, "running", lambda: False):
            with mock.patch.object(ollama, "call", lambda *a, **k: {"models": [{"name": QWEN}]}):
                self.assertFalse(c.own_place(), "too little is free")
            with mock.patch.object(ollama, "call", lambda *a, **k: {"models": [{"name": QWEN}, {"name": GEMMA}]}):
                self.assertTrue(c.own_place(), "it's what takes the memory")
        # asked how it's going, a small one sent the same task again
        c.aside = True
        text, wrong = c.send(c.lead, "Coder 1", "Make the game in Java with a menu, a score, sounds and three levels")
        self.assertTrue(wrong and "nothing was sent" in text)
        self.assertFalse(c.has(coder, "The person wants the dinosaur to be purple and jump twice as high, with music"))

    def test_it_only_writes_to_agents_that_are_there(self):
        self.boss = [use("agents_start", kind="code", task="The game"), use("team_send", to="Coder 2", message="The menu"),
                     use("team_wait"), say("ok"), say("ok")]
        self.talk("Make a game with 1 coder")
        got = json.dumps(self.chat["messages"])
        self.assertIn('Your only agents: \\"Coder 1\\". That\'s all the person wants', got)
        self.assertIn("nobody got this", got)
        send = next(t for t in self.crew.tools(self.crew.lead) if t["name"] == "team_send")
        self.assertEqual(send["parameters"]["properties"]["to"]["enum"], ["Coder 1"])

    def test_room_beside_the_coder(self):
        big = hardware.Specs(**{**vars(hardware.detect(self.home, local=True)), "ram_total": 64 * GB})
        boss = fit.beside
        entry = next(m for m in LIST if m["id"].startswith("qwen3"))
        self.assertTrue(boss(entry, 4 * GB, 8192, [(entry, 20 * GB, 16384)], big, 30 * GB))
        self.assertFalse(boss(entry, 4 * GB, 8192, [(entry, 20 * GB, 16384)], big, 3 * GB))
        big.ram_total = 16 * GB
        self.assertFalse(boss(entry, 4 * GB, 8192, [(entry, 20 * GB, 16384)], big, 30 * GB))
        token = providers.beside.set(True)
        try:
            self.assertEqual(providers._ollama_body(GEMMA, "s", [], [], 8192)["options"]["num_gpu"], 0)
        finally:
            providers.beside.reset(token)

    def test_a_broken_ai_and_stop(self):
        fails = []

        def act(me, messages, text):
            if "Your part, do only this:\nB" in text and not fails:
                fails.append(1)
                raise providers.ProviderError("hiccup")
            return Crew.act(self, me, messages, text)
        self.act, self.parts = act, ["A", "B"]
        self.boss = [use("agents_start", kind="code", task="The game", count=2), say("ok"), say("ok")]
        self.talk()
        self.assertEqual([ok for _, ok, _ in self.notes("part")], [True, True], "it's tried once more")

        def forever(me, messages, text):
            if me == "boss":
                return self.boss.pop(0)
            while not self.crew.over():
                time.sleep(0.01)
            raise providers.Cancelled()
        self.act = forever
        self.boss = [use("agents_start", kind="code", task="The game", count=20), use("team_wait")]
        threading.Timer(0.5, lambda: setattr(self, "stopped", True)).start()
        with self.assertRaises(providers.Cancelled):
            self.talk()
        end = time.monotonic() + 5
        while any(m.state != "idle" for m in self.crew.members[1:]) and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual({m.state for m in self.crew.members[1:]}, {"idle"})

    def test_more_work_for_an_agent_later(self):
        self.boss = [use("agents_start", kind="code", task="The game"), use("team_wait"),
                     use("team_send", to="Coder 1", message="Make it blue"), say("ok"), say("Done")]
        self.assertEqual(self.talk(), "Done")
        self.assertIn("Make it blue", self.used[-2][4])
        self.assertIn("The game", self.used[-2][4], "it still knows what it did")

    def test_an_online_manager_doesnt_give_its_agents_more_rights(self):
        self.boss = [use("agents_start", kind="code", task="The game"), say("ok"), say("ok")]
        self.talk(model="gpt-9", conn=CHATGPT)
        self.assertIn("OpenAI", self.crew.members[1].brain.under)
        self.assertTrue(any("Coder 1 is ready" in c for c in self.checks), "what goes back to it is checked")

    def test_who_manages_and_who_is_watched(self):
        self.assertEqual(crew.manager(), GEMMA)
        self.assertEqual([p[1] for p in crew.pool({"without": ["gpt"]})], [GEMMA, QWEN, "grok-5"])
        self.local = self.local[1:]
        self.assertIsNone(crew.manager())


class Places(unittest.TestCase):
    def test_strengths(self):
        with mock.patch.object(catalog, "load", lambda refresh=True: LIST):
            self.assertGreater(strengths.own(QWEN, "code"), strengths.own(GEMMA, "code"))
            self.assertEqual(strengths.own("qwen3-vl:8b-instruct", "general"), 0)
            self.assertGreater(strengths.online("openrouter", "x-ai/grok-5", "dark"), strengths.own(GEMMA, "dark"))
            self.assertGreater(strengths.online("openai", "gpt-9", "code"), strengths.online("openai", "gpt-9-mini", "code"))
            self.assertIn("code", strengths.words(lambda k: strengths.own(QWEN, k)))
            self.assertEqual(strengths.words(lambda k: strengths.online("xai", "grok-5", k)).split(", ")[0], "dark")

    def test_how_many_fit(self):
        entry = next(m for m in LIST if m["id"] == "gemma-4-e4b")
        size = catalog.estimated_size(entry)

        def n(vram, ram=32):
            gpus = [hardware.Gpu("x", vram * GB, "nvidia", True)] if vram else []
            return fit.slots(entry, size, hardware.Specs(ram * GB, ram * GB, "", 8, gpus=gpus, disk_free=10 ** 12), 16384)
        self.assertEqual(n(8), 1)
        self.assertGreater(n(16), 2)
        self.assertGreater(n(24), n(16))
        self.assertLessEqual(n(0), 4)

    def test_several_ais_share_the_memory(self):
        """Each alone had room for more answers, but both together filled a PC without a graphics card."""
        ais = [(m, catalog.estimated_size(m)) for m in LIST if m["id"] in ("gemma-4-e2b", "qwen3-4b-2507")]
        for ram, most in ((8, 1), (16, 2), (64, 4)):
            specs = hardware.Specs(ram * GB, ram * GB, "", 8, disk_free=10 ** 12)
            n = fit.together(ais, specs, 16384)
            self.assertLessEqual(n, most)
            need = sum(size + fit.kv_cache(m, 16384 * n) + fit.OVERHEAD for m, size in ais)
            self.assertTrue(n == 1 or need <= (ram - 3) * GB, (ram, n))
        self.assertEqual(n, 4)

    def test_every_computer_in_the_network(self):
        home = tempfile.mkdtemp()
        os.makedirs(home + "/server-link")
        rows = [dict(NAS), {"server": "s2", "name": "Cellar PC", "host": "127.0.0.1:2", "specs": {}}]
        with open(home + "/server-link/ai-computers.json", "w") as f:
            json.dump({"by": "server-link", "computers": rows}, f)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": home, "MCOS_LOCAL_AI_HOME": home + "/own"}):
            self.assertEqual([r["name"] for r in remote.computers()], ["Attic PC", "Cellar PC"])
            with mock.patch.object(remote, "_server_link", lambda: dict(NAS)):
                self.assertEqual([r["name"] for r in remote.computers()], ["Attic PC", "Cellar PC"])
            self.assertEqual(remote.places(), [], "the switch for the home PC knows only the one it had")

    def test_the_runner_for_many(self):
        """It's started with the number, the usual one forgets its AIs, and it ends with MCOS AI."""
        home = tempfile.mkdtemp()
        exe = os.path.join(home, "runner")
        with open(exe, "w") as f:
            f.write("""#!/usr/bin/env python3
import http.server, os
host, port = os.environ["OLLAMA_HOST"].split(":")
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = ('{"version": "%s"}' % os.environ["OLLAMA_NUM_PARALLEL"]).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
http.server.HTTPServer((host, int(port)), H).serve_forever()
""")
        os.chmod(exe, 0o755)
        if osdep.WINDOWS:
            exe += ".bat"
            with open(exe, "w") as f:
                f.write(f'@"{sys.executable}" "%~dp0runner"\n')
        calls, real = [], ollama.call
        with mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": home}), mock.patch.object(ollama, "binary", lambda: exe), \
                mock.patch.object(ollama, "call", lambda path, body=None, **k: (       # it takes a moment to forget one
                    calls.append((path, body)), {"models": [{"name": "gemma"}] if len(calls) < 4 else []})[1]):
            try:
                ollama.start_crew(6)
                with ollama.crew():
                    self.assertNotEqual(ollama.api(), ollama.API)
                    self.assertEqual(real("/api/version")["version"], "6")
                    with remote.at(NAS):
                        self.assertEqual(ollama.api(), "http://127.0.0.1:1")
                self.assertEqual(ollama.api(), ollama.API)
                self.assertEqual(calls, [("/api/ps", None), ("/api/generate", {"model": "gemma", "keep_alive": 0}),
                                         ("/api/ps", None), ("/api/ps", None)])
                p = ollama._many["process"]
            finally:
                ollama.stop_crew()
            self.assertIsNotNone(p.poll())
            with ollama.crew():
                self.assertEqual(ollama.api(), ollama.API)
        self.assertIn("Granite", [o.name for o in overseers.OVERSEERS])


if __name__ == "__main__":
    unittest.main()
