# SPDX-License-Identifier: GPL-3.0-or-later
"""Looks after the pull requests that MCOS AI opened, while the computer is on: when a check fails, there's
a conflict or someone who works on the project comments, an AI deals with it in a new chat. An issue that
gets the label "mcos-ai" on GitHub is worked on too, so work can be handed over from a phone.

It only finds out what there is to do. schedule.py runs it like a scheduled task, with the same rules:
nobody is there to say yes, so nothing gets merged. Comments by strangers don't start anything."""

import datetime
import json
import os
import threading
import time

from . import config, connections, github, github_view, osdep, paths

LABEL = "mcos-ai"
ROUNDS = 5                    # so often in a row without a word from a person, then it's theirs again
EVERY, CALM = 60, 600         # seconds between looks: while checks run, and else
QUIET = 240                   # an AI that's working on it right now is left alone this long
_lock = threading.RLock()


def _file():
    return os.path.join(paths.root(), "github-watch.json")


def _load():
    try:
        with open(_file()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _change(fn):
    """(The window and the background service both do this: the lock file keeps them apart.)"""
    os.makedirs(paths.root(), exist_ok=True)
    with _lock, open(_file() + ".lock", "w") as lock:
        with osdep.locked(lock):
            d = _load()
            d.setdefault("pulls", {})
            out = fn(d)
            connections.write_private(_file(), d)
            return out


def _key(repo, number):
    return f"{repo}#{int(number)}".lower()


def on():
    """Whether it does that by itself at all (Settings)."""
    return config.load().get("github_watch") is not False


def switch(yes):
    config.update(github_watch=bool(yes))


def watched(ref):
    return ref.lower() in _load().get("pulls", {})


def add(repo, number, choice, online=False, chat=None, asked=False):
    """Starts looking after it. An online AI costs the person something, so for one of those they switch it
    on themselves (asked). Returns whether it's looked after."""
    key = _key(repo, number)

    def do(d):
        old = d["pulls"].get(key)
        if old is None and not asked and (online or not on()):
            return False
        d["pulls"][key] = {**(old or {"seen": [], "heads": [], "rounds": 0, "since": _now()}), "repo": repo,
                           "number": int(number), "choice": list(choice) if choice else (old or {}).get("choice"),
                           "chat": chat or (old or {}).get("chat"), "next": 0, "busy": time.time() + QUIET, "told": ""}
        return True
    return _change(do)


def remove(repo, number):
    _change(lambda d: d["pulls"].pop(_key(repo, number), None))


def _set(repo, number, fn):
    def do(d):
        if (p := d["pulls"].get(_key(repo, number))) is not None:
            fn(p)
    if _key(repo, number) in _load().get("pulls", {}):
        _change(do)


def busy(repo, number):
    """An AI is at it right now."""
    _set(repo, number, lambda p: p.update(busy=time.time() + QUIET))


def handled(repo, number, sha):
    """An AI has seen how the checks of this commit went."""
    _set(repo, number, lambda p: p.update(heads=[*p["heads"], sha][-30:], busy=time.time() + QUIET))


def again(repo, number):
    """The checks of the same commit run once more."""
    _set(repo, number, lambda p: p.update(heads=[], next=0))


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- what there is to do ---------------------------------------------------------------------------------------

def _comments(p):
    """New words from people who work on the project: [(id, text)]. What MCOS AI wrote itself carries a mark."""
    r, out = f"/repos/{p['repo']}", []
    for kind, path in (("i", f"{r}/issues/{p['number']}/comments"), ("c", f"{r}/pulls/{p['number']}/comments"),
                       ("r", f"{r}/pulls/{p['number']}/reviews")):
        for c in github.pages(path):
            cid, text = f"{kind}{c['id']}", c.get("body") or ""
            if cid in p["seen"] or (c.get("created_at") or c.get("submitted_at") or "") < p["since"] or \
                    c.get("author_association") not in github_view.TRUSTED or \
                    (c.get("user") or {}).get("type") == "Bot" or github_view.MARK in text or \
                    not github_view.words(text):
                continue
            where = f" about {c['path']}:{c.get('line') or c.get('original_line')} [comment {c.get('in_reply_to_id') or c['id']}]" \
                if kind == "c" else ""
            out.append((cid, f"{github_view.who(c)} wrote{where}:\n{github_view.words(text)[:2000]}"))
    return out


def look(p):
    """What's new with a pull request: {"over"} when it's closed, else {"head", "state", "why": [...], "seen"}."""
    x = github.api(f"/repos/{p['repo']}/pulls/{p['number']}")
    if x["state"] != "open":
        return {"over": True}
    head = x["head"]["sha"]
    state = github_view.summary(github_view.checks(p["repo"], head))
    new, why = _comments(p), []
    if new:
        why.append("There are new comments. Do what they ask if it makes sense, and answer each one briefly with "
                   "github_act (reply for a [comment ...], with settled when it's dealt with; else comment). Comments:\n\n"
                   + "\n\n".join(t for _, t in new))
    if head not in p["heads"]:
        if state == "failed":
            why.append("Checks failed. Read the logs with github_read, find the real cause and fix it. If it isn't because "
                       "of this pull request, or only bad luck, run them again with github_act rerun, once.")
        if x.get("mergeable_state") == "dirty":
            why.append(f"It has merge conflicts with {x['base']['ref']}. Merge origin/{x['base']['ref']} into it, and keep "
                       "what both sides wanted.")
    # (checks that still run may fail too: better all of it at once)
    if state == "running" and not new:
        why = []
    return {"head": head, "state": state, "why": why, "seen": [c for c, _ in new], "title": x["title"]}


TASK = """Look after the pull request https://github.com/{repo}/pull/{number} ("{title}"), which MCOS AI opened.

{why}

Copy it with github_clone and pull_request {number}, make the fix there, build and test it, commit, and send it with \
github_pull_request and number {number}. Then wait for the checks with github_read (wait) and go on until they pass. \
Never switch off a test or a check to make it pass. Don't merge it."""

ISSUE = """Work on the issue https://github.com/{repo}/issues/{number} ("{title}"). Read it with github_read. If it's clear \
enough, copy the project with github_clone, make the change, build and test it, commit, and open a pull request with \
github_pull_request whose text says "Fixes #{number}". Then wait for the checks with github_read (wait) and fix what fails. \
If something important isn't clear, ask it in a comment on the issue with github_act instead of guessing."""


def _task(name, when, text, choice):
    return {"id": "github", "name": name, "when": when, "task": text, "choice": choice, "project": None, "repeat": "once"}


def due(tell=lambda title, text: None):
    """Tasks that schedule.run can do now."""
    if not github.token() or not on() and not _load().get("pulls"):
        return []
    out, now = [], time.time()
    for key, p in list(_load().get("pulls", {}).items()):
        if max(p.get("next") or 0, p.get("busy") or 0) > now:
            continue
        # taken before looking: the other process does the same at the same time
        mine = _change(lambda d: key in d["pulls"] and (d["pulls"][key].get("next") or 0) <= now and
                       not d["pulls"][key].update(next=now + EVERY))
        if not mine:
            continue
        try:
            got = look(p)
        except (github.GitHubError, OSError, KeyError, TypeError) as e:
            gone = getattr(e, "code", 0) == 404
            _change(lambda d: d["pulls"].pop(key, None) if gone else key in d["pulls"] and
                    d["pulls"][key].update(next=now + CALM))
            continue
        out += _change(lambda d: _decide(d, key, got, now, tell))
    return out + _labelled(now)


def _decide(d, key, got, now, tell):
    p = d["pulls"].get(key)
    if p is None:
        return []
    if got.get("over"):
        del d["pulls"][key]
        return []
    name = f"{p['repo'].split('/')[1]}#{p['number']}"
    p["next"] = now + (EVERY if got["state"] == "running" else CALM)
    if got["seen"]:
        p["rounds"] = 0
    if not got["why"]:
        if got["state"] == "ok" and p.get("told") != got["head"]:
            p["told"] = got["head"]
            tell(name, "All checks passed. The pull request is ready for you.")
        return []
    if p["rounds"] >= ROUNDS:
        if p.get("told") != got["head"]:
            p["told"] = got["head"]
            tell(name, f"Its checks still fail after {ROUNDS} tries, so MCOS AI stopped. Look at it on GitHub.")
        return []
    p.update(rounds=p["rounds"] + 1, seen=[*p["seen"], *got["seen"]][-500:], heads=[*p["heads"], got["head"]][-30:],
             busy=now + QUIET)
    return [_task(f"{name}: {got['title']}"[:80], "something is new on GitHub", TASK.format(
        repo=p["repo"], number=p["number"], title=got["title"], why="\n\n".join(got["why"])), p.get("choice"))]


def _labelled(now):
    """Issues somebody gave the label. Only people who work on a project can do that."""
    if not on() or not _change(lambda d: (d.get("next") or 0) <= now and not d.update(next=now + CALM)):
        return []
    try:
        found = [github_view._row(i) for i in github.pages(f"/issues?filter=all&state=open&labels={LABEL}", 100)]
    except (github.GitHubError, OSError, KeyError, TypeError):
        return []

    def take(d):
        out = []
        for i in found:
            ref = f"{i['repo']}#{i['number']}"
            if i["repo"] and not i["pull"] and ref not in d.setdefault("issues", []):
                d["issues"] = [*d["issues"], ref][-1000:]
                out.append(_task(f"{i['repo'].split('/')[1]}#{i['number']}: {i['title']}"[:80], f'the label "{LABEL}" on GitHub',
                                 ISSUE.format(repo=i["repo"], number=i["number"], title=i["title"]), None))
        return out
    return _change(take)
