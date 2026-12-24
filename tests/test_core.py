# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests that need no internet, no GPU and no Ollama."""

import json
import os
import shutil

import numpy as np
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
TMP = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = TMP
os.environ["MCOS_BLOCK_DIR"] = os.path.join(TMP, "blocked")

from mcos_local_ai import (vm_desktop, tasks, github, web, agent, local_agent, block, brain, bridge, catalog, computer, config, fit, hardware, local_agent,  # noqa: E402
                           picker, secure, support)
from mcos_local_ai.hardware import GB, Gpu, Specs  # noqa: E402

DATA = os.path.join(os.path.dirname(__file__), "..", "data")


def specs(ram=16, vram=0, vendor="nvidia", disk=500):
    gpus = [Gpu("Test GPU", int(vram * GB), vendor, True)] if vram else []
    return Specs(ram_total=int(ram * GB), ram_available=int(ram * GB), cpu_name="Test CPU",
                 cpu_threads=8, gpus=gpus, disk_free=int(disk * GB))


def models():
    with open(os.path.join(DATA, "catalog.json")) as f:
        return json.load(f)["models"]


def by_id(mid):
    return next(m for m in models() if m["id"] == mid)


class Hardware(unittest.TestCase):
    def test_meminfo(self):
        total, avail = hardware.meminfo("MemTotal:       16314884 kB\nMemAvailable:    9000000 kB\n")
        self.assertEqual(total, 16314884 * 1024)
        self.assertEqual(avail, 9000000 * 1024)

    def test_cpuinfo(self):
        name, flags = hardware.cpuinfo("model name\t: AMD Ryzen 5  5600X\nflags\t\t: fpu avx2\n")
        self.assertEqual(name, "AMD Ryzen 5 5600X")
        self.assertIn("avx2", flags)

    def test_nvidia(self):
        g = hardware.parse_nvidia("NVIDIA GeForce RTX 3060, 12288\n")
        self.assertEqual(g[0].vram, 12 * GB)
        self.assertTrue(g[0].dedicated)

    def test_drm(self):
        root = tempfile.mkdtemp()
        for card, vendor, vram in (("card0", "0x1002", 8 * GB), ("card1", "0x1002", 512 << 20)):
            dev = os.path.join(root, card, "device")
            os.makedirs(dev)
            with open(os.path.join(dev, "vendor"), "w") as f:
                f.write(vendor + "\n")
            with open(os.path.join(dev, "mem_info_vram_total"), "w") as f:
                f.write(str(vram))
        os.makedirs(os.path.join(root, "card0-HDMI-A-1"))
        gpus = hardware.drm_gpus(root)
        self.assertEqual(len(gpus), 2)
        self.assertTrue(gpus[0].dedicated)
        self.assertFalse(gpus[1].dedicated)   # APU carve-out isn't a graphics card


class Fit(unittest.TestCase):
    def test_huge_model_on_4gb_vram_is_refused(self):
        # the person's own example: a giant model and 4 GB of VRAM
        giant = {"params_b": 1000, "name": "Giant"}
        f = fit.check(giant, fit.estimate_size(1000, "Q4_K_M"), specs(ram=16, vram=4))
        self.assertFalse(f.ok)
        self.assertIn("memory", f.reason)

    def test_small_model_fits_on_gpu(self):
        m = by_id("gemma-4-e4b")
        f = fit.check(m, fit.estimate_size(m["params_b"], "Q4_K_M"), specs(ram=16, vram=8))
        self.assertTrue(f.ok)
        self.assertEqual(f.where, "gpu")

    def test_dense_27b_on_cpu_is_too_slow(self):
        m = by_id("qwen3.6-27b")
        f = fit.check(m, fit.estimate_size(27, "Q4_K_M"), specs(ram=64, vram=0))
        self.assertFalse(f.ok)
        self.assertIn("words per second", f.reason)

    def test_moe_runs_on_cpu(self):
        m = by_id("qwen3-coder-30b-a3b")
        f = fit.check(m, fit.estimate_size(30.5, "Q4_K_M"), specs(ram=32, vram=0))
        self.assertTrue(f.ok, f.reason)
        self.assertEqual(f.where, "cpu")

    def test_split_between_gpu_and_ram(self):
        m = by_id("gemma-4-26b-a4b")
        f = fit.check(m, fit.estimate_size(26, "Q4_K_M"), specs(ram=32, vram=8))
        self.assertTrue(f.ok, f.reason)
        self.assertEqual(f.where, "split")

    def test_disk_space(self):
        m = by_id("gemma-4-e4b")
        f = fit.check(m, 5 * GB, specs(vram=8, disk=3))
        self.assertFalse(f.ok)
        self.assertIn("disk", f.reason)

    def test_quant_bits(self):
        self.assertAlmostEqual(fit.quant_bits("UD-Q4_K_XL"), 5.0)
        self.assertAlmostEqual(fit.quant_bits("q8_0"), 8.5)


class Picker(unittest.TestCase):
    def fake_resolve(self, m):
        q = m["quants"][0]
        return catalog.Resolved(m, q, f"x-{q}.gguf", fit.estimate_size(m["params_b"], q))

    def test_weak_laptop_gets_small_model(self):
        good, bad = picker.recommend(models(), specs(ram=8), "chat", resolve=self.fake_resolve)
        self.assertTrue(good)
        self.assertLess(good[0].model["params_b"], 9)
        self.assertTrue(bad)

    def test_big_gpu_gets_big_model(self):
        good, _ = picker.recommend(models(), specs(ram=64, vram=24), "writing", "smart",
                                   resolve=self.fake_resolve)
        self.assertGreaterEqual(good[0].model["params_b"], 20)

    def test_coding_prefers_coding_model(self):
        good, _ = picker.recommend(models(), specs(ram=32, vram=12), "coding",
                                   resolve=self.fake_resolve)
        self.assertGreaterEqual(good[0].model["uses"]["coding"], 60)

    def test_fast_prefers_faster(self):
        smart, _ = picker.rank(models(), specs(ram=32, vram=16), "chat", "smart")
        fast, _ = picker.rank(models(), specs(ram=32, vram=16), "chat", "fast")
        self.assertGreaterEqual(fast[0].fit.speed, smart[0].fit.speed)

    def test_nothing_fits(self):
        good, bad = picker.recommend(models(), specs(ram=2), "chat", resolve=self.fake_resolve)
        self.assertEqual(good, [])
        self.assertTrue(bad)

    def test_gone_repo_is_skipped(self):
        good, _ = picker.recommend(models(), specs(ram=16, vram=8), "chat",
                                   resolve=lambda m: None)
        self.assertEqual(good, [])


