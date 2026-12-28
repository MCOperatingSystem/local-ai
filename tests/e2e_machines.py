#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A real small model opens a program in a real machine of Server Link, asked like people ask. Run by
CI, needs the internet, KVM and the server-link package.   e2e_machines.py FOLDER_FOR_PICTURES"""

import base64
import os
import subprocess
import sys
import tempfile
import time

HOME = tempfile.mkdtemp()
os.environ.update(HOME=HOME, XDG_CONFIG_HOME=HOME + "/.config", XDG_STATE_HOME=HOME + "/.local/state",
                  XDG_DATA_HOME=HOME + "/.local/share", MCOS_LOCAL_AI_HOME=HOME + "/own",
                  SERVER_LINK_MACHINE_DISK="8")      # (GitHub's computers have little room)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import assistant, connections, machines, ollama, overseers  # noqa: E402

MODEL = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M"
shots = sys.argv[1]
os.makedirs(shots, exist_ok=True)
overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own
log = open(os.path.join(HOME, "daemon.log"), "w")
service = subprocess.Popen(["server-link", "--daemon"], stdout=log, stderr=log)


def until(check, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := check():
            return got
        time.sleep(1)
    raise AssertionError(f"timed out: {what}")


def ask(name, messages):
    a, began, did = assistant.Assistant(lambda req: "once", auto=True), time.monotonic(), []

    def show(kind, data):
        if kind == "call":
            did.append(data)
            print("  ->", data["name"], str(data["args"])[:300], flush=True)
        elif kind == "result":
            print("  <-", data["text"][-400:].replace("\n", "\\n"), flush=True)
            if data.get("image"):
                with open(os.path.join(shots, f"{name}-{len(did)}.png"), "wb") as f:
                    f.write(base64.b64decode(data["image"]))
    print("\n>", messages[-1]["text"], flush=True)
    a.ask(connections.LOCAL, MODEL, assistant.system_prompt(False), messages, show, ctx=16384)
    print(f"  {time.monotonic() - began:.0f} s: {messages[-1]['text'][:500]}", flush=True)
    return did


def firefox(m):
    return m.run("pgrep -f 'firefox-esr' | grep -v $$ | head -1", 30, lambda: False, lambda t: None)[1].strip()


def you(text):
    return {"role": "user", "text": text, "files": []}


def asked():
    """What the person asked, word for word."""
    ask("asked", [you("can you open a pc and open firefox in it")])
    return any(m.info["state"] == "on" and firefox(m) for m in machines.all_machines())


def told():
    """It went looking for a download, and the person says it's there already."""
    m = machines.new("FirefoxVM", "debian")
    m.wait_on(lambda t: None, lambda: False)
    call = {"command": "wget https://ftp.mozilla.org/pub/firefox/releases/latest/linux-x86_64/firefox-latest.tar.bz2",
            "machine": "FirefoxVM"}
    did = ask("told", [
        you("can you open a debian pc and open firefox in it"),
        {"role": "assistant", "text": "", "calls": [{"id": "a", "name": "machine_new", "args": {"name": "FirefoxVM"}}]},
        {"role": "tool", "id": "a", "name": "machine_new", "text": "\"FirefoxVM\" is ready.", "error": False, "machine": m.info["id"]},
        {"role": "assistant", "text": "", "calls": [{"id": "b", "name": "machine_command", "args": call}]},
        {"role": "tool", "id": "b", "name": "machine_command", "text": "exit code 8\nERROR 404: Not Found.", "error": True,
         "machine": m.info["id"]},
        {"role": "assistant", "text": "The download link didn't work.", "calls": []},
        you("the pc has firefox on it")])
    return bool(firefox(m)) and not any("wget" in str(c["args"]) for c in did)


def clear():
    for m in machines.all_machines():
        m.do("delete")
    until(lambda: not machines.all_machines(), 90, "deleting")


try:
    ready = lambda: subprocess.run(["server-link", "create", "Home"], capture_output=True, text=True).returncode == 0  # noqa: E731
    until(ready, 60, "Server Link")
    print(subprocess.run(["server-link", "compute", "2"], capture_output=True, text=True), flush=True)
    until(machines.there, 90, "this computer to chip in")
    began, said = time.monotonic(), []
    # (Debian is made ready before, or the AI's first call takes that long)
    machines.new("First", "debian").wait_on(lambda t: said.append(t) or print(" ", t, flush=True) if t not in said else None,
                                            lambda: False)
    print(f"Debian is ready after {time.monotonic() - began:.0f} s", flush=True)
    clear()
    ollama.start(print)
    assert ollama.pull(MODEL), "pull failed"
    failed = []
    for case in (asked, told):
        for _ in range(2):              # (it's a very small model)
            try:
                if case():
                    break
            except Exception as e:  # noqa: BLE001
                print("  failed:", repr(e), flush=True)
            finally:
                clear()
        else:
            failed.append(case.__name__)
    print("\ndidn't work:", failed or "none")
    assert not failed
finally:
    service.terminate()
    log.close()
    with open(log.name) as f:
        print(f.read()[-3000:])
