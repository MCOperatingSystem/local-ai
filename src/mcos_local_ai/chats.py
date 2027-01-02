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


def new(system, project=None):
    return {"id": uuid.uuid4().hex, "title": "", "system": system, "messages": [],
            "updated": time.time(), **({"project": project} if project else {})}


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


def change(cid, **what):
    """Sets something about a saved chat, like its project (None: not any more)."""
    chat = _read(cid)
    chat.update(what)
    _write(chat)


def every():
    """All saved chats, as they are on the disk."""
    try:
        names = os.listdir(folder())
    except OSError:
        return
    for n in names:
        try:
            if n.endswith(".json"):
                c = _read(n[:-5])
                if isinstance(c.get("messages"), list) and c.get("id"):
                    yield c
        except (OSError, ValueError, AttributeError):
            continue


def rows(search="", project=None):
    """The saved chats that fit, pinned ones first and then the newest: [{id, title, updated, pinned,
    project, new}]. search looks in titles and messages."""
    out, words = [], search.lower().split()
    for c in every():
        title = c.get("title") or "New chat"
        if project and c.get("project") != project:
            continue
        if words:
            text = " ".join([title] + [m.get("text") or "" for m in c["messages"]
                                       if m.get("role") != "tool"]).lower()
            if not all(w in text for w in words):
                continue
        out.append({"id": c["id"], "title": title, "updated": c.get("updated") or 0,
                    "pinned": bool(c.get("pinned")), "project": c.get("project"), "new": bool(c.get("new"))})
    return sorted(out, key=lambda c: (not c["pinned"], -c["updated"]))


def listing(search=""):
    """[(id, title, updated)] of the same."""
    return [(c["id"], c["title"], c["updated"]) for c in rows(search)]


class Pictures:
    """The pictures of a chat in its Markdown. Their data is a wall of letters, so it's all at the
    end, where nobody has to read past it; inline: right where the picture is."""

    def __init__(self, inline=False):
        self.inline, self.end = inline, []

    def add(self, f):
        name = re.sub(r"[\[\]\\\s]+", " ", f["name"]).strip() or "Picture"
        data = f"data:{f['mime']};base64,{f['data']}"
        if self.inline:
            return f"![{name}]({data})"
        self.end.append(f"[picture-{len(self.end) + 1}]: {data}")
        return f"![{name}][picture-{len(self.end)}]"

    def rest(self):
        return "\n" + "\n".join(self.end) + "\n" if self.end else ""


def as_text(chat, inline=False):
    """A chat as Markdown, for a file of the person's own."""
    pictures = Pictures(inline)
    out = [f"# {guard.shown(chat, chat.get('title') or 'Chat')}"]
    for m in chat["messages"]:
        text = guard.shown(chat, guard.mask(chat, m.get("text") or "", False)).strip()
        if m["role"] == "tool" or not (text or m.get("files")):
            continue
        files = "".join((pictures.add(f) if f["kind"] == "image" else f"*Attached: {f['name']}*") + "\n\n" for f in m.get("files") or [])
        out.append(f"## {'You' if m['role'] == 'user' else 'MCOS AI'}\n\n{files}{text}")
    return "\n\n".join(out) + "\n" + pictures.rest()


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