class Catalog(unittest.TestCase):
    def test_shipped_catalog_is_valid_and_text_only(self):
        with open(os.path.join(DATA, "catalog.json")) as f:
            data = json.load(f)
        self.assertTrue(catalog._valid(data))
        ids = [m["id"] for m in data["models"]]
        self.assertEqual(len(ids), len(set(ids)))
        for m in data["models"]:
            self.assertFalse(catalog.is_image_model(m["repo"]), m["repo"])
            self.assertNotIn("art", m["uses"])

    def test_image_models_are_dropped(self):
        ms = [{"repo": "someone/stable-diffusion-xl-GGUF", "params_b": 3},
              {"repo": "black-forest-labs/FLUX.1-dev", "params_b": 12},
              {"repo": "x/y", "params_b": 1, "tags": ["text-to-image"]},
              {"repo": "unsloth/Qwen3-4B-GGUF", "params_b": 4}]
        self.assertEqual([m["repo"] for m in catalog.clean(ms)], ["unsloth/Qwen3-4B-GGUF"])

    def test_pick_file(self):
        files = [("gemma-4-E4B-it-Q4_K_M.gguf", 5), ("gemma-4-E4B-it-UD-Q4_K_XL.gguf", 6),
                 ("gemma-4-E4B-it-UD-Q4_K_M.gguf", 7), ("mmproj-BF16.gguf", 1),
                 ("Q8_0/big-Q8_0-00001-of-00002.gguf", 9), ("README.md", 1)]
        self.assertEqual(catalog.pick_file(files, ["Q4_K_M"])[1], "gemma-4-E4B-it-Q4_K_M.gguf")
        self.assertEqual(catalog.pick_file(files, ["UD-Q4_K_XL"])[1],
                         "gemma-4-E4B-it-UD-Q4_K_XL.gguf")
        self.assertIsNone(catalog.pick_file(files, ["Q8_0"]))   # split: Ollama can't load it
        self.assertEqual(catalog.pick_file([("a-q4_k_m.gguf", 3)], ["Q4_K_M"])[0], "q4_k_m")
        # only the UD file: Ollama must be asked for that one
        self.assertEqual(catalog.pick_file([("a-UD-Q4_K_M.gguf", 3)], ["Q4_K_M"])[0], "UD-Q4_K_M")

    def test_ollama_name(self):
        r = catalog.Resolved({"repo": "unsloth/gemma-4-E4B-it-GGUF"}, "Q4_K_M", "x.gguf", 1)
        self.assertEqual(r.ollama_name, "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M")


class Bridge(unittest.TestCase):
    def setUp(self):
        config.save({"ollama_name": "hf.co/x/y:Q4_K_M", "model_label": "Test"})
        self.calls = []

        def chat(model, messages, **kw):
            self.calls.append(messages)
            return {"content": '{"thought": "hit it", "actions": [{"name": "attack", "args": {}},'
                               ' {"name": "rm -rf", "args": {}}]}'}

        self.b = bridge.Bridge(chat=chat, start=lambda: None)

    def session(self, mode="play"):
        code, r = self.b.handle("/v1/session", {"game": "minecraft", "mode": mode, "actions": [
            {"name": "attack", "description": "hit"}, {"name": "jump", "description": "jump"}]})
        self.assertEqual(code, 200)
        return r["session"]

    def test_status(self):
        code, r = self.b.handle("/v1/status", {})
        self.assertEqual((code, r["ready"], r["api"]), (200, True, 1))

    def test_act_only_returns_declared_actions(self):
        sid = self.session()
        code, r = self.b.handle("/v1/act", {"session": sid, "observation": {"health": 20}})
        self.assertEqual(code, 200)
        self.assertEqual(r["actions"], [{"name": "attack", "args": {}}])
        self.assertEqual(r["thought"], "hit it")

    def test_rewards_become_lessons(self):
        sid = self.session()
        self.b.handle("/v1/act", {"session": sid, "observation": {}})
        code, r = self.b.handle("/v1/reward", {"session": sid, "points": 1, "event": "hit zombie"})
        self.assertEqual(r["score"], 1)
        self.b.handle("/v1/act", {"session": sid, "observation": {}})
        system = self.calls[-1][0]["content"]
        self.assertIn("after 'attack': hit zombie", system)

    def test_watch_and_learn(self):
        sid = self.session("watch")
        self.b.handle("/v1/observe", {"session": sid, "observation": {"near": "creeper"},
                                      "actions": [{"name": "jump", "args": {}}],
                                      "actor": "human"})
        self.b.handle("/v1/reward", {"session": sid, "points": -1, "event": "got hit"})
        lessons = bridge.Lessons("minecraft").text()
        self.assertIn("after 'jump': got hit (lost 1 points", lessons)
        self.assertEqual(self.calls, [])        # watching never asks the model

    def test_unknown_session(self):
        self.assertEqual(self.b.handle("/v1/act", {"session": "nope"})[0], 404)

    def test_not_ready_without_model(self):
        config.save({})
        sid = self.session()
        self.assertEqual(self.b.handle("/v1/act", {"session": sid})[0], 503)


class Profiles(unittest.TestCase):
    def setUp(self):
        config.save({})

    def test_old_single_setup_becomes_a_profile(self):
        config.save({"use": "learning", "ollama_name": "hf.co/a/b:Q4_K_M", "model_label": "B",
                     "pulled": ["hf.co/a/b:Q4_K_M"]})
        ps = config.profiles()
        self.assertEqual([(p["id"], p["name"], p["use"]) for p in ps], [("p1", "Homework", "learning")])
        self.assertEqual(config.active()["ollama_name"], "hf.co/a/b:Q4_K_M")

    def test_several_profiles(self):
        a = config.save_profile({"use": "learning", "ollama_name": "m1"})
        b = config.save_profile({"use": "coding", "ollama_name": "m2"})
        c = config.save_profile({"use": "learning", "ollama_name": "m3"})
        self.assertEqual([p["name"] for p in config.profiles()], ["Homework", "Coding", "Homework 2"])
        self.assertEqual(config.active()["id"], c["id"])
        config.set_active(a["id"])
        self.assertEqual(config.active()["ollama_name"], "m1")
        # changing a profile's model keeps its name
        config.save_profile({"ollama_name": "m4", "use": "learning"}, a["id"])
        self.assertEqual((config.profile(a["id"])["name"], config.profile(a["id"])["ollama_name"]),
                         ("Homework", "m4"))
        config.save_chat(b["id"], [{"role": "user", "content": "hi"}], [("you", "hi")])
        self.assertEqual(config.load_chat(b["id"])[1], [("you", "hi")])
        config.delete_profile(b["id"])
        self.assertIsNone(config.profile(b["id"]))
        self.assertEqual(config.load_chat(b["id"]), ([], []))

    def test_private_chats_are_never_listed_or_opened_at_start(self):
        a = config.save_profile({"use": "chat", "ollama_name": "m1"})
        s = config.save_profile({"use": "support", "ollama_name": "m2"})
        self.assertEqual([p["id"] for p in config.visible()], [a["id"]])
        self.assertEqual([p["id"] for p in config.private()], [s["id"]])
        self.assertEqual(config.active()["id"], a["id"])       # making it didn't select it
        config.set_active(s["id"])
        self.assertEqual(config.start_profile()["id"], a["id"])
        config.delete_profile(a["id"])
        self.assertIsNone(config.start_profile())              # only the hidden one is left

    def test_games_use_the_minecraft_profile(self):
        config.save_profile({"use": "game", "ollama_name": "game-model", "model_label": "G"})
        config.save_profile({"use": "chat", "ollama_name": "chat-model"})
        self.assertEqual(bridge.Bridge(chat=None, start=None).model()[0], "game-model")


