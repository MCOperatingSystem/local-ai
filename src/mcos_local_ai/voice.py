# SPDX-License-Identifier: GPL-3.0-or-later
"""Talking with the assistant: what's said into the microphone becomes text, and answers are read
aloud. All of it on this computer's processor, so the graphics card stays free for the AI, and no
sound is sent anywhere or saved.

Uses sherpa-onnx (Apache 2.0) from PyPI, NVIDIA's Parakeet v3 to hear (25 European languages, CC BY
4.0) and Kokoro (English, Apache 2.0) or a Piper voice to speak. They're downloaded the first time."""

import array
import base64
import hashlib
import json
import locale
import math
import os
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import urllib.request
import zipfile

from . import config, osdep, paths

VERSION = "1.13.6"
FILES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
EAR = ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
       "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d")
ENGLISH = ("tts-models/kokoro-int8-en-v0_19.tar.bz2",
           "c9f0dd393615805b0bab050c340834d5e684e732aec91c0e860cd30e982c08bd")
# a second voice for people whose language isn't English
VOICES = {"de": "de_DE-thorsten", "fr": "fr_FR-siwis", "es": "es_ES-davefx", "it": "it_IT-paola",
          "pl": "pl_PL-darkman", "pt": "pt_BR-faber", "nl": "nl_NL-ronnie", "cs": "cs_CZ-jirka",
          "sl": "sl_SI-artur", "hu": "hu_HU-anna", "uk": "uk_UA-ukrainian_tts", "ru": "ru_RU-irina",
          "tr": "tr_TR-dfki", "sv": "sv_SE-nst", "ro": "ro_RO-mihai", "sk": "sk_SK-lili",
          "sr": "sr_RS-serbski_institut", "fi": "fi_FI-harri", "da": "da_DK-talesyntese",
          "nb": "no_NO-talesyntese", "zh": "zh_CN-huayan", "vi": "vi_VN-vais1000"}
LIB = "lib-" + VERSION       # (from 2.0 on it can't pronounce words by itself any more)
GB = 0.65                     # to download, about
RATE = 16000


class VoiceError(Exception):
    pass


def root():
    return os.path.join(paths.root(), "voice")


def language():
    if not osdep.LINUX:
        return (osdep.language() or "en").replace("-", "_").split("_")[0].lower()
    return (locale.getlocale()[0] or os.environ.get("LANG") or "en").replace("-", "_").split("_")[0].lower()


def other():
    """The person's own language, when there's a voice for it."""
    lang = config.load().get("voice_language") or language()
    return lang if lang in VOICES else None


def ready():
    return all(os.path.isdir(os.path.join(root(), d)) for d in [LIB, "ear", "en"] + (
        [other()] if other() else []))


# --- downloading -----------------------------------------------------------------------------------

def _fetch(url, dest, sha, tell, cancelled):
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "mcos-local-ai"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total, done = int(r.headers.get("Content-Length") or 0), 0
        while chunk := r.read(1 << 20):
            if cancelled():
                raise VoiceError("Stopped.")
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            tell(done, total)
    if sha and h.hexdigest() != sha:
        raise VoiceError("The download was damaged on the way. Try again.")


