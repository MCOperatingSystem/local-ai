# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the answers to a few questions plus this computer's specs into the best model."""

import copy
import re
from dataclasses import dataclass

from . import catalog, fit

USES = {
    "chat": "Chat and ask questions",
    "coding": "Write code in its own safe computer (a virtual machine)",
    "coding_local": "Write code on this computer (asks you before changing anything)",
    "writing": "Write stories, essays and emails",
    "learning": "Homework and learning",
    "game": "Let it play Minecraft (an empty AI that learns from points)",
    "support": "Talk about how I feel (private and encrypted)",
    "art": "Make pictures (\"AI art\")",
}

CONTEXT = {"normal": 8192, "long": 32768}

# private talk: never models with their safety training removed
UNSAFE = re.compile(r"uncensor|abliterat|nsfw|lewd|erotic|unfiltered|jailbr|dolphin|\bevil",
                    re.I)


@dataclass
class Choice:
    model: dict
    fit: fit.Fit
    score: float
    resolved: object = None     # catalog.Resolved once looked up on Hugging Face
    helper: object = None       # coding: a small model for easy jobs (another Choice)

    @property
    def size(self):
        return self.resolved.size if self.resolved else catalog.estimated_size(self.model)


# uses that are rated like another one in the catalog
SAME_AS = {"coding_local": "coding"}


def score(model, f, use, prefer):
    quality = model.get("uses", {}).get(SAME_AS.get(use, use), 0)
    if prefer == "fast":
        return quality * 0.6 + min(f.speed, 50) * 0.8
    return quality + min(f.speed, 30) * 0.15


def rank(models, specs, use, prefer="smart", ctx=8192):
    """All catalog models for this use: (runs well, best first), (won't run well)."""
    good, bad = [], []
    for m in models:
        if use in ("coding", "coding_local") and not m.get("tools"):
            continue
        if not m.get("uses", {}).get(SAME_AS.get(use, use)):
            continue
        if use == "support" and (UNSAFE.search(m["repo"]) or UNSAFE.search(m.get("name", ""))):
            continue
        f = fit.check(m, catalog.estimated_size(m), specs, ctx)
        c = Choice(m, f, score(m, f, use, prefer))
        (good if f.ok else bad).append(c)
    good.sort(key=lambda c: -c.score)
    bad.sort(key=lambda c: c.model["params_b"])
    return good, bad


def recommend(models, specs, use, prefer="smart", ctx=8192, resolve=catalog.resolve, want=4):
    """Like rank(), but checks the real files on Hugging Face for the best `want` models
    (their real size can differ from the estimate, which can move them to `bad`)."""
    good, bad = rank(models, specs, use, prefer, ctx)
    checked = []
    for c in good:
        if len(checked) >= want:
            break
        r = resolve(c.model)
        if r is None:
            continue
        f = fit.check(c.model, r.size, specs, ctx)
        c = Choice(c.model, f, score(c.model, f, use, prefer), r)
        (checked if f.ok else bad).append(c)
    checked.sort(key=lambda c: -c.score)
    if use in ("coding", "coding_local"):
        for c in checked:
            c.helper = helper_for(models, specs, c, resolve)
    return checked, bad


# --- crash diagnostics: a small, quick model that reads crash reports ----------------------

DIAG_MAX_PARAMS = 8

def diagnostics_choices(models, specs, resolve=catalog.resolve):
    """Small models that run well here for reading crash reports, best first."""
    small = [m for m in models if m.get("params_b", 99) <= DIAG_MAX_PARAMS]
    good, _ = recommend(small, specs, "learning", prefer="fast", resolve=resolve, want=3)
    return good


# --- the coding helper's helper: "no tractor for a gram of sugar" -------------------------

HELPER_MAX_PARAMS = 8      # billions
HELPER_MIN_SPEED = 15      # it's only worth it if it's really quick
HELPER_CTX = 8192


def leftover(specs, f):
    """This computer's specs minus what the main model `f` (a fit.Fit) takes."""
    s = copy.copy(specs)
    s.gpus = [copy.copy(g) for g in specs.gpus]
    if s.gpu and f.need_vram:
        s.gpu.vram = max(0, s.gpu.vram - f.need_vram)
    s.ram_total = max(0, s.ram_total - f.need_ram)
    return s


def helper_for(models, specs, main, resolve=catalog.resolve):
    """A small, fast coding model that fits next to `main` (a Choice), or None."""
    if main.model["params_b"] <= HELPER_MAX_PARAMS:
        return None                       # the main model is already a small one
    room = leftover(specs, main.fit)
    picks = []
    for m in models:
        if (m["id"] == main.model["id"] or not m.get("tools")
                or m["params_b"] > HELPER_MAX_PARAMS or not m.get("uses", {}).get("coding")):
            continue
        f = fit.check(m, catalog.estimated_size(m), room, HELPER_CTX)
        if f.ok and f.speed >= HELPER_MIN_SPEED:
            picks.append(Choice(m, f, m["uses"]["coding"] + min(f.speed, 60) * 0.2))
    for c in sorted(picks, key=lambda c: -c.score):
        r = resolve(c.model)
        if r is None:
            continue
        f = fit.check(c.model, r.size, room, HELPER_CTX)
        if f.ok and f.speed >= HELPER_MIN_SPEED:
            return Choice(c.model, f, c.score, r)
    return None
