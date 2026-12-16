# SPDX-License-Identifier: GPL-3.0-or-later
"""Disk cleanup (only when the person presses the button): downloaded models that weren't
used for a week or more. Brains that learned something (the Minecraft brain) are never
touched: they're the person's own, not a download."""

import time
from datetime import datetime

from . import config, ollama, remote

UNUSED_FOR = 7 * 24 * 3600


def _time(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def candidates(now=None, models=None):
    """[(name, size, days unused)] that can go."""
    now = now or time.time()
    if models is None and remote.active():
        return []  # (the models are on the home server, where other computers may use them)
    models = ollama.model_list() if models is None else models
    out = []
    keep = (config.load().get("diagnostics") or {}).get("ollama_name")
    for m in models:
        name = m.get("name") or m.get("model")
        if name == keep:
            continue                    # crash diagnostics uses it in the background
        last = config.last_used(name) or _time(m.get("modified_at"))
        if now - last >= UNUSED_FOR:
            out.append((name, int(m.get("size") or 0), int((now - last) // 86400)))
    return out


def clean(names):
    """Deletes the models; profiles that use one download it again when opened."""
    freed = 0
    gone = []
    for name, size, _ in names:
        try:
            ollama.delete(name)
        except ollama.OllamaError:
            continue
        freed += size
        gone.append(name)
    return gone, freed
