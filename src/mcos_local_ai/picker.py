# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the answers to a few questions plus this computer's specs into the best model."""

import re
from dataclasses import dataclass

from . import catalog, fit

USES = {
    "chat": "Chat and ask questions",
    "coding": "Write code in its own safe computer (a virtual machine)",
    "coding_local": "Write code on this computer (asks you before changing anything)",
    "writing": "Write stories, essays and emails",
    "learning": "Homework and learning",
    "game": "Let it play Minecraft (with the AI control mod)",
    "support": "Talk about how I feel (private and encrypted)",
    "art": "Make pictures (AI art)",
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
    return checked, bad
