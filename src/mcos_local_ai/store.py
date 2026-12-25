# SPDX-License-Identifier: GPL-3.0-or-later
"""The MCOS Store on this computer, for the assistant: which apps there are, installing one, and
updating the whole computer.

It uses the installed Store's own code (its app list and its helper that runs as root), so what
the assistant installs is exactly what the Store's Install button would. The system asks for the
password itself where it needs one. Nothing here takes a link or a package name from the AI:
only an app that's in the Store's list."""

import difflib
import importlib.util
import os
import queue
import re
import shutil
import subprocess
import threading

LIB = "/usr/share/mcos-store"
HELPERS = ("/usr/libexec", "/usr/lib/mcos-store")
MISSING = ("The MCOS Store isn't installed on this computer, so nothing was done. It's at "
           "https://github.com/Kinggregv2/MCOS-store/releases: tell the person.")
NO_PASSWORD = "The password wasn't entered, so nothing was changed."


class StoreError(Exception):
    pass


class Stopped(Exception):
    pass


def _file(name):
    return next((p for p in (os.path.join(d, name) for d in HELPERS) if os.path.exists(p)), None)


def here():
    return os.path.exists(os.path.join(LIB, "mcos_store_catalog.py")) and \
        _file("mcos-store-helper") is not None


def _catalog():
    """The Store's own module, read again each time: the Store updates itself."""
    if not here():
        raise StoreError(MISSING)
    spec = importlib.util.spec_from_file_location(
        "mcos_store_catalog", os.path.join(LIB, "mcos_store_catalog.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def names():
    """The apps in the list the Store saved last, without the internet."""
    try:
        saved = _catalog().saved_list()
        return [str(a["name"]) for a in saved[0]] if saved else []
    except Exception:  # noqa: BLE001 — only a help for the AI; the chat works without it
        return []


def _load(cat):
    try:
        return cat.catalog()
    except cat.StoreError as e:
        saved = cat.saved_list()
        if not saved:
            raise StoreError(str(e)) from e
        return saved[0]


def _key(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def pick(apps, wanted):
    """(the app meant, or None; the names it could be). Spaces, dashes and small typos are fine,
    but a guess between two apps is the person's."""
    want = _key(wanted)
    if not want:
        return None, []
    exact = [a for a in apps if want in (_key(a["name"]), _key(a.get("package") or ""))]
    if exact:
        return exact[0], []
    part = [a for a in apps if len(want) > 2 and want in _key(a["name"])]
    if not part:
        near = difflib.get_close_matches(want, [_key(a["name"]) for a in apps], 3, 0.75)
        part = [a for a in apps if _key(a["name"]) in near]
    return (part[0], []) if len(part) == 1 else (None, [a["name"] for a in part])


STATES = {"install": "not installed", "installed": "installed", "update": "installed, an update is "
          "ready", "link": "only on its maker's website", "unavailable": "no download for this "
          "computer"}


def listing():
    cat = _catalog()
    return "Apps in the MCOS Store:\n" + "\n".join(
        f"- {a['name']} ({STATES.get(cat.state(a), '?')}): {a.get('description') or ''}".rstrip(": ")
        for a in _load(cat))


def find(wanted):
    """(the Store's module, the app), or StoreError that says which apps there are."""
    cat = _catalog()
    apps = _load(cat)
    app, near = pick(apps, wanted)
    if app:
        return cat, app
    if near:
        raise StoreError(f"\"{wanted}\" could be {' or '.join(near)}. Nothing was done: ask the "
                         "person which one.")
    raise StoreError(f"The MCOS Store has no app called \"{wanted}\". Nothing was done. It has: "
                     + ", ".join(a["name"] for a in apps) + ".")


def _run(argv, status, cancelled):
    """(exit code, output). The helper's "## …" lines say what it's doing. Stop only stops
    waiting: half an install would be worse, and it runs as root."""
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace",
                         start_new_session=True)
    lines, out = queue.Queue(), []

    def read():
        with p.stdout:
            for line in p.stdout:
                lines.put(line.rstrip("\n"))
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    while True:
        if cancelled():
            raise Stopped()
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            continue
        if line is None:
            return p.wait(), "\n".join(out)
        if line.startswith("## "):
            status(line[3:])
        else:
            out.append(line)


def _failed(cat, code, out):
    if code in (126, 127):
        return NO_PASSWORD
    return (cat.explain_failure(out) or "The system said:") + "\n" + out[-1500:]


def install(cat, app, status=lambda text: None, cancelled=lambda: False):
    """What happened, for the AI; StoreError when it isn't installed."""
    name, state = app["name"], cat.state(app)
    if state == "installed":
        return f"{name} is already installed, in the newest version. Nothing had to be done."
    if state == "link":
        raise StoreError(f"{name} can only be had from its maker: {app['link']}. Nothing was "
                         "installed: give the person the link.")
    if state == "unavailable":
        raise StoreError(f"{name} has no download for this computer. Nothing was installed.")
    status(f"Downloading {name}…")

    def progress(done, total):
        if cancelled():
            raise Stopped()
        if total:
            status(f"Downloading {name}… {done * 100 // total}%")
    try:
        cat.refresh_app(app)
        path = cat.download(app, progress)
    except cat.StoreError as e:
        raise StoreError(f"{name} wasn't installed. {e}") from e
    status(f"Installing {name}…")
    code, out = _run(["pkexec", _file("mcos-store-helper"), "install", path], status, cancelled)
    have = cat.installed_version(app["package"])
    if code or not have:
        raise StoreError(f"{name} wasn't {'updated' if state == 'update' else 'installed'}. "
                         + _failed(cat, code, out))
    cat.remember_installed(app)
    keep = "/usr/libexec/mcos-github-apps"           # MC OS's own updater keeps it new too
    if cat.SYSTEM == "rpm" and os.access(keep, os.X_OK):
        subprocess.run([keep, "remember", path, "rpm"], stdin=subprocess.DEVNULL,
                       capture_output=True)
    return f"{name} is now {'updated' if state == 'update' else 'installed'} (version {have})."


# --- updating the computer ------------------------------------------------------------------------

# package lists that couldn't be had: the package manager then calls old ones "up to date"
STALE = re.compile(r"not every package list could be refreshed|Failed to fetch|Some index files "
                   r"failed|Failed to download metadata|Ignoring repositories", re.I)
# "nothing new" counts only if no other part of the update (keyring, Flatpaks) did something
NOTHING = re.compile(r"\b0 upgraded, 0 newly installed|Upgrading: 0, Installing: 0|Nothing to do|"
                     r"there is nothing to do", re.I)
CHANGED = re.compile(r"\b[1-9]\d* (upgraded|newly installed)|(Upgrading|Installing): [1-9]|"
                     r"^Packages \(\d+\)|Transaction Summary|^\s*1\.\s", re.M)


def update_all(status=lambda text: None, cancelled=lambda: False):
    """Everything on the computer: the system, then the Store's apps. What happened, in words
    the AI can't take for more than it is; StoreError when the system wasn't updated."""
    cat = _catalog()
    code, out = _run(["pkexec", _file("mcos-store-helper"), "upgrade"], status, cancelled)
    if code == 2 and "usage:" in out:
        raise StoreError("Nothing was updated: this MCOS Store is too old for that. Update the "
                         "Store first.")
    if code:
        raise StoreError("The system was NOT updated. " + _failed(cat, code, out))
    if STALE.search(out):
        said = ("The update ran, but not every update server could be reached, so there may be "
                "updates it doesn't know about. Do NOT say that everything is up to date.")
    elif NOTHING.search(out) and not CHANGED.search(out):
        said = "The system was checked just now, and there was nothing new for it."
    else:
        said = "The system was updated just now."
    if shutil.which("flatpak"):
        status("Updating your Flatpak apps…")
        code, more = _run(["flatpak", "update", "--user", "-y", "--noninteractive"], status,
                          cancelled)
        if code:
            said += " The person's own Flatpak apps could NOT be updated."
    auto = _file("mcos-store-autoupdate")
    if auto:
        status("Updating apps from the MCOS Store…")
        code, more = _run(["pkexec", auto], status, cancelled)
        for word, text in (("updated", "Updated from the MCOS Store: "),
                           ("failed", "Could NOT be updated: ")):
            if which := re.findall(rf"^{word} (.+)$", more, re.M):
                said += f" {text}{', '.join(which)}."
        if code and "failed " not in more:
            said += " The MCOS Store's apps could NOT be checked for updates."
    if "@@restart" in out:
        said += " The computer has to be restarted to finish."
    return said + "\n\nThe end of what the system said:\n" + out[-1500:]


_ROOT = r"(?:(?:sudo|pkexec)\s+)?(?:(?:DEBIAN_FRONTEND|LANG|LC_ALL)=\S+\s+|env\s+)*"
_UPDATE = re.compile(
    _ROOT + r"(?:(?:apt|apt-get|nala)\s+(?:-\S+\s+)*(?:update|upgrade|full-upgrade|dist-upgrade)"
    r"|(?:dnf5?|yum)\s+(?:-\S+\s+)*(?:check-update|upgrade|update|makecache)"
    r"|pacman\s+-S[yu]+)(?:\s+-\S+)*")
_AROUND = re.compile(_ROOT + r"(?:(?:apt|apt-get|dnf5?|nala)\s+(?:-\S+\s+)*(?:autoremove|autoclean|"
                     r"clean)(?:\s+-\S+)*|flatpak\s+update(?:\s+-\S+)*|(?:echo|true)\b[^$`<>|]*)")


def is_update(command):
    """Whether a command does nothing but update the whole computer (not one package, and
    nothing else on the side)."""
    command = re.sub(r"\s\d?>\s*&?\s*(?:/dev/null|\d)", "", command.strip().rstrip(";"))
    command = re.sub(r"\|\s*(tail|head|grep)\b[^|;&]*", "", command)
    parts = [p.strip() for p in re.split(r"&&|\|\||;|\n", command) if p.strip()]
    # not only looking: "apt update" alone is part of installing something else
    real = [p for p in parts if _UPDATE.fullmatch(p)]
    return bool(any(re.search(r"upgrade|(dnf5?|yum)\s.*\bupdate|pacman\s+-S\w*u", p) for p in real)
                and all(p in real or _AROUND.fullmatch(p) for p in parts))


_PACKAGES = re.compile(r"\b(apt|apt-get|dnf5?|yum|pacman|flatpak|nala)\b")
_TROUBLE = re.compile(r"^\s*(E: |error: |W: (Failed|Some index)|Error: )|Permission denied|"
                      r"are you root|must be root|superuser privileges|Could not get lock", re.M)


def doubt(command, output):
    """A line for the AI when a package command ended "well" though part of it failed ("a; b" and
    "a | b" end like b, and apt calls a server it can't reach a success)."""
    if _PACKAGES.search(command) and (_TROUBLE.search(output) or STALE.search(output)):
        return ("\n(Note from MCOS: part of this failed, see the errors above. Don't tell the "
                "person that it worked or that everything is up to date.)")
    return ""
