#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A real small Gemma manages, and two real coders (another model) make a program of two files together, both at
the same time in one runner. Run by CI, needs internet."""

import os
import subprocess
import sys
import tempfile
import time

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, config, connections, crew, fit, ollama, overseers, remote, vm  # noqa: E402

BOSS, CODER = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M", "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M"
overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own
vm.possible = lambda: False       # (e2e_coding.py has the safe computer)
remote.switch(False)
fit.RAM_RESERVED = 2 * fit.GB     # there's no desktop and no browser here
ollama.start(print)
for m, name in ((BOSS, "Gemma 4 E2B"), (CODER, "Qwen3 4B")):
    assert ollama.pull(m), "pull failed"
    config.save_profile({"use": "chat", "ctx": 16384, "home": False, "ollama_name": m, "model_label": name})
assert crew.manager() == BOSS
began = time.monotonic()


def ai(name=""):
    return assistant.Assistant(lambda req: "once", auto=True)


def tell(kind, data):
    print(f"  {time.monotonic() - began:4.0f} s", str((kind, data))[:700], flush=True)


def go(n):
    folder = os.path.join(HOME, f"prices{n}")
    os.makedirs(folder)
    lead, msgs = ai(), [{"role": "user", "files": [], "text":
                         f"Have 2 coders make this together in the folder {folder}: tax.py with a function add_tax(price) "
                         "that returns the price plus 20 percent, and show.py with a function show(price) that returns the "
                         "price as a text with a dollar sign and two decimals, like $3.50."}]
    c = crew.Crew(lead, connections.LOCAL, BOSS, {}, ai, lambda *e: tell(*e), lambda: False)
    try:
        lead.ask(connections.LOCAL, BOSS, assistant.system_prompt(False) + c.about(c.lead), msgs,
                 lambda k, d: k in ("call", "result", "message") and tell(k, d), 16384, c.stream(c.lead))
    finally:
        c.close()
        ollama.stop_crew()            # like the window
    print("answer:", msgs[-1]["text"], "| at a time:", c.runner, flush=True)
    agents = c.members[1:]
    assert len(agents) >= 2 and {m.model for m in agents} == {CODER}, [m.model for m in agents]
    assert c.runner and c.runner > 1, "they took turns"
    r = subprocess.run([sys.executable, "-c", "from tax import add_tax\nfrom show import show\n"
                        "print(round(add_tax(10), 2), show(3.5))"], cwd=folder, capture_output=True, text=True)
    print("really gives:", r.stdout, r.stderr[-300:], flush=True)
    return r.stdout.split() in (["12.0", "$3.50"], ["12", "$3.50"])


for n in range(2):
    try:
        if go(n):
            break
    except AssertionError as e:
        print("no:", e, flush=True)
else:
    sys.exit("they didn't manage it")
ollama.stop_crew()
print("good")
