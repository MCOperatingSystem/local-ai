# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a finished package or .jar can be opened at all. An AI put a folder into a .tar.zst and called it an Arch
package: pacman said "invalid or corrupted package", and the game in it had half of its classes missing.
finished.py sends this file to the safe computer, so it needs nothing else: python3 intact.py [--start] FILE..."""

import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

MOST = 400_000_000       # bigger ones take too long to look through
STARTS = {".rpm": b"\xed\xab\xee\xdb", ".exe": b"MZ", ".msi": b"\xd0\xcf\x11\xe0", ".appimage": b"\x7fELF", ".pkg": b"xar!"}
HOW = {".rpm": "rpmbuild", ".exe": "a compiler for Windows", ".msi": "a Windows installer tool", ".appimage": "appimagetool", ".pkg": "pkgbuild on a Mac"}
ARCH = re.compile(r"\.pkg\.tar\.\w+$", re.I)
MAKEPKG = "Don't put it together with tar: call make_package with the project's folder, it makes a right one"


def needs(data):
    """The classes a compiled Java class names."""
    texts, classes, at, n = {}, [], 10, 1
    count = struct.unpack(">H", data[8:10])[0]
    while n < count:
        tag = data[at]
        if tag == 1:
            size = struct.unpack(">H", data[at + 1:at + 3])[0]
            texts[n] = data[at + 3:at + 3 + size].decode("utf-8", "replace")
            at += 3 + size
        else:
            if tag == 7:
                classes.append(struct.unpack(">H", data[at + 1:at + 3])[0])
            at += {3: 5, 4: 5, 5: 9, 6: 9, 7: 3, 8: 3, 15: 4, 16: 3, 19: 3, 20: 3}.get(tag, 5)
            n += tag in (5, 6)        # (these count twice)
        n += 1
    return {re.sub(r"^\[+L(.*);$", r"\1", texts.get(c, "")) for c in classes}


def jar(path):
    """What keeps a .jar that's a program from starting. Other ones (mods, libraries) are fine."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "META-INF/MANIFEST.MF" not in names:
            return ""
        about = re.sub(r"\r?\n ", "", z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace"))
        if not (m := re.search(r"^Main-Class:\s*(\S+)", about, re.M)) or re.search(r"^Class-Path:", about, re.M):
            return ""
        main = m[1].replace(".", "/")
        fix = "Compile to a folder of its own and put all of it in: javac -d classes ..., then jar cfe NAME.jar MAINCLASS -C classes ."
        if main + ".class" not in names:
            return f"it can't start, its main class {m[1]} isn't in it. {fix}"
        # its own code is next to the main class, or below it
        place = main.rpartition("/")[0]
        own = (lambda c: c.startswith(place + "/")) if place else (lambda c: "/" not in c)
        gone = set()
        for n in names:
            if n.endswith(".class") and own(n):
                gone |= {c for c in needs(z.read(n)) if c and not c.startswith("[") and own(c) and c + ".class" not in names}
    return f"it can't start, these classes aren't in it: {', '.join(sorted(gone)[:5])}. {fix}" if gone else ""


def tar(*argv):
    return subprocess.run(["tar", *argv], capture_output=True, timeout=60)


def arch(path):
    """An Arch package."""
    if path.lower().endswith("zst") and not shutil.which("zstd"):
        return ""                     # can't be read here
    got = tar("-tf", path)
    if got.returncode:
        return f"it's damaged. {MAKEPKG}"
    names = got.stdout.decode("utf-8", "replace").splitlines()
    if ".PKGINFO" not in names:
        return f"pacman calls it \"invalid or corrupted\", because it has no .PKGINFO at its top. {MAKEPKG}"
    about = tar("-xOf", path, ".PKGINFO").stdout.decode("utf-8", "replace")
    if gone := [k for k in ("pkgname", "pkgver", "arch") if not re.search(rf"^{k} = \S", about, re.M)]:
        return f"pacman can't install it, its .PKGINFO has no {' and no '.join(gone)}. {MAKEPKG}"
    wanted = [n for n in names if re.search(r"\.(jar|java|class|py)$|^usr/games/", n) and not re.match(r"usr/lib/", n) or re.match(r"usr/(local/)?bin/[^/]+$", n)]
    if not wanted:
        return ""
    if not any(re.match(r"usr/(local/)?bin/[^/]+$", n) for n in names):
        return f"there's nothing in its /usr/bin, so nobody can start the program. {MAKEPKG}"
    with tempfile.TemporaryDirectory() as d:
        tar("-xf", path, "-C", d, "--", *wanted[:200])
        for n in wanted[:200]:
            p = os.path.join(d, n)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            if n.endswith(".jar"):
                if why := zipped(p, jar):
                    return f"the {os.path.basename(n)} in it is broken: {why}"
                continue
            with open(p, "rb") as f:
                text = f.read(20_000)
            if text.startswith(b"#!"):
                for m in re.finditer(r"(?<![\w$}/.])/((?:usr|opt)/[^\s\"'$:;]+\.jar)\b", text.decode("utf-8", "replace")):
                    if m[1] not in names:
                        return f"/{n} starts /{m[1]}, but that isn't in the package"
    return ""


def deb(path):
    with open(path, "rb") as f:
        names = []
        if f.read(8) == b"!<arch>\n":
            while len(head := f.read(60)) == 60:
                names.append(head[:16].decode("ascii", "replace").strip().rstrip("/"))
                size = int(head[48:58])
                f.seek(size + size % 2, 1)
    if "debian-binary" in names and all(any(n.startswith(part) for n in names) for part in ("control.tar", "data.tar")):
        return ""
    return "it isn't a Debian package inside. Make it with dpkg-deb --root-owner-group -b FOLDER, where the folder has a DEBIAN/control"


def apk(path):
    with zipfile.ZipFile(path) as z:
        return "" if "AndroidManifest.xml" in z.namelist() else "it isn't an Android app inside, there's no AndroidManifest.xml. Build it with Gradle"


def dmg(path):
    with open(path, "rb") as f:
        f.seek(-min(512, os.path.getsize(path)), 2)
        return "" if f.read(4) == b"koly" else "it isn't a disk image for Mac inside"


def zipped(path, look=lambda p: ""):
    try:
        return look(path)
    except (zipfile.BadZipFile, EOFError, IndexError, struct.error):
        return "it's damaged"


def problem(path):
    """Why a file can't be used, with what to do about it. "" when nothing is wrong, or when it can't be told."""
    low = path.lower()
    ending = os.path.splitext(low)[1]
    try:
        if os.path.getsize(path) > MOST:
            return ""
        if ARCH.search(low):
            return arch(path)
        if ending in STARTS:
            with open(path, "rb") as f:
                good = f.read(8).startswith(STARTS[ending])
            return "" if good else f"it isn't a real {ending} inside. That needs {HOW[ending]}"
        if ending in (".deb", ".dmg"):
            return {".deb": deb, ".dmg": dmg}[ending](path)
        if ending in (".jar", ".apk"):
            return zipped(path, {".jar": jar, ".apk": apk}[ending])
        if ending == ".zip":
            return "" if zipfile.is_zipfile(path) else "it's damaged"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return ""


def problems(paths):
    return {p: why for p in paths if (why := problem(p))}


CRASH = re.compile(r"^(?:Exception in thread .*|Traceback \(most recent.*|Error: (?!.*JavaFX).*|Caused by: .*)(?:\n.*){0,6}", re.M)
GONE = re.compile(r"^.*(?:not found|No such file or directory|Permission denied|cannot execute).*", re.M)      # when it ended by itself
# nobody types anything here, it gets no file to open, and a library may be missing here: that it ends then is no mistake
ALONE = re.compile(r"EOFError|KeyboardInterrupt|cannot open shared object file|HeadlessException|Fontconfig head is null|No X11 DISPLAY|Can't connect to X11|NoSuchElementException|java\.util\.Scanner|length 0\b|Connection ?Exception|UnknownHost|BindException")
TIME = 9
KEYS = """"$@" & P=$!
if command -v xdotool >/dev/null; then
  sleep 3
  xdotool mousemove 640 400 click 1 key space
  for K in Return Up space Down Left Right space; do sleep 0.3; xdotool key $K; done
fi
wait $P"""


def installed(path):
    """What goes wrong when an Arch package is installed and its program started. Only for the safe computer."""
    if not shutil.which("pacman") or not shutil.which("sudo"):
        return ""
    got = subprocess.run(["sudo", "-n", "pacman", "-U", "--noconfirm", path], capture_output=True, text=True, errors="replace", timeout=90)
    if got.returncode:
        bad = re.findall(r"^(?:error: |warning: cannot resolve ).*", got.stderr, re.M)
        # (a download that fails says nothing about the package)
        return "" if re.search(r"failed retrieving|failed to (?:synchronize|retrieve)", got.stderr) or not bad else "pacman can't install it:\n" + "\n".join(bad)[:600] + "\n"
    name = subprocess.run(["pacman", "-Qpq", path], capture_output=True, text=True).stdout.strip()
    listed = subprocess.run(["pacman", "-Qlq", name], capture_output=True, text=True).stdout.splitlines()
    for p in [f for f in listed if re.match(r"/usr/(local/)?bin/[^/]+$", f)][:2]:
        if not os.access(p, os.X_OK):
            return f"{p} in it can't be started, it isn't marked as a program (chmod 755)"
        if why := crash([p]):
            return f"{p} " + why
    return ""


def start(path):
    """What a Java program says when it's started and crashes. Only for the safe computer: this runs it."""
    with zipfile.ZipFile(path) as z:
        if "META-INF/MANIFEST.MF" not in z.namelist() or b"Main-Class:" not in z.read("META-INF/MANIFEST.MF"):
            return ""
    return crash(["java", "-jar", os.path.abspath(path)]) if shutil.which("java") else ""


def crash(command):
    """What a program says when it's started, gets some keys and crashes."""
    # with a screen of its own it also gets a click and some keys: many mistakes only show then
    screen = ["xvfb-run", "-a", "sh", "-c", KEYS, "sh"] if shutil.which("xvfb-run") else []
    with tempfile.TemporaryFile("w+", errors="replace") as out, tempfile.TemporaryDirectory() as d:
        p = subprocess.Popen([*screen, *command], cwd=d, stdin=subprocess.DEVNULL, stdout=out,
                             stderr=subprocess.STDOUT, start_new_session=True)
        ends = time.monotonic() + TIME
        while p.poll() is None and time.monotonic() < ends:
            time.sleep(0.2)
        ended = p.poll()
        for how in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, how)
            except OSError:
                break
            time.sleep(0.5)
        p.wait()
        out.seek(0)
        said = out.read(200_000)
    m = CRASH.search(said) or (GONE.search(said) if ended else None)
    return f"it was started to try it, and it crashed:\n{m[0][:900]}\n" if m and not ALONE.search(said) else ""


CRASHED = "~/.mcos-crashed.json"


def crashed(change=None):
    """{file: [when it was made, why it crashed]} of what was started in this computer, so that it's still known later."""
    path = os.path.expanduser(CRASHED)
    try:
        with open(path, encoding="utf-8") as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    if change:
        known = {p: k for p, k in {**known, **change}.items() if k[1] and os.path.exists(p)}
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(known, f)
        except OSError:
            pass
    return known


def main(argv):
    started = argv[:1] == ["--start"]
    paths = argv[started:]
    bad = problems(paths)
    for ending, look in ((ARCH, installed), (re.compile(r"\.jar$"), start)) if started else ():
        if these := [p for p in paths if ending.search(p) and p not in bad]:
            newest = max(these, key=os.path.getmtime)
            try:
                why = zipped(newest, look)
            except (OSError, subprocess.SubprocessError):
                why = ""
            crashed({newest: [os.stat(newest).st_mtime_ns, why]})
            if why:
                bad[newest] = why
            break                       # (the .jar is in the package)
    for p, (when, why) in () if started else crashed().items():
        if p in paths and p not in bad and os.path.exists(p) and os.stat(p).st_mtime_ns == when:
            bad[p] = why
    return bad


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
