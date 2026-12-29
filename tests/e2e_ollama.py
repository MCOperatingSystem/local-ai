#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end with a real small model (run by CI, needs internet): installs Ollama into a
temporary Local AI folder, downloads the catalog's smallest model from Hugging Face through
it, chats, and plays a step through the game bridge."""

import json
import os
import sys
import tempfile

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
os.environ["MCOS_BLOCK_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import bridge, catalog, config, ollama, osdep  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")) as f:
    models = json.load(f)["models"]
small = min(models, key=lambda m: m["params_b"])
r = catalog.resolve(small)
assert r, f"{small['repo']} not found on Hugging Face"
name = small.get("ollama") or r.ollama_name
print("model:", name, r.size)

ollama.start(print)
print("ollama", ollama.running(), "on", ollama.HOST)
lib = os.path.join(ollama.own_dir(), "lib", "ollama")
backends = sorted(os.listdir(lib)) if os.path.isdir(lib) else []
print("graphics backends shipped:", backends)
assert osdep.MAC or osdep.WINDOWS and ollama._arch() == "arm64" or any("cuda" in b for b in backends), \
    "no CUDA backend in Ollama's build"
last = [0]


def progress(done, total, status):
    if total and done * 10 // total != last[0]:
        last[0] = done * 10 // total
        print(f"  {status} {done * 100 // total}%", flush=True)


assert ollama.pull(name, progress), "pull failed"
assert ollama.has(name), ollama.installed_models()

text = "".join(p for k, p in ollama.chat_stream(name, [
    {"role": "user", "content": "Say hello in five words or fewer."}]) if k == "text")
print("chat:", text)
assert text.strip()

config.save({"ollama_name": name, "model_label": small["name"]})
b = bridge.Bridge()
code, s = b.handle("/v1/session", {"game": "minecraft", "actions": [
    {"name": "attack", "description": "hit what you look at"},
    {"name": "jump", "description": "jump"}]})
code, act = b.handle("/v1/act", {"session": s["session"],
                                 "observation": {"health": 20, "looking_at": "zombie"}})
print("act:", code, act)
assert code == 200 and all(a["name"] in ("attack", "jump") for a in act["actions"])

# the Minecraft leader: a real Qwen picks a bot and answers chat like a normal player
import types  # noqa: E402

from mcos_local_ai import mc_team  # noqa: E402

picked = []
s = types.SimpleNamespace(skill="farm", goal="", switch=picked.append,
                          reports={"farm": mc_team.Report()})
s.reports["farm"].add(-3, "got hurt")
# (a game doesn't wait longer than a minute for it, but these machines are slower than that)
leader = mc_team.Leader(s, lambda *a, **k: ollama.chat(*a, **{**k, "timeout": 600}), ollama.start, model="qwen3:1.7b", every=3600)
leader.thread.join(1800)
assert not leader.status, leader.status
leader.observation = {"player": {"health": 6, "max_health": 20, "food": 18, "dimension":
                                 "overworld", "biome": "plains", "daytime": False},
                      "entities": [{"id": "zombie", "distance": 2.1},
                                   {"id": "skeleton", "distance": 9}]}
leader.chat.extend(["<Steve> yo are you a bot or something", "<Alex> ur so smart, how do i "
                    "find diamonds?"])
FLATTERY = ("great question", "so smart", "amazing", "you're right", "love that", "brilliant",
            "awesome question", "good question")
for _ in range(3):
    leader.decide()
    said = leader.take_say()
    print("leader:", picked[-1:] or s.skill, "|", leader.reason, "| says:", said)
    assert not any(f in said.lower() for f in FLATTERY), said
assert all(b in mc_team.BOTS for b in picked), picked
assert any(b == "flee" or b.startswith("fight") for b in picked), \
    f"zombie 2 blocks away at 6 health, but the leader kept {picked or s.skill}"
leader.stop()

# the MCOS AI assistant: a real local model uses a tool and answers from its result. (The smallest model
# that people get for this; qwen3:1.7b sometimes listed the folder instead of reading the file.)
import tempfile  # noqa: E402

from mcos_local_ai import assistant, connections  # noqa: E402

CHATS = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M"
assert ollama.pull(CHATS), "pull failed"
with tempfile.TemporaryDirectory() as d:
    note = os.path.join(d, "note.txt")
    with open(note, "w") as f:
        f.write("The code word is pineapple.")
    helper = assistant.Assistant(lambda req: None)
    msgs = [{"role": "user", "files": [], "text": f"Read the file {note} with the read_file "
             "tool and tell me the code word in it."}]
    helper.ask(connections.LOCAL, CHATS, assistant.system_prompt(False), msgs,
               lambda kind, data: print(kind, data) if kind in ("call", "result") else None,
               ctx=8192)
    print("assistant:", msgs[-1]["text"])
    assert any(m["role"] == "tool" and not m["error"] for m in msgs)
    assert "pineapple" in msgs[-1]["text"].lower()

# typing gets the AI ready: the question that follows needs no loading, and only itself read
from mcos_local_ai import providers  # noqa: E402

ollama.call("/api/generate", {"model": CHATS, "keep_alive": 0})
system = assistant.system_prompt(False)
helper.warm(CHATS, system, [], 8192)
system = helper.whole(system)         # (what a question sends)
r = ollama.call("/api/chat", {**providers._ollama_body(CHATS, system, [
    {"role": "user", "files": [], "text": "Say hello."}], helper.tools, 8192),
    "stream": False}, timeout=600)
print("after getting ready: loading", r["load_duration"] / 1e9, "s, reading",
      r["prompt_eval_duration"] / 1e9, "s of", r["prompt_eval_count"], "tokens")
helper.warm(CHATS, assistant.system_prompt(False), [], 8192)
cold = ollama.call("/api/chat", {**providers._ollama_body(CHATS, "Today is odd. " + system, [
    {"role": "user", "files": [], "text": "Say hello."}], helper.tools, 8192),
    "stream": False}, timeout=600)
print("without: reading", cold["prompt_eval_duration"] / 1e9, "s")
assert r["prompt_eval_duration"] < cold["prompt_eval_duration"] / 2, "it read everything again"
print("all good")