def _library():
    """(address, sha256) of sherpa-onnx's library for this processor. It doesn't depend on the Python
    version."""
    req = urllib.request.Request(f"https://pypi.org/pypi/sherpa-onnx-core/{VERSION}/json",
                                 headers={"User-Agent": "mcos-local-ai"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rows = json.load(r)["urls"]
    system, chip = "manylinux" if osdep.LINUX else "macosx" if osdep.MAC else "win", platform.machine()
    hit = next((u for u in rows if "-none-" + system in u["filename"] and u["filename"].endswith(
        (chip.lower() if osdep.WINDOWS else chip) + ".whl")), None)
    if hit is None:
        raise VoiceError("Talking isn't available for this computer's processor yet.")
    return hit["url"], hit["digests"]["sha256"]


def install(progress=lambda text, part: None, cancelled=lambda: False):
    """Downloads what's missing. Every part only counts once it's complete."""
    os.makedirs(root(), exist_ok=True)
    todo = []
    if not os.path.isdir(os.path.join(root(), LIB)):
        todo.append((LIB, None, None))
    piper = f"tts-models/vits-piper-{VOICES[other()]}-medium.tar.bz2" if other() else ""
    todo += [(d, FILES + f, sha) for d, f, sha in (("ear", *EAR), ("en", *ENGLISH), (other(), piper, None))
             if d and not os.path.isdir(os.path.join(root(), d))]
    new, pack = os.path.join(root(), "new"), os.path.join(root(), "download")
    for i, (name, url, sha) in enumerate(todo, 1):
        def tell(done, total, i=i):
            progress(f"Downloading what's needed to talk ({i} of {len(todo)})", done / total if total else None)
        shutil.rmtree(new, ignore_errors=True)
        os.makedirs(new)
        try:
            if url is None:
                url, sha = _library()
                _fetch(url, pack, sha, tell, cancelled)
                with zipfile.ZipFile(pack) as z:
                    z.extractall(new)
                src = new
            else:
                _fetch(url, pack, sha, tell, cancelled)
                progress("Unpacking", None)
                with tarfile.open(pack) as t:
                    t.extractall(new, filter="data")
                src = os.path.join(new, os.listdir(new)[0])
            os.rename(src, os.path.join(root(), name))
        except (OSError, tarfile.TarError, zipfile.BadZipFile) as e:
            raise VoiceError(f"The download didn't work: {getattr(e, 'reason', None) or e}") from e
        finally:
            shutil.rmtree(new, ignore_errors=True)
            if os.path.exists(pack):
                os.remove(pack)
    for d in os.listdir(root()):
        if d.startswith("lib-") and d != LIB:
            shutil.rmtree(os.path.join(root(), d), ignore_errors=True)


def remove():
    stop()
    shutil.rmtree(root(), ignore_errors=True)


# --- the process that hears and speaks ----------------------------------------------------------------

_lock = threading.RLock()
_worker = None


def _ask(**d):
    global _worker
    with _lock:
        if _worker is None or _worker.poll() is not None:
            _worker = subprocess.Popen([*osdep.module("voice_worker"), root(), LIB],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
        try:
            _worker.stdin.write(json.dumps(d).encode() + b"\n")
            _worker.stdin.flush()
            r = json.loads(_worker.stdout.readline())
        except (OSError, ValueError) as e:
            _worker = None
            raise VoiceError("The part that hears and speaks stopped. Try again.") from e
    if r.get("error"):
        raise VoiceError(r["error"])
    return r


def warm():
    _ask(do="hear")


def hear(sound):
    """The words in a recording (16 bit, 16 kHz, one channel)."""
    return _ask(do="hear", sound=base64.b64encode(sound).decode())["text"]


def stop():
    global _worker
    w, _worker = _worker, None
    if w and w.poll() is None:
        w.kill()


COMMON = {"the", "and", "is", "of", "to", "you", "that", "it", "for", "with", "this", "are", "your", "have", "can", "not", "i", "a"}


def english(text):
    words = re.findall(r"[^\W\d_]+", text.lower())
    return not words or sum(w in COMMON for w in words) / len(words) > 0.12


def speakable(md):
    """An answer the way one would read it to someone: no code, links or signs."""
    md = re.sub(r"(?ms)^\s*(```|~~~).*?(^\s*\1\s*$|\Z)", "\n", md)
    md = re.sub(r"(?m)^\s*\|?[\s:|-]*-{2,}[\s:|-]*$", "", md)
    md = re.sub(r"\[\\?\[\d+\\?\]\]\([^)]*\)|\[\d+\]", "", md)
    md = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"https?://\S+", "", md)
    md = re.sub(r"(?m)^\s*(#{1,6}|[-*+>]|\d+[.)])\s+", "", md)
    md = re.sub(r"[*_`#|~]+", " ", md)
    md = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", md)
    return re.sub(r"[ \t]+", " ", md).strip()


def sentences(text, most=280):
    """Pieces short enough that the first one is heard soon."""
    out = []
    for line in text.split("\n"):
        cur = ""
        for s in re.split(r"(?<=[.!?…:;])\s+", line.strip()):
            while len(s) > most:
                cut = max(s.rfind(" ", 0, most), 1)
                out += [x for x in (cur, s[:cut]) if x]
                cur, s = "", s[cut:].strip()
            if cur and len(cur) + len(s) > (120 if not out else most):
                out.append(cur)
                cur = ""
            cur = f"{cur} {s}".strip()
        if cur:
            out.append(cur if re.search(r"\w", cur) else "")
    return [x for x in out if x]


# --- microphone and speakers -------------------------------------------------------------------------------

def _recorder():
    if not osdep.LINUX:
        return [*osdep.module("sound"), "record", str(RATE)]
    for argv in (["parec", "--raw", "--format=s16le", f"--rate={RATE}", "--channels=1", "--latency-msec=60",
                  "--client-name=MCOS AI"],
                 ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"]):
        if shutil.which(argv[0]):
            return argv
    raise VoiceError("Nothing here can record sound. Install the program parec (package pulseaudio-utils, on Arch "
                     "libpulse).")


def _player(rate):
    if not osdep.LINUX:
        return [*osdep.module("sound"), "play", str(rate)]
    for argv in (["paplay", "--raw", "--format=s16le", f"--rate={rate}", "--channels=1", "--client-name=MCOS AI"],
                 ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1"]):
        if shutil.which(argv[0]):
            return argv
    raise VoiceError("Nothing here can play sound. Install the program paplay (package pulseaudio-utils, on Arch "
                     "libpulse).")


def loudness(chunk):
    a = array.array("h", chunk[:len(chunk) // 2 * 2])
    return math.sqrt(sum(x * x for x in a) / len(a)) if a else 0


class Ears:
    """Decides from the loudness when someone has started and finished talking."""

    def __init__(self, pause=1.3, chunk=0.1):
        self.need, self.pause, self.chunk = 3, int(pause / chunk), chunk
        self.floor, self.loud, self.quiet, self.talked = None, 0, 0, False

    def add(self, level):
        """True once they've finished."""
        self.floor = level if self.floor is None else min(level, self.floor * 1.01 + 0.5)
        if level > max(250, self.floor * 3):
            self.loud, self.quiet = self.loud + 1, 0
            self.talked = self.talked or self.loud >= self.need
        else:
            self.quiet += 1
            if self.quiet > 3:
                self.loud = 0
        return self.talked and self.quiet >= self.pause


def record(stopped, level=lambda x: None, by_itself=False, longest=300, nothing=None):
    """Records until stopped() (or, by_itself, until they've finished). None when nobody said
    anything for so many seconds (nothing)."""
    try:
        p = subprocess.Popen(_recorder(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise VoiceError(f"The microphone can't be used: {e.strerror}") from e
    size, out, ears, heard = RATE // 10 * 2, [], Ears(), 0
    try:
        while not stopped() and len(out) < longest * 10:
            chunk = p.stdout.read(size)
            if not chunk:
                why = p.stderr.read().decode("utf-8", "replace").strip()
                raise VoiceError("The microphone can't be used. Is one connected and switched on? " + why[:200])
            out.append(chunk)
            heard += 1
            now = loudness(chunk)
            level(min(1.0, now / 6000))
            if by_itself:
                if ears.add(now):
                    break
                if not ears.talked:
                    del out[:-15]         # only the last moment before they start
                    if nothing and heard > nothing * 10:
                        return None
    finally:
        p.kill()
        p.wait()
    return b"".join(out)


def speak(text, stopped):
    """Reads it aloud; the next sentence is made while one is heard."""
    todo = sentences(speakable(text))
    made, full = [], threading.Condition()

    def make():
        for s in todo:
            if stopped():
                break
            try:
                r = _ask(do="say", text=s, voice="en" if english(text) or not other() else other(), speaker=0)
            except VoiceError as e:
                r = e
            with full:
                made.append(r)
                full.notify()
                while len(made) > 2 and not stopped():
                    full.wait(0.2)
        with full:
            made.append(None)
            full.notify()
    threading.Thread(target=make, daemon=True).start()
    while not stopped():
        with full:
            while not made and not stopped():
                full.wait(0.2)
            r = made.pop(0) if made else None
            full.notify()
        if r is None:
            return
        if isinstance(r, VoiceError):
            raise r
        if not r["sound"]:
            continue
        p = subprocess.Popen(_player(r["rate"]), stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=_feed, args=(p, base64.b64decode(r["sound"])), daemon=True).start()
        while p.poll() is None:
            if stopped():
                p.kill()
            try:
                p.wait(0.1)
            except subprocess.TimeoutExpired:
                pass


def _feed(p, sound):
    try:
        p.stdin.write(sound)
        p.stdin.close()
    except OSError:
        pass                              # it was stopped
