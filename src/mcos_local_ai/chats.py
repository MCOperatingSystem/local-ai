# SPDX-License-Identifier: GPL-3.0-or-later
"""The assistant's saved chats, one file each, only on this computer."""

import json
import os
import re
import time
import uuid

from . import config, connections, guard, paths


def folder():
    return os.path.join(paths.root(), "assistant")


def _path(cid):
    return os.path.join(folder(), f"{cid}.json")


def new(system):
    return {"id": uuid.uuid4().hex, "title": "", "system": system, "messages": [],
            "updated": time.time()}


def save(chat):
    chat["updated"] = time.time()
    _write(chat)


def _write(chat):
    connections.write_private(_path(chat["id"]), guard.for_disk(chat))


def load(cid):
    """A chat to go on with; passwords that are still known are back in the person's words."""
    chat = _read(cid)
    guard.restore(chat)
    return chat


def _read(cid):
    with open(_path(cid)) as f:
        return json.load(f)


def delete(cid):
    try:
        if _read(cid).get("secrets"):
            guard.forget(cid)
    except (OSError, ValueError):
        pass
    try:
        os.remove(_path(cid))
    except FileNotFoundError:
        pass


def rename(cid, title):
    chat = _read(cid)
    chat["title"] = title
    _write(chat)


def listing(search=""):
    """[(id, title, updated)], newest first; search looks in titles and messages."""
    out, words = [], search.lower().split()
    try:
        names = os.listdir(folder())
    except OSError:
        return []
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            c = _read(n[:-5])
            title, text = c.get("title") or "New chat", ""
            if words:
                text = " ".join([title] + [m.get("text") or "" for m in c["messages"]
                                           if m["role"] != "tool"]).lower()
            if all(w in text for w in words):
                out.append((c["id"], title, c.get("updated") or 0))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda c: -c[2])


def title_from(text, files=()):
    line = re.sub(r"\s+", " ", text).strip() or (files[0]["name"] if files else "New chat")
    return line if len(line) <= 48 else line[:48].rsplit(" ", 1)[0] + "…"


def import_old(system):
    """Chats from before the rebuild (one per profile) become ordinary chats, once. The old
    files stay where they are. Private talk isn't touched."""
    if config.load().get("old_chats_imported"):
        return
    for p in config.visible():
        msgs, _ = config.load_chat(p["id"])
        msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                and m.get("content")]
        if msgs:
            chat = new(system)
            chat["title"] = f"{p.get('name') or 'Chat'} (from before)"
            chat["messages"] = [{"role": m["role"], "text": m["content"],
                                 **({"calls": []} if m["role"] == "assistant" else {})}
                                for m in msgs]
            save(chat)
    config.update(old_chats_imported=True)
