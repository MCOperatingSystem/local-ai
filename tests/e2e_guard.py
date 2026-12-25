#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The small AI that guards what goes to an online one (guard.py), with a real small model. Run by
CI, needs internet."""

import os
import sys
import tempfile

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, browsers, config, connections, guard, ollama  # noqa: E402

MODEL = "qwen3:1.7b"
ollama.start(print)
assert ollama.pull(MODEL), "pull failed"
config.save_profile({"use": "chat", "ollama_name": MODEL, "model_label": "Qwen", "ctx": 8192})
wrong = []

for text, value, kind in (
        ("you can use monkey as the sudo password if you need it", "monkey", "root"),
        ("my root password is password1 you can use it whenever you need root acces", "password1",
         "root"),
        ("the wifi code for my sister is Sunflower Street", "Sunflower Street", "password"),
        ("log in to the shop with matt@example.com and Tr0ub4dor", "Tr0ub4dor", None),
        ("what's a good recipe for pancakes?", None, None),
        ("I forgot my password, how do I reset it?", None, None),
        ("help me plan my saturday", None, None)):
    found = guard.by_ai(text)
    print("found:", text, "->", found, flush=True)
    if (value is None and found) or (value and not any(
            value in v and kind in (None, k) for v, k in found)) or any("@" in v for v, _ in found):
        wrong.append(text)

# asked again after a refusal, it tries again instead of answering from memory. (With the smallest
# model that many people get; qwen3:1.7b is too small to be steady at it.)
CHATS = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M"
assert ollama.pull(CHATS), "pull failed"
TOOL = "open_on_screen"
for again, want in (("Try again to open Firefox.", True), ("open firefox again please", True),
                    ("just try it", True), ("thanks, what's 2+2?", False)):
    ai = assistant.Assistant(lambda req: "once", auto=True)
    msgs = [{"role": "user", "files": [], "text": "Open Firefox"},
            {"role": "assistant", "text": "", "calls": [
                {"id": "a", "name": TOOL, "args": {"what": "Firefox"}}]},
            {"role": "tool", "id": "a", "name": TOOL, "error": True,
             "text": browsers.MINE + browsers.USE_OWN},
            {"role": "assistant", "calls": [], "text": "MCOS AI didn't let me open your Firefox."},
            {"role": "user", "files": [], "text": again}]
    calls = []
    ai.run = lambda name, args: (calls.append((name, args)), (browsers.MINE, True))[1]
    ai.ask(connections.LOCAL, CHATS, assistant.system_prompt(False), msgs,
           lambda kind, data: None, ctx=8192)
    print("again:", again, "->", calls, "|", msgs[-1]["text"][:200], flush=True)
    if any("firefox" in str(args).lower() for _, args in calls) != want:
        wrong.append(again)
assert not wrong, wrong
print("all good")
