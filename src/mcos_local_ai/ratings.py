# SPDX-License-Identifier: GPL-3.0-or-later
"""How fast and how smart each AI is, as 1 to 5 dots, so nobody has to know model names.

Smart comes from the catalog. Speed is how it runs on the computer that does the thinking (this one
or the home PC): estimated from its hardware (fit.py) until it has answered there, then measured.
An AI that thinks before it answers counts as slower, because that's how waiting for it feels.
The phone app rates the same way (android/core, Models.kt)."""

import json
import os
import re
import threading
from dataclasses import dataclass

from . import catalog, fit, hardware, paths, remote

SPEED_STEPS = (6, 12, 22, 40)      # words per second for 2, 3, 4 and 5 dots
SMART_STEPS = (45, 60, 75, 90)     # the catalog's "chat" score; 5 is for the big online AIs
THINKING = 0.5                     # what's left of the speed when it thinks first
CTX = 16384

_lock = threading.Lock()
_specs = {}


@dataclass
class Rating:
    speed: int = 0                 # dots, 0 = not known
    smart: int = 0
    pace: float = 0                # words per second and score behind them, to compare two
    score: float = 0
    about: str = ""

    @property
    def text(self):
        parts = [f"{n} {'●' * v}{'○' * (5 - v)}" for n, v in (("Speed", self.speed),
                                                              ("Smart", self.smart)) if v]
        return "   ".join(parts)


def dots(value, steps):
    return 1 + sum(value >= s for s in steps)


# --- how fast it really was -----------------------------------------------------------------------

def _file():
    return os.path.join(paths.root(), "speeds.json")


def _where():
    r = remote.active()
    return str(r.get("server") or r.get("name") or r["host"]) if r else "here"


def _load():
    try:
        with open(_file()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def note(model, done):
    """Remembers the speed of an answer; `done` is Ollama's last line of it."""
    count, took = done.get("eval_count") or 0, done.get("eval_duration") or 0
    if count < 30 or took <= 0:
        return                     # too short to tell
    now = count / (took / 1e9)
    with _lock:
        d = _load()
        here = d.setdefault(_where(), {})
        here[model] = round((here[model] + now) / 2 if model in here else now, 1)
        try:
            tmp = _file() + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, _file())
        except OSError:
            pass


# --- the ratings ----------------------------------------------------------------------------------

def specs():
    where = _where()
    if where not in _specs:
        _specs[where] = hardware.detect(paths.root())
    return _specs[where]


def _entry(name, models):
    n = name.lower()
    return next((m for m in models if n == (m.get("ollama") or "-").lower()
                 or n.startswith(f"hf.co/{m['repo']}:".lower())), None)


def known(name):
    """What the list says about an own AI, or None."""
    return _entry(name, catalog.load(refresh=False))


def _by_size(name):
    """An AI that isn't in the catalog: bigger ones are smarter."""
    m = re.search(r"(?<![\w.])e?(\d+(?:\.\d+)?)b(?![a-z])", name, re.I)
    if not m or not float(m[1]):
        return None
    size = float(m[1])
    score = next((s for upto, s in ((2.5, 30), (6, 48), (17, 62)) if size < upto), 76)
    return {"params_b": size, "uses": {"chat": score}}


def of(model, size=None, entry=None):
    """An own AI on the computer it runs on."""
    m = entry or _entry(model, catalog.load(refresh=False)) or _by_size(model)
    pace = _load().get(_where(), {}).get(model, 0)
    if not m:
        return Rating(dots(pace, SPEED_STEPS) if pace else 0, 0, pace)
    if not pace:
        pace = fit.check(m, size or fit.estimate_size(
            m["params_b"], (m.get("quants") or ["Q4_K_M"])[0]), specs(), CTX).speed
    if m.get("thinks"):
        pace *= THINKING
    score = (m.get("uses") or {}).get("chat", 0)
    return Rating(dots(pace, SPEED_STEPS), dots(score, SMART_STEPS) if score else 0, pace, score,
                  m.get("about", ""))


SMALL = re.compile(r"nano|(?<![a-z])mini(?!max)|lite|small|tiny|flash|haiku|instant|turbo|fast", re.I)
DEEP = re.compile(r"\bpro\b|opus|fable|reason|think|max\b|ultra|large", re.I)
COMPANIES = ("anthropic", "openai", "chatgpt", "gemini", "xai", "mistral", "deepseek")


def online(kind, model):
    """A company's AI. Companies name their quick ones and their strong ones, which is all that
    can be known without trying them; one that says nothing gets no rating."""
    if kind in COMPANIES:
        if SMALL.search(model):
            return Rating(5, 4)
        return Rating(3 if DEEP.search(model) else 4, 5)
    m = _by_size(model)
    return Rating(5 if kind == "groq" else 4, dots(m["uses"]["chat"], SMART_STEPS)) if m else Rating()


def best(rated):
    """{key: "fastest" / "smartest"} for own AIs, given {key: Rating}."""
    out = {}
    if len(rated) > 1:
        for word, by in (("fastest", "pace"), ("smartest", "score")):
            order = sorted(rated, key=lambda k: -getattr(rated[k], by))
            if getattr(rated[order[0]], by) > getattr(rated[order[1]], by):
                out[order[0]] = f"{out[order[0]]} and {word}" if order[0] in out else word
    return out
