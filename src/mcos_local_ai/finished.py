# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether finished packages are really there. Small AIs say that they made a program for every system although
nothing was built, and a manager passes on what its agents say. So the files are looked at, not the words."""

import json
import os
import re
import shlex

from . import intact, paths, vm

# system: (how people call it, how its packages are called)
SYSTEMS = {
    "Windows": (r"windows", r"\.(exe|msi)$|windows[^/]*\.zip$"),
    "Fedora": (r"fedora|rpm", r"\.rpm$"),
    "Debian": (r"debian|ubuntu|deb", r"\.deb$"),
    "Arch": (r"arch(?: linux)?|cachyos", r"\.pkg\.tar\.\w+$"),
    "Linux": (r"linux", r"\.(deb|rpm|appimage|flatpak|pkg\.tar\.\w+)$|linux[^/]*\.(tar\.\w+|zip)$"),
    "macOS": (r"mac(?: ?os(?: ?x)?)?|osx", r"\.(dmg|pkg)$|mac(?:os)?[^/]*\.zip$|\.app\.zip$"),
    "Android": (r"android", r"\.(apk|aab)$"),
}
FILE = re.compile(r"\.(exe|msi|rpm|deb|pkg\.tar\.\w+|appimage|dmg|pkg|apk|jar)\b", re.I)
EVERY = ("Windows", "Fedora", "Debian", "macOS", "Android")
PACK = re.compile(r"\b(packag\w*|installers?|releas\w*|builds?|compil\w*|exports?|make|made|versions?|get|available)\b", re.I)
ALL = re.compile(r"\b(everything|all (?:the |of the )?(?:\w+ )?(?:systems|platforms|oses|operating systems|packages|versions)|"
                 r"(?:every|each) (?:\w+ )?(?:system|platform|os|target))\b", re.I)
DONE = re.compile(r"\b(success\w*|finished|complete\w*|ready|packaged|built|created|compiled|waiting|made|placed|generated|done|available|"
                  r"there (?:is|are)|here(?:'s| is| are))\b", re.I)
NOT = re.compile(r"\b(not|no|none|never|cannot|couldn|failed|fails|missing|unable|without|only|nothing|still|yet|will|would|can)\b|n['’]t\b|['’]ll\b", re.I)


def named(text):
    """The systems in a text."""
    found = [s for s, (called, _) in SYSTEMS.items() if re.search(rf"\b(?:{called})\b", text, re.I)]
    return [s for s in found if s != "Linux"] if {"Fedora", "Debian", "Arch"} & set(found) else found


def wanted(said):
    """The systems the person wants packages for. said: their messages, the newest first."""
    for text in said:
        if PACK.search(text):
            if found := named(text):
                return found
            if re.search(r"\b(?:packag|installer|releas|buil[dt]|compil)\w*\b.{0,40}\b(?:for|on)\b.{0,15}(?:" + ALL.pattern + ")", text, re.I | re.S):
                return list(EVERY)
    return []


def there(copied=()):
    """The files that could be packages: in the safe computer, and what was put on this one. None when it can't be seen."""
    if not vm.running():
        return None
    got = vm._quick(f"cd {vm.WORK} && find . -type f \\( " + " -o ".join(f"-iname '*.{e}'" for e in (
        "exe", "msi", "rpm", "deb", "pkg.tar.*", "appimage", "flatpak", "dmg", "pkg", "apk", "aab", "zip", "tar.gz", "tar.xz")) +
        " \\) -size +0 -not -path '*/node_modules/*' -not -path '*/.git/*' | head -300; echo end")
    if not got or not got.endswith("end\n"):
        return None
    out = [f"{vm.WORK}/{f[2:]}" for f in got.splitlines()[:-1]]
    for folder in (os.path.join(os.path.expanduser("~"), "Server Link", "Finished"), *copied):
        for top, _, names in os.walk(folder):
            out += [os.path.join(top, n) for n in names]
    return out


def broken(files):
    """{file: why} of those that can't be opened or started, in the safe computer or on this one."""
    there = [f for f in files if f.startswith(vm.WORK + "/")]
    bad = _look(" ".join(shlex.quote(f) for f in there[-40:])) if there else {}
    here = [f for f in files if f not in there]
    # what crashed in the safe computer does so as a copy too
    copies = {os.path.basename(f): why for f, why in bad.items()}
    return {**{f: copies[os.path.basename(f)] for f in here if os.path.basename(f) in copies}, **intact.problems(here), **bad}


def made(minutes):
    """The same for what was made in the safe computer in the last minutes. The newest Arch package is installed and started there, or else the newest Java program."""
    return _look(f"--start $(find {vm.WORK} -type f \\( " + " -o ".join(f"-iname '*.{e}'" for e in (
        "exe", "msi", "rpm", "deb", "pkg.tar.*", "appimage", "dmg", "pkg", "apk", "jar")) +
        f" \\) -size +0 -mmin -{minutes} -not -path '*/node_modules/*' -not -path '*/.git/*' -not -path '*/.gradle/*' | head -40)", "IFS=$'\\n'; ")


def _look(which, before=""):
    with open(paths.bundled("intact.py") or intact.__file__, encoding="utf-8") as f:
        code = f.read()
    try:
        return json.loads(vm._quick(f"{before}timeout 120 python3 -I -c {shlex.quote(code)} {which}", 125) or "{}")
    except (ValueError, OSError):
        return {}


def warn(bad):
    """What an AI is told about them."""
    return "\n".join(f"(MCOS AI looked at {f}: {why}. So this isn't done: make it again and try it.)" for f, why in list(bad.items())[:3])


def missing(systems, files):
    return [s for s in systems if not any(re.search(SYSTEMS[s][1], f, re.I) for f in files)]


def claimed(text, gone):
    """Those of the missing systems that a text says are done."""
    out = []
    for part in re.split(r"(?<=[.!?:])\s+|\n+", re.sub(r"[*_`]", "", text)):
        if DONE.search(part) and not NOT.search(part):
            out += gone if ALL.search(part) or re.search(r"\b(?:all|every one) (?:of them|five|four|three)\b", part, re.I) else \
                [s for s in gone if s in named(part)]
    return [s for s in gone if s in out]


def words(names):
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def facts(systems, files, bad=None):
    """What an AI is told about the packages that should be there. bad: those of the files that are broken."""
    bad = {f: why for f, why in (bad or {}).items() if any(re.search(SYSTEMS[s][1], f, re.I) for s in systems)}
    files = [f for f in files if f not in bad]
    gone = missing(systems, files)
    have = [f for f in files if any(re.search(SYSTEMS[s][1], f, re.I) for s in systems)]
    return ("(MCOS AI looked at the files itself. " + (f"Packages that are there: {', '.join(have[:12])}. " if have else "There are no packages that work. " if bad else "There are no packages. ") +
            "".join(f"BROKEN: {f}, {why}. " for f, why in list(bad.items())[:5]) +
            (f"NOT there: {words(gone)}. So that part isn't done, whatever is said above." if gone else "None is missing.") + ")")
