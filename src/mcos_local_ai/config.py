# SPDX-License-Identifier: GPL-3.0-or-later
"""The person's choices: what the AI is for, and which model was picked."""

import json
import os

from . import paths


def load():
    try:
        with open(paths.settings()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data):
    os.makedirs(paths.root(), exist_ok=True)
    tmp = paths.settings() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, paths.settings())


def update(**kw):
    data = load()
    data.update(kw)
    save(data)
    return data


def remember_model(name):
    """Models Local AI downloaded (removed again on uninstall if the person wants)."""
    data = load()
    pulled = data.setdefault("pulled", [])
    if name not in pulled:
        pulled.append(name)
    save(data)
