# SPDX-License-Identifier: GPL-3.0-or-later
"""Projects: chats that belong together, with their own instructions, files the assistant can look
things up in, and if wanted a folder on the computer it works in. One JSON file each."""

import json
import os
import re
import uuid

from . import connections, paths

SMALL = 6000                  # letters of files that are simply part of every chat
PAGE = 8000


def folder():
    return os.path.join(paths.root(), "projects")


def _path(pid):
    if not re.fullmatch(r"[0-9a-f]{12}", str(pid)):
        raise ValueError("no such project")
    return os.path.join(folder(), f"{pid}.json")


def save(p):
    connections.write_private(_path(p["id"]), p)
    return p


def new(name):
    return save({"id": uuid.uuid4().hex[:12], "name": name.strip() or "New project", "instructions": "",
                 "folder": "", "files": []})


def load(pid):
    """The project, or None when it's gone."""
    try:
        with open(_path(pid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def every():
    try:
        names = [n[:-5] for n in os.listdir(folder()) if n.endswith(".json")]
    except OSError:
        return []
    return sorted(filter(None, map(load, names)), key=lambda p: p["name"].lower())


def delete(pid):
    try:
        os.remove(_path(pid))
    except FileNotFoundError:
        pass


def add_file(p, name, text):
    p["files"] = [f for f in p["files"] if f["name"] != name] + [{"name": name, "data": text}]
    save(p)


def drop_file(p, name):
    p["files"] = [f for f in p["files"] if f["name"] != name]
    save(p)


def for_prompt(p):
    out = f"\n\nThis chat belongs to the person's project \"{p['name']}\"."
    if p.get("instructions"):
        out += "\nTheir instructions for it:\n" + p["instructions"]
    if p.get("folder"):
        has = [n for n in ("AGENTS.md", "CLAUDE.md", "README.md") if os.path.exists(os.path.join(p["folder"], n))]
        out += (f"\nIt's about the folder {p['folder']}: work in there."
                + (f" Read {has[0]} in it before you change anything." if has else ""))
    files = p.get("files") or []
    if files and sum(len(f["data"]) for f in files) <= SMALL:
        out += "\nThe project's files:\n" + "\n\n".join(
            f'<file name="{f["name"]}">\n{f["data"]}\n</file>' for f in files)
    elif files:
        out += ("\nThe project's files, which you read with project_files whenever a question may be about them: "
                + ", ".join(f["name"] for f in files[:60]))
    return out


def has_long_files(p):
    return sum(len(f["data"]) for f in p.get("files") or []) > SMALL


def pieces(text, size=900):
    """A text cut at empty lines into pieces of about this size."""
    out, cur = [], ""
    for part in re.split(r"\n\s*\n", text):
        while len(part) > size * 2:
            cut = part.rfind(" ", 0, size) if part.rfind(" ", 0, size) > size // 2 else size
            if cur:
                out.append(cur)
                cur = ""
            out.append(part[:cut])
            part = part[cut:]
        if cur and len(cur) + len(part) > size:
            out.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + part
    return out + ([cur] if cur.strip() else [])


def best(texts, query, most):
    """The pieces of [(name, text)] that fit a question best: rare words count more."""
    import math
    rows = [(n, i, p, p.lower()) for n, t in texts for i, p in enumerate(pieces(t))]
    words = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 1}
    stem = lambda w: w[:max(4, len(w) - 2)]  # noqa: E731
    weight = {w: math.log(1 + len(rows) / (1 + sum(stem(w) in r[3] for r in rows))) for w in words}
    scored = [(sum(weight[w] * min(3, r[3].count(stem(w))) ** 0.5 for w in words) / (1 + len(r[3]) / 3000), r)
              for r in rows]
    out, used = [], 0
    for score, r in sorted(scored, key=lambda s: -s[0]):
        if score <= 0 or used + len(r[2]) > most:
            break
        out.append(r)
        used += len(r[2])
    return [(n, p) for n, _, p, _ in sorted(out, key=lambda r: (r[0], r[1]))]


def look_up(p, name="", search="", page=1):
    files = p.get("files") or []
    if name:
        f = next((f for f in files if f["name"].lower() == name.lower()), None) or next(
            (f for f in files if name.lower() in f["name"].lower()), None)
        if f is None:
            return "The project has no file called that. It has: " + ", ".join(f["name"] for f in files)
        if not search:
            n = max(1, -(-len(f["data"]) // PAGE))
            page = min(n, max(1, page))
            return f"{f['name']} (part {page} of {n})\n\n" + f["data"][(page - 1) * PAGE:page * PAGE]
        files = [f]
    if not search:
        return "\n".join(f"{f['name']} ({len(f['data'])} letters)" for f in files)
    hits = best([(f["name"], f["data"]) for f in files], search, PAGE)
    return "\n\n".join(f"From {n}:\n{t}" for n, t in hits) or \
        "None of the project's files has that. Try other words, or read a file by its name."
