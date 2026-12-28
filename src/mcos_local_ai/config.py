# SPDX-License-Identifier: GPL-3.0-or-later
"""The person's choices: what the AI is for, and which model was picked."""

import functools
import json
import os
import threading
import uuid

from . import paths

_lock = threading.RLock()


def _alone(change):
    """Reads, changes and saves in one go: a download and the window both save settings."""
    @functools.wraps(change)
    def run(*a, **kw):
        with _lock:
            return change(*a, **kw)
    return run


def load():
    try:
        with open(paths.settings()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data):
    os.makedirs(paths.root(), exist_ok=True)
    tmp = f"{paths.settings()}.{uuid.uuid4().hex[:8]}.tmp"       # (another process may save too)
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, paths.settings())


@_alone
def update(**kw):
    data = load()
    data.update(kw)
    save(data)
    return data


@_alone
def remember_model(name):
    """Models Local AI downloaded (removed again on uninstall if the person wants)."""
    data = load()
    pulled = data.setdefault("pulled", [])
    if name not in pulled:
        pulled.append(name)
    save(data)


# --- profiles: several setups side by side (Homework, Coding, Minecraft, ...) ---------------

PROFILE_KEYS = ("use", "prefer", "ctx", "model_id", "ollama_name", "model_label", "folder",
                "helper_ollama_name", "helper_label", "engine", "where", "agentic", "home", "server")
DEFAULT_NAMES = {"chat": "Chat", "coding": "Coding", "coding_local": "Coding on this PC", "writing": "Writing",
                 "learning": "Homework", "game": "Minecraft",
                 "support": "Private talk", "computer": "Browser helper"}


def _migrate(data):
    """Version 0.0.1 kept one setup at the top level: that becomes the first profile."""
    if "profiles" not in data and data.get("ollama_name"):
        p = {k: data.pop(k) for k in PROFILE_KEYS if k in data}
        p["id"] = "p1"
        p["name"] = DEFAULT_NAMES.get(p.get("use"), "My AI")
        data["profiles"], data["active"] = [p], "p1"
    data.setdefault("profiles", [])
    return data


def profiles():
    return _migrate(load())["profiles"]


def is_private(p):
    return bool(p) and p.get("use") == "support"


def visible():
    """Profiles shown in the list. Private chats aren't: they open only with their
    passphrase, so nobody looking at the app can tell one exists."""
    return [p for p in profiles() if not is_private(p)]


def private():
    return [p for p in profiles() if is_private(p)]


def start_profile():
    """The profile the app opens with: the active one, never a private chat."""
    a = active()
    if not is_private(a):
        return a
    v = visible()
    return v[0] if v else None


def profile(pid):
    return next((p for p in profiles() if p["id"] == pid), None)


def active():
    data = _migrate(load())
    ps = data["profiles"]
    return next((p for p in ps if p["id"] == data.get("active")), ps[0] if ps else None)


def game_profile():
    """The profile games (the Minecraft AI mod) use: a Minecraft one, else the active one."""
    return next((p for p in profiles() if p.get("use") == "game"), None) or active()


@_alone
def save_profile(fields, pid=None):
    """Updates profile pid, or adds a new one; it becomes the active profile."""
    data = _migrate(load())
    ps = data["profiles"]
    p = next((x for x in ps if x["id"] == pid), None) if pid else None
    if p is None:
        n = 1
        while any(x["id"] == f"p{n}" for x in ps):
            n += 1
        base = DEFAULT_NAMES.get(fields.get("use"), "My AI")
        name, i = base, 2
        while any(x.get("name") == name for x in ps):
            name, i = f"{base} {i}", i + 1
        p = {"id": f"p{n}", "name": name}
        ps.append(p)
    p.update({k: v for k, v in fields.items() if k in PROFILE_KEYS or k == "name"})
    if not is_private(p):
        data["active"] = p["id"]     # a private chat is never left as the one that opens
    save(data)
    return p


@_alone
def set_active(pid):
    data = _migrate(load())
    if any(p["id"] == pid for p in data["profiles"]):
        data["active"] = pid
        save(data)


@_alone
def delete_profile(pid):
    data = _migrate(load())
    data["profiles"] = [p for p in data["profiles"] if p["id"] != pid]
    if data.get("active") == pid or not data["profiles"]:
        rest = [p for p in data["profiles"] if not is_private(p)]
        data["active"] = rest[0]["id"] if rest else None
    save(data)
    try:
        os.remove(chat_file(pid))
    except OSError:
        pass


def chat_file(pid):
    return os.path.join(paths.chats(), f"{pid}.json")


def load_chat(pid):
    try:
        with open(chat_file(pid)) as f:
            data = json.load(f)
        return data.get("messages", []), [tuple(x) for x in data.get("shown", [])]
    except (OSError, ValueError, TypeError, AttributeError):
        return [], []


def save_chat(pid, messages, shown):
    os.makedirs(paths.chats(), exist_ok=True)
    tmp = chat_file(pid) + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"messages": messages, "shown": shown}, f)
    os.replace(tmp, chat_file(pid))


# --- when each downloaded model was last used (for the disk cleanup) -------------------------

@_alone
def touch_model(*names):
    import time
    data = load()
    used = data.setdefault("last_used", {})
    for n in names:
        if n:
            used[n] = time.time()
    save(data)


def last_used(name):
    return load().get("last_used", {}).get(name)
