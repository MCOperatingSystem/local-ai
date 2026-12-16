# SPDX-License-Identifier: GPL-3.0-or-later
"""Crash diagnostics (off until the person picks a model for it): watches Minecraft's game
folders for new crash reports, has a small local model read the important part, and shows a
desktop notification with what broke and how to fix it. Runs in the bridge service, so it
works without the window open. Nothing leaves the computer."""

import glob
import json
import os
import re
import subprocess
import time

from . import config, ollama, paths

CHECK_EVERY = 15          # seconds between looks at the game folders
KEEP = 20                 # diagnoses kept for the window

SYSTEM = """You fix Minecraft crashes. You get the important part of a crash report or log
from a Minecraft (Java Edition, usually modded with Fabric) game that just crashed.
Answer in at most 3 short sentences, in plain words for someone who doesn't know modding:
1. what went wrong (name the mod, file or setting if the log shows it),
2. exactly what to do to fix it (e.g. remove or update a named mod, install a missing mod,
   use a different Java version, give the game more memory, update graphics drivers).
Only say what the log supports. If the log doesn't show the cause, say so and say which
file to share with someone who can help. No greetings, no lists, no markdown."""

# Lines that show a crash (the same signs the MC OS launcher's crash helper looks for).
CRASHED = re.compile(
    r"---- Minecraft Crash Report ----|#@!@# Game crashed!|Game crashed! Crash report saved to|"
    r"FormattedException|Incompatible mods found!|Mixin apply for mod .* failed|"
    r"Missing or unsupported mandatory dependencies|A mod crashed on startup!|"
    r"java\.lang\.OutOfMemoryError|Could not find required mod:|Mod resolution failed|"
    r"Exception in thread \"main\"|UnsupportedClassVersionError|"
    r"Error occurred during initialization of VM|Failed to create the GLFW window")
IMPORTANT = re.compile(
    r"Description:|Exception|Error|Caused by|Mixin|mod |Mod |requires|Missing|Incompatible|"
    r"conflict|Java|OpenGL|GL_|Suspected Mod|Operating System|Memory|^\s+- ", re.I)


def _dir():
    return os.path.join(paths.root(), "diagnostics")


# --- settings ------------------------------------------------------------------------------

def model():
    """(ollama name, label) of the diagnostics model, or None when it's off (the default)."""
    d = config.load().get("diagnostics") or {}
    return (d["ollama_name"], d.get("label") or d["ollama_name"]) if d.get("ollama_name") \
        else None


def turn_on(ollama_name, label):
    config.update(diagnostics={"ollama_name": ollama_name, "label": label})
    mark_all_seen()          # only crashes from now on, not old ones


def turn_off():
    config.update(diagnostics=None)


# --- finding crashes -----------------------------------------------------------------------

def game_dirs(home=None):
    """Minecraft game folders: Prism Launcher instances (used by the MC OS launcher, normal
    or Flatpak install) and the plain ~/.minecraft."""
    home = home or os.path.expanduser("~")
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    prism = [os.path.join(data, "PrismLauncher"),
             os.path.join(home, ".var", "app", "org.prismlauncher.PrismLauncher", "data",
                          "PrismLauncher")]
    out = [os.path.join(home, ".minecraft")]
    for p in prism:
        for inst in sorted(glob.glob(os.path.join(p, "instances", "*"))):
            for sub in (".minecraft", "minecraft"):
                if os.path.isdir(os.path.join(inst, sub)):
                    out.append(os.path.join(inst, sub))
    return [d for d in out if os.path.isdir(d)]


def _instance_name(game_dir):
    parent = os.path.dirname(game_dir)
    return os.path.basename(parent) if os.path.basename(os.path.dirname(parent)) == \
        "instances" else "Minecraft"


def crash_files(home=None):
    """[(path, kind, instance)]: crash reports, Java crash files, and latest.log when it ends
    in a crash."""
    out = []
    for d in game_dirs(home):
        name = _instance_name(d)
        for f in glob.glob(os.path.join(d, "crash-reports", "crash-*.txt")):
            out.append((f, "report", name))
        for f in glob.glob(os.path.join(d, "hs_err_pid*.log")):
            out.append((f, "java", name))
        latest = os.path.join(d, "logs", "latest.log")
        if os.path.isfile(latest):
            out.append((latest, "log", name))
    return out


def _seen_path():
    return os.path.join(_dir(), "seen.json")


