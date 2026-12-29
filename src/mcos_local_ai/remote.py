# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the own models run: on this computer or on the home PC (the switch at the top left).

The home PC is one connected in MCOS AI (home.py), or one an older Server Link passes on, which
writes ~/.config/server-link/local-ai.json:
  {"server": ID, "name": "Home server", "host": "127.0.0.1:11436", "specs": {…}}
"specs" is the home PC's hardware, so the model choice fits it, not this computer."""

import contextlib
import contextvars
import json
import os

from . import config, hardware


def _path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "server-link", "local-ai.json")


_here = contextvars.ContextVar("here", default=None)     # True: this computer. Or a place's record


@contextlib.contextmanager
def here():
    """Inside this, for this thread, there is no home PC."""
    token = _here.set(True)
    try:
        yield
    finally:
        _here.reset(token)


@contextlib.contextmanager
def at(record):
    """Inside this, for this thread, the own models run there (one of places()), or on this computer
    for None. So the AIs of a team can run in different places at once."""
    token = _here.set(record or True)
    try:
        yield
    finally:
        _here.reset(token)


def active():
    """The home PC's record, or None when the models run on this computer."""
    now = _here.get()
    if now:
        return None if now is True else now
    return None if config.load().get("ai_where") == "here" else linked()


def switch(home):
    config.update(ai_where="home" if home else "here")


def linked():
    """The home PC's record, whether it's in use now or not."""
    return next(iter(places()), None)


def places():
    """Every other computer whose AI can be used here: the home PC and Server Link's connected AI."""
    if os.environ.get("MCOS_OLLAMA_HOST"):
        return []    # (set by hand: that wins)
    from . import home
    d = home.link()
    mine = d and {**d, "host": d["url"].split("//")[1], "own": True}
    return [r for r in (mine, _server_link()) if r]


def computers():
    """places(), and every other computer in the Server Link network that shares its AI: for a team of
    AIs, which can use them all at once."""
    out = places()
    if os.environ.get("MCOS_OLLAMA_HOST"):
        return out
    have = {r.get("server") for r in out} - {None}
    try:
        with open(os.path.join(os.path.dirname(_path()), "ai-computers.json")) as f:
            rows = json.load(f)["computers"]
        return out + [r for r in rows if r["server"] not in have and ":" in r["host"]]
    except (OSError, ValueError, KeyError, TypeError):
        return out


def servers():
    """The computers in the person's Server Link network that share their AI: where a private chat may run
    when they pick one. Each address belongs to exactly that computer, over Server Link's encryption."""
    if os.environ.get("MCOS_OLLAMA_HOST"):
        return []
    try:
        with open(os.path.join(os.path.dirname(_path()), "ai-computers.json")) as f:
            rows = json.load(f)["computers"]
        return [r for r in rows if r["server"] and r["name"] and r["host"].startswith("127.0.0.1:") and not foreign(r)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def server(sid):
    """That computer's record as it is now, or None when its AI isn't on."""
    return next((r for r in servers() if r["server"] == sid), None)


def private_ok():
    """Whether a private chat may be answered where the models run now: on this computer, or on the server
    that was picked for it."""
    r = active()
    return r is None or not r.get("own") and any(
        (r.get("server"), r.get("host")) == (s["server"], s["host"]) for s in servers())


def key(record):
    """What tells one place from the others, also after its address changed."""
    from . import home
    return "home:" + home.cert_id(record["cert"]) if record.get("own") else \
        f"link:{record.get('server') or record['host']}"


def foreign(record):
    """Whether the person said that this is someone else's computer. An AI there is watched like
    one at a company: its owner could see what it reads and change what it answers."""
    others = config.load().get("others_pcs")
    return bool(others) and key(record) in others


def set_foreign(record, on):
    rest = [k for k in config.load().get("others_pcs") or [] if k != key(record)]
    config.update(others_pcs=rest + [key(record)] * on)


def _server_link():
    try:
        with open(_path()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("host"), str) or ":" not in data["host"]:
        return None
    return data


def name():
    r = active()
    return (r or {}).get("name") or "your home PC"


def specs():
    """The home server's hardware as Local AI's Specs, or None."""
    r = active()
    s = (r or {}).get("specs")
    if not isinstance(s, dict):
        return None
    try:
        gpus = [hardware.Gpu(name=g.get("name", ""), vram=int(g.get("vram") or 0),
                             vendor=g.get("vendor", "other"), dedicated=bool(g.get("dedicated")))
                for g in s.get("gpus") or [] if isinstance(g, dict)]
        return hardware.Specs(ram_total=int(s.get("ram_total") or 0), ram_available=int(s.get("ram_available") or 0),
                              cpu_name=str(s.get("cpu_name") or ""), cpu_threads=int(s.get("cpu_threads") or 1),
                              cpu_flags=set(s.get("cpu_flags") or []), gpus=gpus,
                              disk_free=int(s.get("disk_free") or 0), kvm=hardware.detect_local_kvm())
    except (TypeError, ValueError):
        return None
