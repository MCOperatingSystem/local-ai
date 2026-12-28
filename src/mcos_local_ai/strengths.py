# SPDX-License-Identifier: GPL-3.0-or-later
"""What each AI is good at, so that the manager of a team (crew.py) gives every task to the right one.

Own AIs have their scores in the catalog. For companies' AIs these are our own estimates, by maker: a rough
order is enough to choose. An own AI that's good enough goes first: it costs nothing, and what it reads
stays at home."""

import re

from . import catalog, ratings

# kind of work -> (what it's for, what an AI that does it is called, its score in the catalog)
KINDS = {
    "code": ("programs, scripts, websites, finding bugs", "Coder", "coding"),
    "writing": ("stories, texts, translations", "Writer", "writing"),
    "dark": ("dark, rude or edgy humour and stories for adults", "Writer", "writing"),
    "thinking": ("research, maths, plans, checking facts", "Thinker", "learning"),
    "general": ("anything else", "Helper", "chat")}
ONLINE = {  # maker: how good its big ones are at each kind
    "anthropic": (re.compile(r"claude", re.I), {"code": 95, "writing": 93, "dark": 35, "thinking": 93, "general": 92}),
    "openai": (re.compile(r"gpt|\bo\d|codex", re.I),
               {"code": 93, "writing": 88, "dark": 35, "thinking": 95, "general": 92}),
    "gemini": (re.compile(r"gemini", re.I), {"code": 89, "writing": 88, "dark": 40, "thinking": 94, "general": 91}),
    "xai": (re.compile(r"grok", re.I), {"code": 85, "writing": 86, "dark": 92, "thinking": 90, "general": 88}),
    "deepseek": (re.compile(r"deepseek", re.I), {"code": 88, "writing": 80, "dark": 55, "thinking": 90, "general": 85}),
    "mistral": (re.compile(r"mistral|devstral|codestral|magistral", re.I),
                {"code": 80, "writing": 82, "dark": 60, "thinking": 80, "general": 82})}
GOOD = 60                     # an own AI from here on is good enough to go before an online one
SHY = 0.6                     # most own AIs hold back with dark humour
QUICK = 12                    # what a company's small, quick AI is worse


def own(model, kind):
    """0 to 100 for an AI that runs at home."""
    entry = ratings._entry(model, catalog.load(refresh=False)) or ratings._by_size(model)
    uses = (entry or {}).get("uses") or {}
    score = uses.get(KINDS[kind][2]) or uses.get("chat") or 40
    if entry and "computer" in uses:
        return 0                  # it only looks at screens
    if re.search(r"cod(er|ing)|devstral", model, re.I) and kind != "code" and "coding" not in uses:
        score -= 15
    return score * (SHY if kind == "dark" else 1)


def online(kind_of, model, kind):
    """0 to 100 for a company's AI. kind_of: the connection's kind."""
    scores = next((s for k, (_, s) in ONLINE.items() if k == {"chatgpt": "openai"}.get(kind_of, kind_of)), None)
    if scores is None:            # a place that has many makers' AIs
        scores = next((s for name, s in ONLINE.values() if name.search(model)), None)
    if scores is None:
        return own(model, kind)
    return scores[kind] - (QUICK if ratings.SMALL.search(model) else 0)


def words(score_of):
    """The two or three kinds an AI is best at, for the manager to read."""
    order = sorted(KINDS, key=lambda k: -score_of(k))
    return ", ".join(k for k in order if score_of(k) >= score_of(order[0]) - 6)
