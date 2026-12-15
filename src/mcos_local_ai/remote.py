# SPDX-License-Identifier: GPL-3.0-or-later
"""Running the models on a home server (Server Link, MCOperatingSystem/Server-Link).

When "Run Local AI on this server" is ticked in Server Link, it writes
~/.config/server-link/local-ai.json:
  {"server": ID, "name": "Home server", "host": "127.0.0.1:11436", "specs": {…}}
Server Link's agent passes 127.0.0.1:11436 on to Local AI's own Ollama on the server, and
"specs" is the server's hardware, so the model choice fits the server, not this computer."""

import json
import os

from . import hardware


def _path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "server-link", "local-ai.json")


def active():
    """The home server's record, or None when the models run on this computer."""
    if os.environ.get("MCOS_OLLAMA_HOST"):
        return None  # (set by hand: that wins)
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
    return (r or {}).get("name") or "your home server"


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
