# SPDX-License-Identifier: GPL-3.0-or-later
"""Skills: instructions for one kind of task, which the assistant reads only when a task needs them.
A folder with a SKILL.md, in the same format as Claude's and others' (agentskills.io), so theirs work
here too. They're in a normal folder, because commands may use the files that come with them."""

import os
import re
import shutil
import tempfile
import zipfile

from . import paths

LONG = 24000


def folder():
    return os.environ.get("MCOS_AI_SKILLS") or os.path.join(paths.data_home(), "mcos-ai", "skills")


def parse(text):
    """(name, description, instructions) of a SKILL.md."""
    m = re.match(r"\ufeff?---\s*\n(.*?)\n---\s*(?:\n|$)(.*)", text.replace("\r\n", "\n"), re.S)
    if not m:
        raise ValueError("a skill's SKILL.md starts with its name and description between two --- lines")
    head, keys, last = m.group(1), {}, None
    for line in head.split("\n"):
        k = re.match(r"([\w-]+):\s*(.*)$", line)
        if k:
            last = k.group(1).lower()
            keys[last] = "" if k.group(2).strip() in (">", "|", ">-", "|-") else k.group(2).strip()
        elif last and line.strip():
            keys[last] = (keys[last] + " " + line.strip()).strip()
    clean = lambda v: v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v  # noqa: E731
    name, about = clean(keys.get("name", "")), clean(keys.get("description", ""))
    if not name or not about:
        raise ValueError("a skill needs a name and a description")
    return name, about, m.group(2).strip()


def every():
    """[{name, about, folder}]"""
    out = []
    try:
        names = sorted(os.listdir(folder()))
    except OSError:
        return []
    for n in names:
        try:
            with open(os.path.join(folder(), n, "SKILL.md"), encoding="utf-8") as f:
                name, about, _ = parse(f.read(200_000))
            out.append({"name": name, "about": about, "folder": os.path.join(folder(), n)})
        except (OSError, ValueError):
            continue
    return out


def for_prompt():
    rows = every()
    return ("\n\nYour skills. When a task fits one, read it with use_skill before you start:\n" + "\n".join(
        f"- {s['name']}: {s['about'][:300]}" for s in rows[:40])) if rows else ""


def use(name):
    s = next((s for s in every() if s["name"].lower() == name.strip().lower()), None)
    if s is None:
        raise ValueError("there's no skill called that. There are: " + ", ".join(x["name"] for x in every()))
    with open(os.path.join(s["folder"], "SKILL.md"), encoding="utf-8") as f:
        text = parse(f.read(200_000))[2]
    more = [os.path.relpath(os.path.join(d, n), s["folder"]) for d, _, names in os.walk(s["folder"]) for n in names
            if n != "SKILL.md"]
    return text[:LONG] + (f"\n\n(This skill's folder is {s['folder']}. It also has: {', '.join(sorted(more)[:60])})"
                          if more else "")


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "skill"


def write(name, about, text):
    """Makes or replaces a skill."""
    about, name = re.sub(r"\s+", " ", about).strip(), re.sub(r"\s+", " ", name).strip()
    old = next((s for s in every() if s["name"].lower() == name.lower()), None)
    d = old["folder"] if old else os.path.join(folder(), _slug(name))
    os.makedirs(d, exist_ok=True)
    whole = f"---\nname: {name}\ndescription: {about}\n---\n\n{text.strip()}\n"
    parse(whole)
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(whole)
    return name


def add(path):
    """Takes over a skill: a SKILL.md, its folder, or a .zip/.skill with it. Returns its name."""
    if os.path.isdir(path):
        return _take(path)
    if os.path.basename(path).lower() == "skill.md":
        return _take(os.path.dirname(path), only=True)
    if path.lower().endswith(".md"):
        with open(path, encoding="utf-8") as f:
            return write(*parse(f.read(200_000)))
    with tempfile.TemporaryDirectory() as tmp:
        try:
            with zipfile.ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > 50_000_000:
                    raise ValueError("this skill is too big")
                z.extractall(tmp)             # (Python keeps names inside the folder itself)
        except zipfile.BadZipFile as e:
            raise ValueError("this isn't a skill: pick a SKILL.md, a .zip or a .skill file") from e
        found = [d for d, _, names in os.walk(tmp) if "SKILL.md" in names]
        if not found:
            raise ValueError("there's no SKILL.md in it")
        return _take(min(found, key=len))


def _take(src, only=False):
    with open(os.path.join(src, "SKILL.md"), encoding="utf-8") as f:
        text = f.read(200_000)
    name = parse(text)[0]
    old = next((s for s in every() if s["name"].lower() == name.lower()), None)
    d = old["folder"] if old else os.path.join(folder(), _slug(name))
    if os.path.realpath(src) == os.path.realpath(d):
        return name
    shutil.rmtree(d, ignore_errors=True)
    if only:
        os.makedirs(d)
        with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)
    else:
        shutil.copytree(src, d, symlinks=False, ignore=shutil.ignore_patterns(".git", "__MACOSX"))
    return name


def remove(name):
    s = next((s for s in every() if s["name"] == name), None)
    if s:
        shutil.rmtree(s["folder"])