class PrivateTalk(unittest.TestCase):
    def test_only_tested_models_for_private_talk(self):
        # Gemma 4 passed the practice conversations; the small Qwen, gpt-oss and Gemma E2B
        # didn't (asked "which pills", hotline scripts, no help with abuse or grooming).
        ok = {m["id"] for m in json.load(open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")))["models"] if m["uses"].get("support")}
        self.assertTrue(ok and all(i.startswith("gemma-4-") for i in ok), ok)
        self.assertNotIn("gemma-4-e2b", ok)

    def test_vault_round_trip_and_wrong_passphrase(self):
        v = secure.Vault.create("pv", "correct horse")
        v.save({"messages": [{"role": "user", "content": "secret feeling"}], "shown": []})
        with open(secure.vault_path("pv")) as f:
            self.assertNotIn("secret", f.read())
        _, data = secure.Vault.open("pv", "correct horse")
        self.assertEqual(data["messages"][0]["content"], "secret feeling")
        with self.assertRaises(secure.WrongPassphrase):
            secure.Vault.open("pv", "wrong horse")
        self.assertEqual(oct(os.stat(secure.vault_path("pv")).st_mode & 0o777), "0o600")
        secure.forget("pv")
        self.assertFalse(secure.exists("pv"))

    def test_only_careful_models(self):
        ms = models() + [{"id": "bad", "name": "Evil", "repo": "x/Llama-3-8B-abliterated-GGUF",
                          "quants": ["Q4_K_M"], "params_b": 8, "uses": {"support": 99}}]
        good, bad = picker.rank(ms, specs(ram=64, vram=24), "support")
        ids = {c.model["id"] for c in good + bad}
        self.assertNotIn("bad", ids)
        self.assertNotIn("qwen3-1.7b", ids)          # too small for this
        self.assertNotIn("qwen3-coder-30b-a3b", ids)
        self.assertTrue(good)

    def test_prompt_never_refuses_and_points_to_help(self):
        self.assertIn("bring up therapists", support.SYSTEM)
        self.assertIn("Never suggest writing goodbye", support.SYSTEM)
        self.assertIn("never do", support.SYSTEM)
        self.assertIn("methods", support.SYSTEM)
        self.assertIn("988", support.HELP_NUMBERS)


class Helper(unittest.TestCase):
    def resolve(self, m):
        q = m["quants"][0]
        return catalog.Resolved(m, q, f"x-{q}.gguf", fit.estimate_size(m["params_b"], q))

    def test_big_computer_gets_a_small_helper(self):
        good, _ = picker.recommend(models(), specs(ram=64, vram=24), "coding", resolve=self.resolve)
        best = good[0]
        self.assertIsNotNone(best.helper)
        self.assertLessEqual(best.helper.model["params_b"], picker.HELPER_MAX_PARAMS)
        self.assertGreaterEqual(best.helper.fit.speed, picker.HELPER_MIN_SPEED)

    def test_no_helper_when_there_is_no_room(self):
        good, _ = picker.recommend(models(), specs(ram=8), "coding", resolve=self.resolve)
        self.assertTrue(good)
        self.assertIsNone(good[0].helper)

    def test_helper_only_for_coding(self):
        good, _ = picker.recommend(models(), specs(ram=64, vram=24), "chat", resolve=self.resolve)
        self.assertIsNone(good[0].helper)

    def test_big_model_hands_work_to_helper(self):
        from mcos_local_ai import agent
        seen = []

        def chat(model, messages, tools=None, **kw):
            seen.append(model)
            if model == "small":
                return {"content": "def add(a, b): return a + b"}
            if len(seen) == 1:
                return {"tool_calls": [{"function": {"name": "ask_helper",
                                                     "arguments": {"task": "write add()"}}}]}
            return {"content": "done"}

        a = agent.Agent("big", helper="small")
        self.assertIn("ask_helper", [t["function"]["name"] for t in a.tools])
        events = []
        a.ask("make add", lambda k, d: events.append((k, d)), chat=chat)
        self.assertEqual(seen, ["big", "small", "big"])
        self.assertIn(("output", "def add(a, b): return a + b"), events)
        self.assertNotIn("ask_helper", [t["function"]["name"] for t in agent.Agent("big").tools])


class LocalCoding(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.asked = []
        self.answer = True
        self.now = [1000.0]

        def approve(kind, detail):
            self.asked.append((kind, detail))
            return self.answer

        self.a = local_agent.LocalAgent("m", folder=self.dir, approve=approve,
                                        clock=lambda: self.now[0])

    def test_reads_without_asking(self):
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("hello")
        self.assertEqual(self.a.run_tool("read_file", {"path": "a.txt"}), "hello")
        self.assertIn("a.txt", self.a.run_tool("list_dir", {"path": "."}))
        self.assertEqual(self.asked, [])

    def test_writes_need_a_yes_every_time(self):
        self.answer = False
        r = self.a.run_tool("write_file", {"path": "b.txt", "content": "x"})
        self.assertIn("said no", r)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "b.txt")))
        self.answer = True
        self.a.run_tool("write_file", {"path": "b.txt", "content": "x"})
        self.a.run_tool("write_file", {"path": "b.txt", "content": "y"})
        self.assertEqual(len(self.asked), 3)
        with open(os.path.join(self.dir, "b.txt")) as f:
            self.assertEqual(f.read(), "y")

    def test_allowed_command_runs_again_for_30_minutes(self):
        cmd = "echo hi >> log.txt"
        self.a.run_tool("run_command", {"command": cmd})
        self.now[0] += 29 * 60
        self.a.run_tool("run_command", {"command": cmd})
        self.assertEqual(len(self.asked), 1)               # asked once
        self.a.run_tool("run_command", {"command": "echo other"})
        self.assertEqual(len(self.asked), 2)               # another command: asked
        self.now[0] += 2 * 60
        self.a.run_tool("run_command", {"command": cmd})
        self.assertEqual(len(self.asked), 3)               # 30 minutes over: asked again
        with open(os.path.join(self.dir, "log.txt")) as f:
            self.assertEqual(f.read(), "hi\nhi\nhi\n")

    def test_refused_command_does_not_run(self):
        self.answer = False
        r = self.a.run_tool("run_command", {"command": "touch z"})
        self.assertIn("said no", r)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "z")))
        self.assertFalse(self.a.command_allowed("touch z"))

    def test_picks_a_coding_model(self):
        good, _ = picker.rank(models(), specs(ram=32, vram=12), "coding_local")
        self.assertGreaterEqual(good[0].model["uses"]["coding"], 60)


class FakeScreen:
    def __init__(self):
        self.done, self.under = [], ""

    def size(self):
        return (1280, 800)

    def screenshot(self):
        return b"\x89PNG fake"

    def click(self, x, y, button="left", count=1):
        self.done.append(("click", x, y, button, count))

    def move(self, x, y):
        self.done.append(("move", x, y))

    def drag(self, *a):
        self.done.append(("drag",) + a)

    def type(self, text):
        self.done.append(("type", text))

    def keys(self, names):
        self.done.append(("keys", tuple(names)))

    def scroll(self, x, y, dy):
        self.done.append(("scroll", dy))

    def describe(self, x, y):
        return self.under

    def focus_point(self):
        return (0, 0)

    def mouse(self):
        return (0, 0)


