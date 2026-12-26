# SPDX-License-Identifier: GPL-3.0-or-later
"""Things the assistant makes that open beside the chat: small apps and games, charts and diagrams,
documents. Each keeps all its versions, in a folder of its own.

An app runs in a browser of its own without internet (artifact_panel.py), so what's typed into it
can't leave the computer, whoever wrote it. Chart.js and Mermaid come with MCOS AI."""

import json
import os
import re
import shutil
import threading
import time
import uuid

from . import connections, paths

KINDS = {"app": ".html", "diagram": ".mmd", "svg": ".svg", "document": ".md", "code": ".txt"}
_lock = threading.RLock()


def folder():
    return os.path.join(paths.root(), "artifacts")


def _dir(aid):
    if not re.fullmatch(r"[0-9a-f]{12}", str(aid)):
        raise ValueError("no such artifact")
    return os.path.join(folder(), aid)


def load(aid):
    try:
        with open(os.path.join(_dir(aid), "about.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def every(chat=None):
    """The newest first. chat: only this chat's."""
    try:
        rows = [a for a in map(load, os.listdir(folder())) if a and (chat is None or a.get("chat") == chat)]
    except (OSError, ValueError):
        return []
    return sorted(rows, key=lambda a: -a["updated"])


def find(title, chat=None):
    """By its title: this chat's first, then any other."""
    want = title.strip().lower()
    return next((a for rows in (every(chat) if chat else [], every()) for a in rows
                 if a["title"].lower() == want), None)


def tidy(kind, text):
    """What small models wrap around the content."""
    m = re.fullmatch(r"\s*```[\w-]*\n(.*?)\n?```\s*", text, re.S)
    text = m.group(1) if m and kind != "document" else text
    if kind == "app":
        if not re.search(r"<\w+", text):
            raise ValueError("an app is one complete HTML page")
        text = re.sub(r"(<script\b[^>]*\bsrc\s*=\s*[\"'])[^\"']*\bchart(?:\.umd)?(?:\.min)?\.js[^\"']*([\"'])",
                      r"\1/lib/chart.js\2", text, flags=re.I)
        text = re.sub(r"(<script\b[^>]*\bsrc\s*=\s*[\"'])[^\"']*npm/chart\.js[^\"']*([\"'])",
                      r"\1/lib/chart.js\2", text, flags=re.I)
        text = re.sub(r"(<script\b[^>]*\bsrc\s*=\s*[\"'])[^\"']*\bmermaid(?:\.min)?\.js[^\"']*([\"'])",
                      r"\1/lib/mermaid.js\2", text, flags=re.I)
        # a file that isn't here can't load; the check of it (integrity) would stop ours too
        text = re.sub(r"\s(?:integrity|crossorigin)=([\"']).*?\1", "", text)
    if kind == "svg" and "<svg" not in text:
        raise ValueError("this isn't an SVG")
    return text


def write(title, kind, text, chat=None, home=False, aid=None):
    """A new one, or a new version of the one with this title in this chat."""
    if kind not in KINDS:
        raise ValueError(f"kind is one of: {', '.join(KINDS)}")
    text = tidy(kind, text)
    if not text.strip():
        raise ValueError("it's empty")
    with _lock:
        a = load(aid) if aid else next((a for a in every(chat) if chat and a["title"].lower() == title.strip().lower()),
                                       None)
        if a is None:
            a = {"id": uuid.uuid4().hex[:12], "title": title.strip()[:120] or "Untitled", "chat": chat, "versions": 0}
        a.update(kind=kind, versions=a["versions"] + 1, updated=time.time(), home=bool(home or a.get("home")))
        os.makedirs(_dir(a["id"]), exist_ok=True)
        with open(os.path.join(_dir(a["id"]), f"{a['versions']}.txt"), "w", encoding="utf-8") as f:
            f.write(text)
        connections.write_private(os.path.join(_dir(a["id"]), "about.json"), a)
        return a


def read(a, version=None):
    with open(os.path.join(_dir(a["id"]), f"{int(version or a['versions'])}.txt"), encoding="utf-8") as f:
        return f.read()


def edit(a, old, new):
    text = read(a)
    n = text.count(old) if old else 0
    if n != 1:
        raise ValueError(f"the old text is in it {n} times; it has to be there exactly once. Nothing was changed")
    return write(a["title"], a["kind"], text.replace(old, new), a.get("chat"), a.get("home"), a["id"])


def delete(aid):
    shutil.rmtree(_dir(aid), ignore_errors=True)
