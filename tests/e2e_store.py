#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The smallest model people get, asked for apps from the MCOS Store and for updates. Run by CI,
needs internet. The Store itself is real, only installing is left out."""

import os
import sys
import tempfile
import urllib.request

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, connections, ollama, overseers, store, web  # noqa: E402

lib = tempfile.mkdtemp()
urllib.request.urlretrieve("https://raw.githubusercontent.com/Kinggregv2/MCOS-store/main/src/"
                           "mcos_store_catalog.py", os.path.join(lib, "mcos_store_catalog.py"))
open(os.path.join(lib, "mcos-store-helper"), "w").close()
store.LIB, store.HELPERS = lib, (lib,)
cat = store._catalog()
cat.save_list(cat.catalog(), None, [])
print(store.listing())
store.install = lambda cat, app, *_: f"{app['name']} is now installed (version 1.0)."
store.update_all = lambda *_: "The system was checked just now, and there was nothing new for it."
assistant.find_app = lambda name: None
web.search = lambda q: [("MCO Store", "https://mcostore.com", "Vehicle parts and accessories")]

CHATS = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M"
ollama.start(print)
assert ollama.pull(CHATS), "pull failed"
wrong = []
for text, tool, app in (
        ("open the mcos store and downoad opendex", "mcos_store_install", "opendex"),
        ("install worldpainter", "mcos_store_install", "worldpainter"),
        ("can you get me the youtube downloader from the mcos store", "mcos_store_install", "yt-downloader"),
        ("what apps are in the mcos store?", None, ""),
        ("update my computer", "update_computer", ""),
        ("what's 2+2?", "", "")):
    ai = assistant.Assistant(lambda req: "once", auto=True)
    ai.oversee = lambda action: overseers.Decision(True, "", "", [])
    run, calls = ai.run, []

    def note(name, args, run=run, calls=calls):
        calls.append((name, args))
        if name in ("run_command", "open_on_screen"):      # nothing real on this computer
            return "Opened." if name == "open_on_screen" else "exit code 0", False
        return run(name, args)
    ai.run = note
    msgs = [{"role": "user", "files": [], "text": text}]
    ai.ask(connections.LOCAL, CHATS, assistant.system_prompt(False), msgs, lambda kind, data: None,
           ctx=8192)
    print("asked:", text, "->", calls, "|", msgs[-1]["text"][:300], flush=True)
    did = [n for n, _ in calls]
    ok = "web_search" not in did and "microsoft store" not in msgs[-1]["text"].lower()
    if tool:
        ok = ok and any(n == tool and (not app or (store.pick(cat.catalog(), args.get("app"))[0] or {}
                                                   ).get("name", "").lower() == app)
                        for n, args in calls)
    elif tool is None:
        ok = ok and "opendex" in msgs[-1]["text"].lower()
    else:
        ok = ok and not calls
    if not ok:
        wrong.append(text)
assert not wrong, wrong
print("all good")
