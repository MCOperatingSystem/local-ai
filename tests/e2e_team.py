#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Two real small models in one chat: the lead has the other one look something up in a file and
gets the answer back. Run by CI, needs internet."""

import os
import sys
import tempfile

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, connections, ollama, overseers, remote, team  # noqa: E402

LEAD, MATE = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M", "granite4:micro"
overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own
folder = tempfile.mkdtemp()
with open(os.path.join(folder, "garden.txt"), "w") as f:
    f.write("Tomatoes: 14 plants\nPumpkins: 3 plants\n")
remote.switch(False)
ollama.start(print)
for m in (LEAD, MATE):
    assert ollama.pull(m), "pull failed"


def ai(name=""):
    return assistant.Assistant(lambda req: None, auto=True)


good = 0
for n in range(3):
    lead, said = ai(), []
    t = team.Team(lead, connections.LOCAL, LEAD, [["local", MATE, "here"]], ai,
                  lambda *e: (said.append(e[1]), print("  ", str(e)[:300], flush=True)), lambda: False, {})
    msgs = [{"role": "user", "files": [], "text":
             f"Have your teammate read {folder}/garden.txt and tell you how many tomato plants there are. Don't "
             "read it yourself. Then tell me the number."}]
    try:
        lead.ask(connections.LOCAL, LEAD, assistant.system_prompt(False) + t.about(t.lead), msgs, lambda *e: None, ctx=16384)
    finally:
        t.close()
    print("answer:", msgs[-1]["text"], flush=True)
    did = {c["name"] for m in msgs if m["role"] == "assistant" for c in m["calls"]}
    good += "14" in msgs[-1]["text"] and "team_send" in did and "read_file" not in did and \
        any(what == "message" and name != t.lead.name for name, what, _ in said)
print(f"{good} of 3")
assert good >= 2
