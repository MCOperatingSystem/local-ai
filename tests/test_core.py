# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests that need no internet, no GPU and no Ollama."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
TMP = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = TMP
os.environ["MCOS_BLOCK_DIR"] = os.path.join(TMP, "blocked")

from mcos_local_ai import block, bridge, catalog, config, fit, hardware, picker  # noqa: E402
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

    def test_games_use_the_minecraft_profile(self):
        config.save_profile({"use": "game", "ollama_name": "game-model", "model_label": "G"})
        config.save_profile({"use": "chat", "ollama_name": "chat-model"})
        self.assertEqual(bridge.Bridge(chat=None, start=None).model()[0], "game-model")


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
