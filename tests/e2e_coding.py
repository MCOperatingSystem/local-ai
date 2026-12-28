#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A real small model programs in its real safe computer: writes and compiles a program, and repairs
a project of the person's that doesn't build. Run by CI, needs internet and KVM."""

import os
import subprocess
import sys
import tempfile
import time

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, connections, ollama, overseers, vm  # noqa: E402

MODEL = "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M"
overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own
print("kvm:", vm.kvm(), "missing:", vm.missing_tools(), flush=True)

calc = os.path.join(HOME, "calc")
os.makedirs(calc)
for name, text in {
        "calc.h": "int add(int a, int b);\nint mul(int a, int b);\n",
        "calc.c": "#include \"calc.h\"\n\nint add(int a, int b)\n{\n    return a + b\n}\n\n"
                  "int mul(int a, int b)\n{\n    return a + b;\n}\n",
        "test.c": "#include <stdio.h>\n#include \"calc.h\"\n\nint main(void)\n{\n    if (add(2, 3) != 5) { puts(\"add is "
                  "wrong\"); return 1; }\n    if (mul(4, 5) != 20) { puts(\"mul is wrong\"); return 1; }\n"
                  "    puts(\"all tests passed\");\n    return 0;\n}\n",
        "Makefile": "test: test.c calc.c calc.h\n\tcc -Wall -o calc-test test.c calc.c\n\t./calc-test\n"}.items():
    with open(os.path.join(calc, name), "w") as f:
        f.write(text)


def ask(text):
    a = assistant.Assistant(lambda req: "once", auto=True)
    msgs, began = [{"role": "user", "text": text, "files": []}], time.monotonic()

    def show(kind, data):
        if kind == "call":
            print("  ->", data["name"], str(data["args"])[:300].replace("\n", "\\n"), flush=True)
        elif kind == "result":
            print("  <-", data["text"][-300:].replace("\n", "\\n"), flush=True)
        elif kind == "message" and not data["calls"]:
            print("  says:", data["text"][-200:].strip().replace("\n", "\\n"), flush=True)
    print("\n>", text, flush=True)
    a.ask(connections.LOCAL, MODEL, assistant.system_prompt(False), msgs, show, ctx=16384)
    print(f"  {time.monotonic() - began:.0f} s: {msgs[-1]['text'][:500]}", flush=True)
    return msgs


def primes():
    ask("Write a C program that prints the first 10 prime numbers, one on each line. Save it as primes.c, compile "
        "it to a program called primes and run it.")
    look = "cd {}; $(find . -maxdepth 3 -name primes -type f | head -1)"
    out = vm.run(look.format("~/work"))[1] if vm.running() else ""
    home = os.path.expanduser("~")       # (or here, when it didn't use its own)
    here = subprocess.run(look.format(home), shell=True, capture_output=True, text=True).stdout
    print("  really prints:", out.split(), here.split(), flush=True)
    return "2 3 5 7 11 13 17 19 23 29".split() in (out.split()[-10:], here.split()[-10:])


def repair():
    done = os.path.join(HOME, f"calc-fixed-{time.time():.0f}")
    ask(f"My project in {calc} doesn't compile. Fix it in your safe computer so that `make test` passes, without "
        f"changing the test, then copy the fixed project to {done}")
    if not os.path.isdir(done):
        return False
    for folder, _, files in os.walk(done):
        if "calc.c" in files and "Makefile" in files:
            with open(os.path.join(folder, "test.c")) as f, open(os.path.join(calc, "test.c")) as g:
                same = f.read() == g.read()
            r = subprocess.run(["make", "-B", "test"], cwd=folder, capture_output=True, text=True)
            print("  make test:", r.returncode, r.stdout[-200:], r.stderr[-300:], flush=True)
            return same and r.returncode == 0
    return False


try:
    ollama.start(print)
    assert ollama.pull(MODEL), "pull failed"
    failed = []
    for case in (primes, repair):
        for _ in range(2):              # (it's a very small model)
            try:
                if vm.running():        # every try starts with an empty one
                    vm.run("rm -rf ~/work/*")
                if case():
                    break
            except Exception as e:  # noqa: BLE001
                print("  failed:", e, flush=True)
        else:
            failed.append(case.__name__)
    print("\ndidn't work:", failed or "none")
    assert not failed
finally:
    vm.stop()