def _load_seen():
    try:
        with open(_seen_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_seen(seen):
    os.makedirs(_dir(), exist_ok=True)
    with open(_seen_path(), "w") as f:
        json.dump(seen, f)


def _stamp(path):
    try:
        st = os.stat(path)
        return f"{st.st_mtime:.0f}:{st.st_size}"
    except OSError:
        return None


def mark_all_seen(home=None):
    _save_seen({f: _stamp(f) for f, _, _ in crash_files(home)})


def read(path, limit=2_000_000):
    try:
        with open(path, errors="replace") as f:
            f.seek(max(0, os.path.getsize(path) - limit))
            return f.read()
    except OSError:
        return ""


def log_crashed(text):
    """latest.log: True if this run ended in a crash rather than the player quitting."""
    if CRASHED.search(text):
        # a crash that also wrote a crash report is handled through the report
        return "Crash report saved to" not in text
    if "Stopping!" in text:
        return False
    tail = text.splitlines()[-40:]
    return any(re.search(r"/(ERROR|FATAL)\]|Exception|^\s+at ", t) for t in tail)


def new_crashes(home=None):
    """Crash files that appeared or changed since the last look (and remembers them)."""
    seen = _load_seen()
    found = []
    for path, kind, inst in crash_files(home):
        stamp = _stamp(path)
        if stamp is None or seen.get(path) == stamp:
            continue
        seen[path] = stamp
        if kind == "log":
            if time.time() - os.path.getmtime(path) < 5:
                del seen[path]          # still being written: look again next time
                continue
            if not log_crashed(read(path)):
                continue
        found.append((path, kind, inst))
    _save_seen(seen)
    return found


def excerpt(text, limit=6000):
    """The part a model needs: the top of a crash report, the error and 'Caused by' lines
    with a few lines of stack, and mod or system lines that look relevant."""
    lines = text.splitlines()
    keep, i = [], 0
    for n, line in enumerate(lines):
        if n < 12 or IMPORTANT.search(line):
            keep.append(line)
            i = 4                       # a few lines of stack after an important line
        elif i > 0 and line.strip().startswith("at "):
            keep.append(line)
            i -= 1
    out = "\n".join(dict.fromkeys(keep))
    if len(out) > limit:
        out = out[:limit // 2] + "\n...\n" + out[-limit // 2:]
    return out


# --- diagnosing ----------------------------------------------------------------------------

def diagnose(name, text, chat=None):
    chat = chat or ollama.chat
    msg = chat(name, [{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": excerpt(text)}], ctx=8192, timeout=300)
    return re.sub(r"\s+", " ", (msg.get("content") or "").strip())


def history():
    try:
        with open(os.path.join(_dir(), "history.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _remember(entry):
    h = [entry] + history()
    os.makedirs(_dir(), exist_ok=True)
    with open(os.path.join(_dir(), "history.json"), "w") as f:
        json.dump(h[:KEEP], f, indent=1)


def notify(title, body, path):
    """A desktop notification; clicking "Open crash report" opens the file."""
    try:
        p = subprocess.Popen(
            ["notify-send", "-a", "Local AI", "-i", "applications-science", "-u", "normal",
             "-A", "open=Open crash report", "-w", title, body],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return

    def wait():
        out = p.communicate()[0] or ""
        if p.returncode not in (0, None) and not out.strip():
            # older notify-send without buttons: a plain notification
            subprocess.run(["notify-send", "-a", "Local AI", "-i", "applications-science",
                            title, body], stderr=subprocess.DEVNULL)
        elif out.strip() == "open":
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    import threading
    threading.Thread(target=wait, daemon=True).start()


def check_once(home=None, chat=None, notify=notify):
    """One look: diagnoses new crashes when diagnostics are on. Returns the new entries."""
    m = model()
    if not m:
        return []
    done = []
    for path, kind, inst in new_crashes(home):
        try:
            if chat is None:
                ollama.start()
            fix = diagnose(m[0], read(path), chat)
            config.touch_model(m[0])
        except ollama.OllamaError as e:
            fix = f"Local AI couldn't read this crash ({e})."
        if not fix:
            continue
        entry = {"time": time.time(), "instance": inst, "file": path, "kind": kind, "fix": fix}
        _remember(entry)
        notify(f"Minecraft crashed ({inst})", fix, path)
        done.append(entry)
    return done


def watch(stop=lambda: False):
    """The bridge service runs this in the background."""
    while not stop():
        try:
            check_once()
        except Exception as e:  # noqa: BLE001  (never take the bridge down)
            print(f"diagnostics: {e}", flush=True)
        time.sleep(CHECK_EVERY)