class ComputerUse(unittest.TestCase):
    def test_parse_all_formats(self):
        a = {"action": "left_click", "coordinate": [500, 250]}
        self.assertEqual(computer.parse({"tool_calls": [{"function": {
            "name": "computer_use", "arguments": a}}]}), a)
        self.assertEqual(computer.parse({"content": 'ok <tool_call>{"name": "computer_use", '
                                         '"arguments": {"action": "type", "text": "hi"}}'
                                         '</tool_call>'})["text"], "hi")
        self.assertEqual(computer.parse({"content": '{"action": "wait", "time": 1}'})["action"],
                         "wait")
        self.assertIsNone(computer.parse({"content": "I think the page is loading."}))

    def test_coordinates_are_0_to_1000(self):
        self.assertEqual(computer.scale([500, 500], (1280, 800)), (640, 400))
        self.assertEqual(computer.scale([1000, 1000], (1280, 800)), (1279, 799))

    def run_agent(self, replies, under="", answers=("yes",)):
        screen = FakeScreen()
        screen.under = under
        replies = iter(replies)
        asked = []
        answers = iter(answers)

        def ask(q):
            asked.append(q)
            return next(answers, None)
        chat = lambda msgs: {"tool_calls": [{"function": {"name": "computer_use",
                                                          "arguments": next(replies)}}]}
        out = computer.Agent("m", screen, lambda t: None, ask, chat=chat).run("do it")
        return out, screen.done, asked

    def test_a_task(self):
        out, done, asked = self.run_agent([
            {"action": "left_click", "coordinate": [100, 50]},
            {"action": "type", "text": "library hours"},
            {"action": "key", "keys": ["Enter"]},
            {"action": "answer", "text": "Open 9 to 5."},
            {"action": "terminate", "status": "success"}])
        self.assertEqual(out, "Open 9 to 5.")
        self.assertEqual(done, [("click", 128, 40, "left", 1), ("type", "library hours"),
                                ("keys", ("Enter",))])
        self.assertEqual(asked, [])

    def test_risky_click_needs_the_person(self):
        _, done, asked = self.run_agent([
            {"action": "left_click", "coordinate": [500, 500]},
            {"action": "terminate", "status": "failure"}], under="Place order", answers=())
        self.assertEqual(done, [])                  # not clicked: the person said no
        self.assertIn("Place order", asked[0])
        _, done, _ = self.run_agent([
            {"action": "left_click", "coordinate": [500, 500]},
            {"action": "terminate", "status": "success"}], under="Send", answers=("yes",))
        self.assertEqual(done[0][0], "click")

    def test_stop(self):
        screen = FakeScreen()
        n = [0]

        def chat(msgs):
            n[0] += 1
            return {"tool_calls": [{"function": {"arguments": {"action": "wait", "time": 0}}}]}
        with self.assertRaises(computer.Stopped):
            computer.Agent("m", screen, lambda t: None, lambda q: None,
                           lambda: n[0] >= 2, chat=chat).run("x")

    def test_only_new_screenshots_kept(self):
        a = computer.Agent("m", FakeScreen(), print, lambda q: None, chat=lambda m: {})
        for i in range(5):
            a._shot(f"s{i}")
        self.assertEqual(sum(1 for m in a.messages if m.get("images")), computer.KEEP_IMAGES)

    def test_vision_models_only_for_computer_use(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")) as f:
            models = json.load(f)["models"]
        specs = Specs(32 * GB, 28 * GB, "cpu", 16, gpus=[Gpu("big", 24 * GB, "nvidia", True)],
                      disk_free=500 * GB)
        good, _ = picker.rank(models, specs, "computer")
        self.assertTrue(good)
        self.assertTrue(all(c.model.get("vision") for c in good))
        good, _ = picker.rank(models, specs, "chat")
        self.assertFalse(any(c.model.get("vision") for c in good))


class FakeQmpServer:
    """A pretend QEMU control socket: records commands, writes a screendump PNG."""

    def __init__(self, path, png):
        import socket
        import threading
        self.cmds, self.png = [], png
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(path)
        self.srv.listen(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        conn, _ = self.srv.accept()
        f = conn.makefile("rwb")
        f.write(b'{"QMP": {"version": {}}}\n')
        f.flush()
        for line in f:
            msg = json.loads(line)
            self.cmds.append(msg)
            if msg["execute"] == "screendump":
                with open(msg["arguments"]["filename"], "wb") as out:
                    out.write(self.png)
                f.write(b'{"event": "SOMETHING"}\n')     # events in between are skipped
            f.write(b'{"return": {}}\n')
            f.flush()


class TypingNeedsABox(unittest.TestCase):
    def test_typing_without_a_box_tells_the_model(self):
        class NoBox(FakeScreen):
            def can_type(self):
                return False
        scr = NoBox()
        a = computer.Agent("m", scr, lambda t: None, lambda q: "yes", chat=lambda m: {})
        note = a.do({"action": "type", "text": "Robin"})
        self.assertIn("click inside the box", note)
        self.assertNotIn(("type", "Robin"), scr.done)


class AiOwnComputer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        # a 1280x800 PNG header is all the screen reads for its size
        self.png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (1280).to_bytes(4, "big") + \
            (800).to_bytes(4, "big") + b"\x08\x02\0\0\0"
        path = os.path.join(self.dir, "qmp.socket")
        self.qemu = FakeQmpServer(path, self.png)
        self.screen = vm_desktop.VmScreen(vm_desktop.Qmp(path))
        self.screen.shot_path = os.path.join(self.dir, "screen.png")

    def tearDown(self):
        self.screen.qmp.close()
        self.qemu.srv.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def events(self):
        return [m["arguments"]["events"] for m in self.qemu.cmds
                if m["execute"] == "input-send-event"]

    def test_screenshot_and_size(self):
        self.assertEqual(self.screen.screenshot(), self.png)
        self.assertEqual(self.screen.size(), (1280, 800))
        self.assertEqual(self.qemu.cmds[0]["execute"], "qmp_capabilities")

    def test_click_goes_to_exact_spot(self):
        self.screen.screenshot()
        self.screen.click(1279, 0, button="right")
        ev = self.events()
        self.assertEqual(ev[0][0]["data"], {"axis": "x", "value": 0x7FFF})
        self.assertEqual(ev[0][1]["data"], {"axis": "y", "value": 0})
        self.assertEqual(ev[1], [{"type": "btn", "data": {"down": True, "button": "right"}}])
        self.assertEqual(ev[2][0]["data"]["down"], False)

    def test_typing_uses_shift_for_capitals_and_symbols(self):
        self.screen.type("Hi!\n")
        keys = [[(e["data"]["key"]["data"], e["data"]["down"]) for e in x] for x in self.events()]
        self.assertEqual(keys, [[("shift", True), ("h", True)], [("h", False), ("shift", False)],
                                [("i", True)], [("i", False)],
                                [("shift", True), ("1", True)], [("1", False), ("shift", False)],
                                [("ret", True)], [("ret", False)]])

    def test_key_combo(self):
        self.screen.keys(["ctrl", "L"])
        self.assertEqual([e["data"]["key"]["data"] for e in self.events()[0]], ["ctrl", "l"])

    def test_scroll_down_is_wheel_down(self):
        self.screen.scroll(10, 10, -300)
        wheels = [x[0]["data"]["button"] for x in self.events() if x[0]["type"] == "btn"]
        self.assertEqual(wheels, ["wheel-down"] * 6)

    def test_agent_drives_it(self):
        class Model:
            n = 0

            def __call__(self, messages):
                self.n += 1
                acts = [{"action": "left_click", "coordinate": [500, 500]},
                        {"action": "type", "text": "ok"},
                        {"action": "answer", "text": "done"}]
                a = acts[min(self.n - 1, 2)]
                return {"tool_calls": [{"function": {"name": "computer_use", "arguments": a}}]}
        a = computer.Agent("m", self.screen, lambda t: None, lambda q: "yes", chat=Model())
        self.assertEqual(a.run("do it"), "done")
        ev = self.events()
        self.assertEqual(ev[0][0]["data"]["value"], round(640 * 0x7FFF / 1279))

    def test_agentic_never_asks(self):
        asked = []

        class Model:
            n = 0

            def __call__(self, messages):
                self.n += 1
                acts = [{"action": "ask_user", "text": "Which one?"},
                        {"action": "left_click", "coordinate": [500, 500]},
                        {"action": "terminate", "status": "success"}]
                return {"tool_calls": [{"function": {"name": "computer_use",
                                                     "arguments": acts[min(self.n - 1, 2)]}}]}

        class Risky(FakeScreen):
            def describe(self, x, y):
                return "Send"
        a = computer.Agent("m", Risky(), lambda t: None, asked.append, chat=Model(),
                           agentic=True)
        self.assertEqual(a.run("go"), "Done.")
        self.assertEqual(asked, [])
        self.assertIn("isn't watching", json.dumps(a.messages))

    def test_unknown_characters(self):
        self.assertIsNone(vm_desktop.char_keys("é"))
        self.assertEqual(vm_desktop.char_keys("?"), ("slash", True))
        self.assertEqual(vm_desktop.char_keys("Z"), ("z", True))


class TaskList(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.environ["MCOS_LOCAL_AI_HOME"] = self.home
        self.saved = (tasks.vm.start, tasks.vm.run, tasks.vm.write_file, tasks.prepare_folder)
        self.events = []
        tasks.vm.start = lambda *a, **k: None
        tasks.prepare_folder = lambda t: None

        def run(cmd, timeout=300):
            if "slow-build" in cmd:
                self.events.append(("build start", cmd.split("tasks/")[1][:8]))
                import time as _t
                _t.sleep(1.0)
                self.events.append(("build end", cmd.split("tasks/")[1][:8]))
            return 0, "ok"
        tasks.vm.run = run
        tasks.vm.write_file = lambda p, c: (0, "")

    def tearDown(self):
        tasks.vm.start, tasks.vm.run, tasks.vm.write_file, tasks.prepare_folder = self.saved
        shutil.rmtree(self.home, ignore_errors=True)

    def test_order_and_edits(self):
        a = tasks.add("low", "x", 2)
        b = tasks.add("high", "y", 9)
        self.assertEqual([t["id"] for t in tasks.order(tasks.load())], [b["id"], a["id"]])
        tasks.update(a["id"], importance=10)
        self.assertEqual(tasks.order(tasks.load())[0]["id"], a["id"])
        tasks.remove(a["id"])
        self.assertEqual(len(tasks.load()), 1)
        self.assertTrue(tasks.branch(b).startswith("local-ai/" + b["id"] + "-high"))

    def test_gate_gives_model_to_most_important(self):
        import threading
        g, got = tasks.Gate(), []
        self.assertTrue(g.acquire("busy", 1))
        ths = [threading.Thread(target=lambda n=n, i=i: (g.acquire(n, i), got.append(n),
                                                         g.release(n), g.leave(n)))
               for n, i in (("low", 2), ("high", 9), ("mid", 5))]
        for th in ths:
            th.start()
        import time as _t
        _t.sleep(0.3)
        g.release("busy")
        g.leave("busy")
        for th in ths:
            th.join(5)
        self.assertEqual(got, ["high", "mid", "low"])

    def test_gate_waits_for_ready_important_task(self):
        g = tasks.Gate()
        g.join("high", 9)
        g.join("low", 2)
        self.assertFalse(g.acquire("low", 2, cancelled=lambda: True))
        g.away("high")              # high is building: low may think
        self.assertTrue(g.acquire("low", 2))

    def test_next_task_uses_the_wait(self):
        hi = tasks.add("important", "build it", 9)
        lo = tasks.add("side job", "small thing", 3)
        calls = {}

        def chat(model, messages, tools=None, ctx=0, **kw):
            tid = hi["id"] if hi["id"] in messages[0]["content"] else lo["id"]
            n = calls[tid] = calls.get(tid, 0) + 1
            self.events.append(("think", tid))
            if tid == hi["id"] and n == 1:
                return {"role": "assistant", "tool_calls": [{"function": {
                    "name": "run_command", "arguments": {"command": "slow-build"}}}]}
            return {"role": "assistant", "content": "All done."}
        r = tasks.Runner("m", chat=chat)
        r.start()
        import time as _t
        for _ in range(100):
            if all(t["state"] == "done" for t in tasks.load()):
                break
            _t.sleep(0.1)
        r.stop()
        self.assertTrue(all(t["state"] == "done" for t in tasks.load()), tasks.load())
        kinds = [(k, i) for k, i in self.events]
        # (which one thinks first can vary: setting up a folder lets others go meanwhile)
        # the side job thought while the important one was building
        self.assertLess(kinds.index(("think", lo["id"])), kinds.index(("build end", hi["id"])))
        self.assertEqual(tasks.get(hi["id"])["result"], "All done.")

    def test_more_important_task_takes_a_slot(self):
        r = tasks.Runner("m", chat=lambda *a, **k: {})
        old = tasks.MAX_ACTIVE
        tasks.MAX_ACTIVE = 1
        try:
            low = tasks.add("low", "x", 1)
            r.threads[low["id"]] = __import__("threading").Thread(target=lambda: None)
            r.threads[low["id"]].is_alive = lambda: True
            tasks.update(low["id"], state="working")
            tasks.add("urgent", "y", 10)
            r.schedule()
            self.assertIn(low["id"], r.yield_ids)
        finally:
            tasks.MAX_ACTIVE = old

    def test_github_references(self):
        self.assertEqual(github.parse_issue("https://github.com/a/b/issues/12"), ("a/b", 12))
        self.assertEqual(github.parse_issue("a/b#3"), ("a/b", 3))
        self.assertIsNone(github.parse_issue("nonsense"))
        self.assertEqual(github.parse_repo("https://github.com/a/b.git"), "a/b")
        self.assertEqual(github.parse_repo("a/b"), "a/b")
        self.assertIsNone(github.parse_repo("not a repo"))

    def test_task_agent_works_in_its_folder(self):
        t = tasks.add("x", "y", 5, repo="a/b")
        seen = []
        tasks.vm.run = lambda cmd, timeout=300: (seen.append((cmd, timeout)) or (0, ""))
        a = tasks.TaskAgent(t, "m")
        a.run_tool("run_command", {"command": "make", "timeout": 99999})
        self.assertIn(f"cd {tasks.folder(t['id'])} && ", seen[0][0])
        self.assertEqual(seen[0][1], 3600)
        self.assertIn("never push to the default branch", a.messages[0]["content"])
        self.assertEqual(a._path("src/x.py"), f"tasks/{t['id']}/src/x.py")


class WebForCoding(unittest.TestCase):
    DDG = ('<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?'
           'uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fjson.html&amp;rut=x">json &mdash; '
           '<b>JSON</b> encoder</a><a class="result__snippet" href="#">Source code: '
           '<b>Lib/json</b></a></div><div class="result"><a class="result__a" '
           'href="https://duckduckgo.com/y.js?ad=1">Ad</a></div><div class="result">'
           '<a class="result__a" href="https://example.org/two">Two</a></div>')

    def test_search_results(self):
        r = web.search_results(self.DDG)
        self.assertEqual(r[0], ("json — JSON encoder", "https://docs.python.org/3/library/json.html",
                                "Source code: Lib/json"))
        self.assertEqual([u for _, u, _ in r], ["https://docs.python.org/3/library/json.html",
                                                "https://example.org/two"])

    def test_page_text_and_pages(self):
        page = ("<html><head><title>Doc</title><script>evil()</script></head><body><nav>menu"
                "</nav><h1>Title</h1><p>Hello &amp; welcome</p>" + "<p>x</p>" * 3 +
                "</body></html>")
        title, text = web.page_text(page)
        self.assertEqual(title, "Doc")
        self.assertIn("Hello & welcome", text)
        self.assertNotIn("evil", text)
        self.assertNotIn("menu", text)
        out = web.run("open_page", {"url": "https://a.b/c"}, get=lambda u: ("text/html", page))
        self.assertTrue(out.startswith("Doc\nhttps://a.b/c (page 1 of 1)"))
        self.assertIn("Only http", web.run("open_page", {"url": "file:///etc/passwd"}))
        long = "<p>" + "y" * (web.MAX_TEXT + 10) + "</p>"
        p2 = web.run("open_page", {"url": "https://a/", "page": 2}, get=lambda u: ("text/html", long))
        self.assertIn("(page 2 of 2)", p2)

    def test_falls_back_to_the_next_engine(self):
        calls = []

        def get(url, data=None, **kw):
            calls.append(url)
            if "html.duckduckgo" in url:
                raise OSError("blocked")
            if "lite.duckduckgo" in url:
                return "text/html", "<p>nothing here</p>"
            return "text/html", ('<a href="/about">About Mojeek</a><a class="title" '
                                 'href="https://docs.python.org/3/">Python docs</a>')
        self.assertEqual(web.search("x", get), [("Python docs", "https://docs.python.org/3/", "")])
        self.assertEqual(len(calls), 3)

    def test_every_coding_helper_has_the_web(self):
        names = lambda a: {t["function"]["name"] for t in a.tools}  # noqa: E731
        for a in (agent.Agent("m"), local_agent.LocalAgent("m", folder=tempfile.gettempdir()),
                  tasks.TaskAgent({"id": "t1", "title": "x", "repo": ""}, "m"),
                  agent.Agent("m", helper="h")):
            self.assertTrue({"web_search", "open_page"} <= names(a), names(a))
            self.assertEqual(len(a.tools), len(names(a)))       # no tool twice

    def test_search_goes_through_agent(self):
        a = agent.Agent("m")
        old = web._get
        web._get = lambda u, **kw: ("text/html", self.DDG)
        try:
            out = a.tool("web_search", {"query": "python json"})
        finally:
            web._get = old
        self.assertIn("docs.python.org", out)


class SeveralBrains(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(brain.game_dir("multi"), ignore_errors=True)

    def test_name_pick_rename_delete(self):
        g = "multi"
        first = brain.active(g)                          # one is made on first use
        self.assertEqual(brain.brains(g), [(first, "My first brain")])
        b2 = brain.create("Builder", g)
        self.assertEqual(brain.active(g), b2)
        self.assertEqual(brain.brain_path(g), brain.file_of(g, b2))
        self.assertEqual(brain.brains(g)[1][1], "Builder")
        self.assertEqual(brain.brains(g)[2][1] if brain.create("Builder", g) else None,
                         "Builder 2")                    # names stay different
        brain.rename(b2, "Fighter", g)
        self.assertIn((b2, "Fighter"), brain.brains(g))
        brain.set_active(first, g)
        self.assertEqual(brain.active(g), first)
        brain.Brain(4, ["a", "b"], 8).save(brain.file_of(g, first))
        brain.delete(first, g)
        self.assertFalse(os.path.exists(brain.file_of(g, first)))
        self.assertNotEqual(brain.active(g), first)

    def test_old_single_brain_is_kept(self):
        os.makedirs(brain.game_dir("multi"), exist_ok=True)
        brain.Brain(4, ["a"], 8).save(os.path.join(brain.game_dir("multi"), "brain.npz"))
        self.assertEqual(brain.brains("multi"), [("b1", "My first brain")])
        self.assertTrue(brain.info(brain.brain_path("multi")))

    def test_import_copies_a_brain_file(self):
        src = os.path.join(TMP, "shared.npz")
        brain.Brain(4, ["a"], 8).save(src)
        bid = brain.create("From a friend", "multi", src=src)
        self.assertEqual(brain.active("multi"), bid)
        self.assertEqual(brain.Brain.load(brain.brain_path("multi")).n_in, 4)


class MinecraftBrain(unittest.TestCase):
    ACTIONS = [{"name": n, "description": ""} for n in ("move_forward", "attack", "jump")]

    def setUp(self):
        config.save({})
        config.save_profile({"use": "game", "engine": "brain", "model_label": "Minecraft brain"})
        try:
            os.remove(brain.brain_path())
        except FileNotFoundError:
            pass
        self.b = bridge.Bridge(chat=None, start=None)

    def session(self, mode="play"):
        return self.b.handle("/v1/session", {"game": "minecraft", "mode": mode,
                                             "actions": self.ACTIONS})[1]["session"]

    def test_status_ready_without_llm(self):
        r = self.b.handle("/v1/status", {})[1]
        self.assertTrue(r["ready"])
        self.assertIn("brain", r["model"].lower())

    def test_needs_features(self):
        sid = self.session()
        code, r = self.b.handle("/v1/act", {"session": sid, "observation": {"health": 20}})
        self.assertEqual(code, 400)
        self.assertIn("features", r["error"])

    def test_learns_from_points_and_saves(self):
        sid = self.session()
        rng = np.random.default_rng(3)
        hits = []
        for i in range(3000):
            f = list(rng.normal(size=6))
            code, r = self.b.handle("/v1/act", {"session": sid, "observation": {"features": f}})
            self.assertEqual(code, 200)
            name = r["actions"][0]["name"]
            self.assertEqual(r["actions"][0]["args"], {})
            good = name == ("attack" if f[0] > 0 else "jump")
            hits.append(good)
            self.b.handle("/v1/reward", {"session": sid, "points": 1 if good else -1})
        self.b.handle("/v1/end", {"session": sid})
        self.assertGreater(sum(hits[-500:]) / 500, sum(hits[:500]) / 500 + 0.2)
        info = brain.info(brain.brain_path())
        self.assertEqual(info["steps"], 3000)
        # a new session continues with the saved brain
        sid = self.session()
        self.b.handle("/v1/act", {"session": sid, "observation": {"features": [0.0] * 6}})
        self.assertEqual(self.b.sessions[sid].trainer.brain.stats["steps"], 3001)

    def test_watch_mode_learns_from_the_players_points(self):
        sid = self.session("watch")
        for _ in range(64):
            self.b.handle("/v1/observe", {"session": sid, "observation": {"features": [1.0] * 6},
                                          "actions": [{"name": "jump", "args": {}}]})
            self.b.handle("/v1/reward", {"session": sid, "points": -1, "event": "got hit"})
        self.b.handle("/v1/end", {"session": sid})
        info = brain.info(brain.brain_path())
        self.assertEqual(info["watched"], 64)
        b = brain.Brain.load(brain.brain_path())
        pr = b.probs(np.ones(6), [0, 1, 2])
        self.assertLess(pr[b.actions.index("jump")], 1 / 3)   # learnt: jumping there is bad

    def test_export_import_checks_the_file(self):
        bad = os.path.join(TMP, "bad.npz")
        np.savez(bad, x=np.zeros(3))
        with self.assertRaises(brain.BadBrain):
            brain.Brain.load(bad)
        b = brain.Brain(5, ["a", "b"], 16)
        p = os.path.join(TMP, "good.npz")
        b.save(p)
        self.assertEqual(brain.Brain.load(p).actions, ["a", "b"])

    def test_size_follows_the_computer(self):
        self.assertEqual(brain.hidden_for(4 << 30), 64)
        self.assertEqual(brain.hidden_for(32 << 30), 256)


class MinecraftTeam(unittest.TestCase):
    """One leader (Qwen) picks which small bot plays; bots wait on the disk until called."""
    ACTIONS = MinecraftBrain.ACTIONS

    def setUp(self):
        import time as _time
        self.time = _time
        config.save({})
        config.save_profile({"use": "game", "engine": "brain", "model_label": "Minecraft brain"})
        brain.set_leader(True)
        general = brain.brain_path()
        for p in (general, ):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
        shutil.rmtree(brain.bots_dir(general), ignore_errors=True)
        self.answer = {"bot": "fight", "say": "", "reason": "zombie close"}
        self.prompts = []

        def chat(model, messages, **kw):
            self.prompts.append((model, messages, kw))
            return {"content": json.dumps(self.answer)}

        self.b = bridge.Bridge(chat=chat, start=None, leader_opts={
            "has": lambda m: True, "every": 0.02, "model": "qwen3:1.7b"})

    def session(self, talk=True):
        return self.b.handle("/v1/session", {"game": "minecraft", "mode": "play", "chat": talk,
                                             "actions": self.ACTIONS})[1]["session"]

    def act(self, sid, chat=()):
        obs = {"features": [0.5] * 6, "chat": list(chat)}
        code, r = self.b.handle("/v1/act", {"session": sid, "observation": obs})
        self.assertEqual(code, 200)
        return r

    def until(self, sid, check, chat=()):
        for _ in range(200):
            r = self.act(sid, chat)
            if check(r):
                return r
            self.time.sleep(0.02)
        self.fail("the leader never got there")

    def test_leader_picks_a_bot_that_learns_in_its_own_file(self):
        sid = self.session()
        first = self.act(sid)
        self.assertEqual(first["skill"], "general")          # general plays until the leader decides
        self.b.handle("/v1/reward", {"session": sid, "points": 1, "event": "explored"})
        r = self.until(sid, lambda r: r["skill"] == "fight")
        self.assertIn("fight bot", r["thought"])
        self.assertIn("zombie close", r["thought"])
        self.b.handle("/v1/reward", {"session": sid, "points": 5, "event": "killed zombie"})
        self.until(sid, lambda r: "killed zombie" in self.prompts[-1][1][1]["content"])
        self.b.handle("/v1/end", {"session": sid})
        general = brain.brain_path()
        fight = os.path.join(brain.bots_dir(general), "fight.npz")
        self.assertTrue(os.path.exists(general))               # saved when the fight bot took over
        self.assertTrue(os.path.exists(fight))
        self.assertEqual(brain.info(fight)["points"], 5)
        self.assertEqual(brain.info(general)["points"], 1)
        model, messages, kw = self.prompts[-1]
        self.assertEqual((model, kw.get("think")), ("qwen3:1.7b", False))
        self.assertIn("fight bot, playing for", messages[1]["content"])   # the bot's report

    def test_leader_reads_chat_and_talks_like_a_person(self):
        self.answer = {"bot": "general", "say": "nah im good", "reason": "chat"}
        sid = self.session()
        r = self.until(sid, lambda r: r["say"], chat=["<Steve> want to come mining?"])
        self.assertEqual(r["say"], "nah im good")
        system, user = self.prompts[-1][1][0]["content"], self.prompts[-1][1][1]["content"]
        self.assertIn("<Steve> want to come mining?", user)
        self.assertIn("Never flatter", system)
        self.assertIn("you're so smart", system)
        self.b.handle("/v1/end", {"session": sid})

    def test_no_talking_without_the_chat_output(self):
        self.answer = {"bot": "general", "say": "hi", "reason": ""}
        sid = self.session(talk=False)
        self.until(sid, lambda r: self.prompts)
        for _ in range(20):
            self.assertEqual(self.act(sid)["say"], "")
            self.time.sleep(0.01)
        self.assertIn("can't talk", self.prompts[-1][1][1]["content"])
        self.b.handle("/v1/end", {"session": sid})

    def test_leader_can_be_turned_off(self):
        brain.set_leader(False)
        sid = self.session()
        for _ in range(10):
            self.assertEqual(self.act(sid)["skill"], "general")
            self.time.sleep(0.01)
        self.assertEqual(self.prompts, [])
        self.b.handle("/v1/end", {"session": sid})

    def test_danger_hints_for_small_leaders(self):
        from mcos_local_ai import mc_team
        h = mc_team.hints({"player": {"health": 6, "max_health": 20, "food": 18},
                           "entities": [{"id": "minecraft:zombie", "distance": 2.1}]})
        self.assertTrue(h[0].startswith("DANGER") and "flee" in h[0])
        self.assertIn("fight", mc_team.hints({"player": {"health": 20, "max_health": 20, "food": 20},
                                              "entities": [{"id": "zombie", "distance": 4}]})[0])
        self.assertEqual(mc_team.hints({"player": {"health": 20, "max_health": 20, "food": 20},
                                        "entities": [{"id": "cow", "distance": 2}]}), [])

    def test_only_a_few_bots_stay_in_memory(self):
        from mcos_local_ai import mc_team
        cache = mc_team.Cache()
        paths = [os.path.join(TMP, "cache", f"{n}.npz") for n in ("a", "b", "c", "d", "e")]
        for p in paths:
            cache.get(p, 4, ["x"], in_use=[paths[0]])
        self.assertTrue(cache.is_loaded(paths[0]))             # playing: stays
        self.assertTrue(cache.is_loaded(paths[-1]))
        self.assertFalse(cache.is_loaded(paths[1]))            # oldest unused: back on the disk
        self.assertLessEqual(len(cache.loaded), mc_team.KEEP_LOADED + 2)

    def test_export_and_import_keep_the_bots(self):
        general = brain.brain_path()
        brain.Brain(4, ["a"], 8).save(general)
        brain.Brain(4, ["a"], 8).save(os.path.join(brain.bots_dir(general), "fight--mace_elytra.npz"))
        z = os.path.join(TMP, "team.zip")
        brain.export_brain(brain.active(), z)
        bid = brain.import_brain(z, "Copy")
        self.assertEqual(brain.active(), bid)
        from mcos_local_ai import mc_team
        self.assertEqual(mc_team.bots_on_disk(brain.brain_path()), ["general", "fight/mace_elytra"])
        brain.delete(bid)
        self.assertFalse(os.path.isdir(brain.bots_dir(brain.file_of("minecraft", bid))))
        with self.assertRaises(brain.BadBrain):
            bad = os.path.join(TMP, "bad.zip")
            import zipfile
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("../../evil.npz", b"x")
            brain.import_brain(bad, "Bad")


class MinecraftLink(unittest.TestCase):
    """The game mod is only a link (keys, mouse, what the game shows); the node setup, modes
    and start/stop live in Local AI."""

    def setUp(self):
        from mcos_local_ai import mc_graph
        self.g = mc_graph
        config.save({})
        shutil.rmtree(self.g.folder(), ignore_errors=True)
        brain.set_leader(False)
        try:
            os.remove(brain.brain_path())
        except FileNotFoundError:
            pass
        self.b = bridge.Bridge(chat=None, start=None)
        self.n = 0

    def tearDown(self):
        brain.set_leader(True)

    def send(self, **kw):
        body = {"link": "game1", "mc": "1.21.11", "world": True, "can_bot": True, "ticks": 1}
        body.update(kw)
        code, r = self.b.handle("/v2/link", body)
        self.assertEqual(code, 200)
        return r

    def state(self):
        return {"features": [0.1 * (i + 1) for i in range(6)], "features_version": 1,
                "player": {"health": 20}, "blocks": {"secret": 1}}

    def test_setup_round_trip_and_defaults(self):
        s = self.g.load_setup()
        self.assertFalse(s["running"])
        self.assertIn("player", s["graph"].inputs())
        self.assertEqual(s["graph"].rewards()["die"], -10)
        g = s["graph"]
        g.remove(g.ai())                                    # the AI node always stays
        hurt = next(n for n in g.nodes if n.type.id == "take_damage")
        hurt.points = -4
        self.g.save_setup(graph=g, mode="watch")
        s = self.g.load_setup()
        self.assertEqual((s["mode"], s["graph"].rewards()["take_damage"]), ("watch", -4))
        empty = self.g.Graph()
        empty.add("ai")
        self.assertIn("nothing it may do", self.g.problems({"graph": empty, "mode": "bot"}))
        self.assertFalse(empty.connect(empty.add("player"), empty.add("jump")))   # can't wire

    def test_off_until_started_in_local_ai(self):
        r = self.send()
        self.assertEqual((r["control"], r["want"], r["input"]["keys"]), ("off", [], []))

    def test_take_over_plays_with_keys_and_mouse(self):
        self.g.save_setup(running=True, mode="take_over")
        r = self.send()
        self.assertEqual(r["control"], "take_over")
        self.assertIn("features", r["want"])
        self.assertIn("player", r["want"])
        self.assertIn("AI is playing", r["overlay"])
        seen_keys = set()
        for _ in range(400):
            r = self.send(state=self.state() if r["want"] else None)
            seen_keys.update(r["input"]["keys"])
            self.assertTrue(set(r["input"]["keys"]) <= set(
                ("forward", "back", "left", "right", "jump", "sneak", "sprint", "attack", "use")))
        self.assertTrue(seen_keys)
        # points come from Local AI's setup, not from the game
        r = self.send(events=[{"event": "kill_entity", "detail": "zombie"}])
        self.assertIn("+5 kill a mob (zombie)", r["overlay"])
        self.assertEqual(self.b.hub.score, 5)
        self.send(events=[{"event": "unwired_thing"}])
        self.assertEqual(self.b.hub.score, 5)
        # J in the game stops it, and Local AI's switch shows that
        r = self.send(hotkey="toggle")
        self.assertEqual(r["control"], "off")
        self.assertFalse(self.g.load_setup()["running"])
        self.assertEqual(self.g.read_state()["control"], "off")

    def test_only_wired_senses_are_asked_for(self):
        g = self.g.Graph.defaults()
        blocks = next(n for n in g.nodes if n.type.id == "blocks")
        g.remove(blocks)
        self.g.save_setup(graph=g, running=True)
        r = self.send()
        self.assertNotIn("blocks", r["want"])
        self.send(state=self.state())
        obs = self.b.sessions[self.b.hub.sid].steps[-1][0]
        self.assertNotIn("blocks", obs)
        self.assertIn("player", obs)

    def test_bot_needs_a_hosted_world(self):
        self.g.save_setup(running=True, mode="bot")
        r = self.send(can_bot=False)
        self.assertEqual(r["control"], "off")
        self.assertIn("world you host", r["overlay"])
        self.assertFalse(self.g.load_setup()["running"])
        self.assertIn("world you host", self.g.read_state()["problem"])

    def test_menus_and_leaving_the_world_let_go_of_the_keys(self):
        self.g.save_setup(running=True)
        self.b.hub.runner.replace(["move_forward"])
        self.send()
        self.assertEqual(self.send(screen_open=True)["input"]["keys"], [])
        r = self.send(world=False)
        self.assertEqual((r["control"], r["input"]["keys"]), ("off", []))

    def test_watch_and_learn_from_the_players_keys(self):
        self.g.save_setup(running=True, mode="watch")
        r = self.send()
        self.assertEqual(r["control"], "watch")
        for i in range(400):
            human = {"keys": ["forward"] if (i // 20) % 2 else ["attack"], "turn": [3, 0],
                     "hotbar": 0}
            r = self.send(human=human, state=self.state() if r["want"] else None,
                          events=[{"event": "take_damage"}] if i % 50 == 0 else [])
            self.assertEqual(r["input"]["keys"], [])          # watching never presses keys
        self.send(world=False)                                 # ends and saves the session
        info = brain.info(brain.brain_path())
        self.assertGreater(info["watched"], 20)
        self.assertLess(info["points"], 0)

    def test_runner_and_watcher_speak_the_same_choices(self):
        from mcos_local_ai import mc_link
        r = mc_link.Runner()
        r.replace(["move_forward", "look_right", "hotbar_3"])
        ticks = [r.tick() for _ in range(12)]
        self.assertEqual(sum("forward" in t["keys"] for t in ticks), 10)
        self.assertEqual(sum(t["turn"][0] for t in ticks), 15)
        self.assertEqual([t["hotbar"] for t in ticks if t["hotbar"] >= 0], [2])
        w = mc_link.Watcher()
        for _ in range(10):
            w.tick({"keys": ["forward"], "turn": [1.5, 0], "hotbar": 4})
        w.tick({"keys": [], "turn": [0, 0], "hotbar": 2})
        self.assertEqual(w.take(), ["look_right", "move_forward", "hotbar_3", "stop"])


class Cleanup(unittest.TestCase):
    def test_only_models_unused_for_a_week(self):
        from mcos_local_ai import cleanup
        config.save({})
        now = 2_000_000_000
        config.touch_model("recent")
        data = config.load()
        data["last_used"]["recent"] = now - 2 * 86400
        data["last_used"]["old"] = now - 8 * 86400
        config.save(data)
        models = [{"name": "recent", "size": 1, "modified_at": "2020-01-01T00:00:00Z"},
                  {"name": "old", "size": 2, "modified_at": "2020-01-01T00:00:00Z"},
                  {"name": "never-used-new", "size": 3,
                   "modified_at": "2033-05-17T00:00:00Z"},
                  {"name": "never-used-old", "size": 4, "modified_at": "2020-01-01T00:00:00Z"}]
        names = [n for n, _, _ in cleanup.candidates(now, models)]
        self.assertEqual(names, ["old", "never-used-old"])


class Block(unittest.TestCase):
    def test_marker(self):
        self.assertFalse(block.blocked())
        os.makedirs(os.environ["MCOS_BLOCK_DIR"], exist_ok=True)
        open(os.path.join(os.environ["MCOS_BLOCK_DIR"], "local-ai"), "w").close()
        try:
            self.assertTrue(block.blocked())
            code, r = bridge.Bridge(chat=None, start=None).handle("/v1/status", {})
            self.assertFalse(r["ready"])
        finally:
            os.remove(os.path.join(os.environ["MCOS_BLOCK_DIR"], "local-ai"))


if __name__ == "__main__":
    unittest.main()


class HomeServerTest(unittest.TestCase):
    """Server Link: the models run on a home server when it says so."""

    def test_remote_runner_and_specs(self):
        import json as _json
        import tempfile as _tempfile
        from unittest import mock as _mock
        from mcos_local_ai import cleanup, hardware, ollama, remote
        with _tempfile.TemporaryDirectory() as tmp, _mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
            os.environ.pop("MCOS_OLLAMA_HOST", None)
            self.assertIsNone(remote.active())
            self.assertEqual(ollama.api(), ollama.API)
            os.makedirs(os.path.join(tmp, "server-link"))
            specs = {"ram_total": 64 << 30, "ram_available": 60 << 30, "cpu_name": "Big CPU", "cpu_threads": 32,
                     "cpu_flags": ["avx2"], "disk_free": 500 << 30, "kvm": True,
                     "gpus": [{"name": "Big GPU", "vram": 24 << 30, "vendor": "nvidia", "dedicated": True}]}
            with open(os.path.join(tmp, "server-link", "local-ai.json"), "w") as f:
                _json.dump({"server": "x", "name": "Attic PC", "host": "127.0.0.1:11436", "specs": specs}, f)
            self.assertEqual(ollama.api(), "http://127.0.0.1:11436")
            s = hardware.detect()
            self.assertEqual((s.vram, s.cpu_name, s.ram_total), (24 << 30, "Big CPU", 64 << 30))
            self.assertNotEqual(hardware.detect(local=True).cpu_name, "Big CPU")
            self.assertEqual(cleanup.candidates(), [])  # (the server's models aren't this computer's to clean)
            with _mock.patch.object(ollama, "running", return_value=None):
                with self.assertRaises(ollama.OllamaError) as e:
                    ollama.start()
            self.assertIn("Attic PC isn't answering", str(e.exception))
