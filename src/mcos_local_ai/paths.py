# SPDX-License-Identifier: GPL-3.0-or-later
"""Where Local AI keeps things. Everything except the block marker is in the home folder."""

import os
import sys

APP_ID = "mcos-local-ai"
# Name of the app in the MCOS Store (= the GitHub repository's name).
STORE_NAME = "local-ai"
# Written (as root) when someone asks Local AI for "AI art": the app removes itself and this
# file stops it, the MCOS Store and the packages from installing it again.
BLOCK_DIR = os.environ.get("MCOS_BLOCK_DIR") or (
    os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MC OS", "blocked")
    if sys.platform == "win32" else
    os.path.expanduser("~/Library/Application Support/MC OS/blocked") if sys.platform == "darwin" else
    "/var/lib/mcos-blocked")
SHARE = os.path.join(sys._MEIPASS, "data") if getattr(sys, "frozen", False) else "/usr/share/mcos-local-ai"
LIB = "/usr/lib/mcos-local-ai"


def block_marker():
    return os.path.join(BLOCK_DIR, STORE_NAME)


def data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def cache_home():
    return os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")


def root():
    return os.environ.get("MCOS_LOCAL_AI_HOME") or os.path.join(data_home(), APP_ID)


def models():
    return os.path.join(root(), "models")


def runtime():
    """llama.cpp, when the system doesn't have it."""
    return os.path.join(root(), "llama.cpp")


def vm():
    return os.path.join(root(), "computer")


def settings():
    return os.path.join(root(), "settings.json")


def chats():
    return os.path.join(root(), "chats")


def catalog_cache():
    return os.path.join(root(), "catalog.json")


def projects():
    """Where files copied out of the AI's computer go."""
    return os.path.join(os.path.expanduser("~"), "Local AI projects")


def bundled(name):
    """A file shipped with the app (data/ when running from the source tree)."""
    for d in (SHARE, os.path.join(os.path.dirname(__file__), "..", "..", "data")):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return os.path.normpath(p)
    return None


def version():
    p = bundled("version")
    if p:
        with open(p) as f:
            return f.read().strip() or "dev"
    return "dev"
