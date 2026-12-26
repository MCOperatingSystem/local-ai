# SPDX-License-Identifier: GPL-3.0-or-later
"""What the assistant knows about the person in every chat: what they wrote about themselves in
Settings, and what it was told to remember or noticed. One file on this computer, shown and
changed in Settings.

What an AI at home remembered stays at home: online AIs only get what the person wrote in Settings
and what was remembered in a chat with an online AI. Searching old chats is for own AIs only.
Private chats have no part in any of this."""

import json
import os
import re
import threading
import time
import uuid

from . import chats, connections, paths

MOST = 60                     # things to remember; every one is read again in every chat
LONG = 300
_lock = threading.RLock()


def _file():
    return os.path.join(paths.root(), "memory.json")


def load():
    try:
        with open(_file()) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {"on": d.get("on") is not False, "about": str(d.get("about") or ""), "items": d.get("items") or []}


def _change(fn):
    with _lock:
        d = load()
        out = fn(d)
        connections.write_private(_file(), d)
        return out


def set_about(text):
    _change(lambda d: d.update(about=text.strip()[:6000]))


def switch(on):
    _change(lambda d: d.update(on=on))


def items(company=""):
    """What an AI may know. company: who runs it ("" for an own one)."""
    return [i for i in load()["items"] if not (company and i.get("home"))]


def remember(text, company=""):
    text = re.sub(r"\s+", " ", text).strip()[:LONG]

    def add(d):
        if any(i["text"].lower() == text.lower() for i in d["items"]):
            return
        d["items"].append({"id": uuid.uuid4().hex[:6], "text": text, "home": not company, "when": time.time()})
        del d["items"][:-MOST]
    _change(add)


def forget(mid):
    def drop(d):
        n = len(d["items"])
        d["items"] = [i for i in d["items"] if i["id"] != mid]
        return len(d["items"]) < n
    return _change(drop)


def forget_all():
    _change(lambda d: d.update(items=[]))


def for_prompt(company=""):
    """What goes under the rules in every chat ("" when there's nothing)."""
    d, out = load(), ""
    if d["about"]:
        out += "\n\nWhat the person wrote about themselves and how they want answers:\n" + d["about"]
    if d["on"]:
        rows = items(company)
        out += "\n\nWhat you remember from earlier chats" + (" (use it when it fits, don't recite it):\n" + "\n".join(
            f"[{i['id']}] {i['text']}" for i in rows) if rows else ": nothing yet.")
    return out


def search(query, skip=None, limit=6):
    """Older chats in which these words come up, with the lines around them."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2] or query.lower().split()
    found = []
    for c in chats.every():
        if c["id"] == skip:
            continue
        hits = []
        for m in c["messages"]:
            text = m.get("text") or ""
            if m["role"] == "tool" or not text.strip():
                continue
            low = text.lower()
            n = sum(w in low for w in words)
            if n:
                at = min(low.find(w) for w in words if w in low)
                hits.append((n, ("Person: " if m["role"] == "user" else "AI: ")
                             + re.sub(r"\s+", " ", text[max(0, at - 150):at + 450])))
        n = sum(w in (c.get("title") or "").lower() for w in words)
        if hits or n:
            hits.sort(key=lambda h: -h[0])
            found.append((max([n] + [h[0] for h in hits]), c.get("updated") or 0, c, hits[:3]))
    found.sort(key=lambda f: (-f[0], -f[1]))
    return "\n\n".join(
        f"\"{c.get('title') or 'New chat'}\" ({time.strftime('%d %B %Y', time.localtime(when)).lstrip('0')}):\n"
        + "\n".join(h for _, h in hits) for _, when, c, hits in found[:limit]) or "No earlier chat has that."
