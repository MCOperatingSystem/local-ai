# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests that need no internet, no GPU and no Ollama."""

import json
import os
import shutil

import numpy as np
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
TMP = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = TMP
os.environ["MCOS_BLOCK_DIR"] = os.path.join(TMP, "blocked")

from mcos_local_ai import (block, brain, bridge, catalog, cleanup, config, diagnostics, fit, hardware, local_agent,  # noqa: E402
                           paths, picker, secure, support)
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


class CrashDiagnostics(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.game = os.path.join(self.home, ".local", "share", "PrismLauncher", "instances",
                                 "Survival", ".minecraft")
        os.makedirs(os.path.join(self.game, "crash-reports"))
        os.makedirs(os.path.join(self.game, "logs"))
        config.save({})
        os.environ["XDG_DATA_HOME"] = os.path.join(self.home, ".local", "share")
        shutil.rmtree(os.path.join(paths.root(), "diagnostics"), ignore_errors=True)

    def tearDown(self):
        os.environ.pop("XDG_DATA_HOME", None)

    def write(self, rel, text, age=60):
        p = os.path.join(self.game, rel)
        with open(p, "w") as f:
            f.write(text)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def test_off_by_default_and_only_new_crashes(self):
        old = self.write("crash-reports/crash-old.txt", "---- Minecraft Crash Report ----")
        asked, shown = [], []
        chat = lambda name, msgs, **k: asked.append((name, msgs)) or {"content": "Remove X."}
        self.assertEqual(diagnostics.check_once(self.home, chat, lambda *a: shown.append(a)), [])
        diagnostics.turn_on("hf.co/small:Q4", "Small")
        self.assertEqual(diagnostics.check_once(self.home, chat, lambda *a: shown.append(a)), [])
        new = self.write("crash-reports/crash-new.txt",
                         "---- Minecraft Crash Report ----\nDescription: Mixin apply failed\n"
                         "Caused by: mod sodium needs fabric-api")
        got = diagnostics.check_once(self.home, chat, lambda *a: shown.append(a))
        self.assertEqual([e["file"] for e in got], [new])
        self.assertEqual(got[0]["instance"], "Survival")
        self.assertIn("Caused by: mod sodium", asked[0][1][1]["content"])
        self.assertEqual(shown[0][1], "Remove X.")
        self.assertEqual(diagnostics.history()[0]["fix"], "Remove X.")
        self.assertEqual(diagnostics.check_once(self.home, chat, lambda *a: None), [])  # once
        self.assertNotIn(old, [e["file"] for e in diagnostics.history()])

    def test_latest_log_only_when_it_crashed(self):
        self.assertFalse(diagnostics.log_crashed("[Render thread/INFO]: Stopping!"))
        self.assertTrue(diagnostics.log_crashed("x\nException in thread \"main\" java.lang.X"))
        self.assertFalse(diagnostics.log_crashed("#@!@# Game crashed! Crash report saved to: x"))

    def test_turn_off(self):
        diagnostics.turn_on("m", "M")
        diagnostics.turn_off()
        self.assertIsNone(diagnostics.model())

    def test_only_small_models_offered(self):
        models = catalog.bundled_models() if hasattr(catalog, "bundled_models") else json.load(
            open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")))["models"]
        specs = Specs(32 * GB, 28 * GB, "cpu", 16, gpus=[Gpu("big", 24 * GB, "nvidia", True)],
                      disk_free=500 * GB)

        class R:
            def __init__(self, m):
                self.model, self.size, self.ollama_name = m, catalog.estimated_size(m), "x"
        got = picker.diagnostics_choices(models, specs, resolve=R)
        self.assertTrue(got)
        self.assertTrue(all(c.model["params_b"] <= picker.DIAG_MAX_PARAMS for c in got))

    def test_cleanup_keeps_the_diagnostics_model(self):
        diagnostics.turn_on("hf.co/small:Q4", "Small")
        old = "2020-01-01T00:00:00Z"
        found = cleanup.candidates(models=[{"name": "hf.co/small:Q4", "modified_at": old},
                                           {"name": "other", "modified_at": old}])
        self.assertEqual([n for n, _, _ in found], ["other"])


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
