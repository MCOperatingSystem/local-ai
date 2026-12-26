#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Talking on Windows and Mac for real (run by CI, downloads 0.65 GB): the voice says something, and
the part that hears writes it down. Give the built app, and its own parts do it."""

import array
import os
import sys
import tempfile
import threading
import time

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import osdep, voice  # noqa: E402

if len(sys.argv) > 1:
    program = os.path.abspath(sys.argv[1])
    assert os.path.exists(program), program
    osdep.module = lambda name: [program, "-m", "mcos_local_ai." + name]

print("language:", voice.language())
voice.install(lambda text, part: None)
assert voice.ready()
r = voice._ask(do="say", text="Please add milk and three eggs to my shopping list.", voice="en", speaker=0)
pcm = array.array("h", voice.base64.b64decode(r["sound"]))
step = r["rate"] / voice.RATE
heard = voice.hear(array.array("h", (pcm[int(i * step)] for i in range(int(len(pcm) / step)))).tobytes())
print("heard:", heard)
assert "milk" in heard.lower() and "eggs" in heard.lower()


def sounds():
    """These machines have no microphone and mostly no speakers: it has to say so, not hang or crash."""
    end = time.monotonic() + 3
    try:
        print("recorded:", len(voice.record(lambda: time.monotonic() > end) or b""), "bytes")
    except voice.VoiceError as e:
        print("microphone:", e)
        assert "Traceback" not in str(e) and "Error" not in str(e), e


t = threading.Thread(target=sounds, daemon=True)
t.start()
t.join(30)
print("still waiting for the microphone (a Mac asks the person first)" if t.is_alive() else "microphone checked")
assert not t.is_alive() or osdep.MAC
player = voice.subprocess.run(voice._player(r["rate"]), input=pcm.tobytes(), capture_output=True, timeout=60)
print("speakers:", player.returncode, player.stderr.decode(errors="replace"))
assert b"Traceback" not in player.stderr
voice.stop()
sys.stdout.flush()
os._exit(0)
