# SPDX-License-Identifier: GPL-3.0-or-later
"""The speed and smartness ratings. The phone app has the same table (CoreTest.kt)."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import catalog, hardware, ratings  # noqa: E402

GB = hardware.GB
QWEN = "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:Q4_K_M"
BIG = "hf.co/unsloth/gemma-4-26B-A4B-it-GGUF:Q4_K_M"
SMALL = "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M"
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../data/catalog.json")) as f:
    MODELS = json.load(f)["models"]


def pc(vram, ram=32):
    gpus = [hardware.Gpu("card", vram * GB, "nvidia", True)] if vram else []
    return hardware.Specs(ram_total=ram * GB, ram_available=ram * GB, cpu_name="", cpu_threads=8,
                          cpu_flags=set(), gpus=gpus, disk_free=500 * GB, kvm=False)


class Ratings(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for p in (mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": d.name}),
                  mock.patch.object(ratings.remote, "active", lambda: None),
                  mock.patch.object(catalog, "load", lambda refresh=True: MODELS)):
            p.start()
            self.addCleanup(p.stop)

    def on(self, specs):
        ratings._specs.clear()
        ratings._specs["here"] = specs
        self.addCleanup(ratings._specs.clear)

    def test_speed_depends_on_the_pc(self):
        table = {(8, 32): {QWEN: (1, 4), BIG: (2, 4), SMALL: (5, 3)},
                 (24, 32): {QWEN: (5, 4), BIG: (5, 4), SMALL: (5, 3)},
                 (0, 16): {QWEN: (1, 4), BIG: (1, 4), SMALL: (1, 3)}}
        for (vram, ram), want in table.items():
            self.on(pc(vram, ram))
            for name, (speed, smart) in want.items():
                r = ratings.of(name)
                self.assertEqual((r.speed, r.smart), (speed, smart), (vram, ram, name, r))

    def test_a_real_answer_counts_more_than_the_guess(self):
        self.on(pc(8))
        ratings.note(SMALL, {"eval_count": 5, "eval_duration": 5e9})        # too short to tell
        self.assertEqual(ratings.of(SMALL).speed, 5)
        ratings.note(SMALL, {"eval_count": 100, "eval_duration": 10e9})
        self.assertEqual(ratings.of(SMALL).speed, 2)
        with mock.patch.object(ratings.remote, "active", lambda: {"name": "Big", "host": "x"}):
            ratings._specs["Big"] = pc(24)
            self.assertEqual(ratings.of(SMALL).speed, 5)                    # another PC

    def test_marks_the_fastest_and_the_smartest(self):
        self.on(pc(8))
        rated = {n: ratings.of(n) for n in (QWEN, BIG, SMALL)}
        self.assertEqual(ratings.best(rated), {SMALL: "fastest", QWEN: "smartest"})
        self.assertEqual(ratings.best({SMALL: rated[SMALL]}), {})

    def test_others(self):
        self.on(pc(8))
        self.assertEqual(ratings.of("qwen3:14b").smart, 3)
        self.assertEqual(ratings.of("somebody/thing").text, "")
        self.assertEqual(ratings.of(SMALL).text, "Speed ●●●●●   Smart ●●●○○")
        small, big = ratings.online("gemini", "gemini-9-flash"), ratings.online("gemini", "gemini-9-pro")
        self.assertTrue(small.speed > big.speed and small.smart < big.smart)
        self.assertEqual(ratings.online("custom", "whatever").text, "")

    def test_descriptions_are_plain(self):
        for m in MODELS:
            self.assertNotRegex(m["about"], r"\d+ ?(B|GB)\b|token|weights|open model", m["id"])


if __name__ == "__main__":
    unittest.main()
