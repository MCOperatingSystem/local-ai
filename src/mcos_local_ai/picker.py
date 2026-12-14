# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the answers to a few questions plus this computer's specs into the best model."""

from dataclasses import dataclass

from . import catalog, fit

USES = {
    "chat": "Chat and ask questions",
    "coding": "Write code (it gets its own computer to work on)",
    "writing": "Write stories, essays and emails",
    "learning": "Homework and learning",
    "game": "Let it play Minecraft (with the AI control mod)",
    "art": "Make pictures (AI art)",
}

CONTEXT = {"normal": 8192, "long": 32768}


@dataclass
class Choice:
    model: dict
    fit: fit.Fit
    score: float
    resolved: object = None     # catalog.Resolved once looked up on Hugging Face

    @property
    def size(self):
        return self.resolved.size if self.resolved else catalog.estimated_size(self.model)


def score(model, f, use, prefer):
    quality = model.get("uses", {}).get(use, 0)
    if prefer == "fast":
        return quality * 0.6 + min(f.speed, 50) * 0.8
    return quality + min(f.speed, 30) * 0.15


def rank(models, specs, use, prefer="smart", ctx=8192):
    """All catalog models for this use: (runs well, best first), (won't run well)."""
    good, bad = [], []
    for m in models:
        if use == "coding" and not m.get("tools"):
            continue
        if not m.get("uses", {}).get(use):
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
