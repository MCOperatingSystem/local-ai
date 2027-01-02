# SPDX-License-Identifier: GPL-3.0-or-later
"""A chat with everything the AI did in it, as one Markdown file the person can send to someone when
something goes wrong: each step with its result, the text of every page it read, which AI answered,
and the problems.

The file leaves this computer, so:
* a private chat is only exported when the person asks for it in that chat. The file isn't encrypted;
* passwords and keys are taken out: the ones guard.py knows from this chat, the usual forms, and what
  the small AI on this computer finds in the person's messages. Like there, it can miss some;
* pictures the person attached are in it as they are: nobody looks for passwords in them;
* what came out of files that hold passwords or keys isn't in it.

Everything else the AI saw is, also files it read and pages the person is signed in to."""

import copy
import datetime
import json
import re
import time

from . import chats, guard, paths, providers, web

FAILED = " (didn't work)"
PATIENCE = 180                # seconds the small AI may look for passwords
# where a page was opened. HIDDEN: in chats from before the AI had a window for that, and without a screen
HIDDEN = "in the background, not in the visible browser"
HOW = {"open_page": "in the AI's browser window, in a tab without sign-ins",
       "research": "for research, in the AI's browser window, in a tab without sign-ins",
       **{n: "in the visible browser" for n in
          ("browser_open", "browser_read", "browser_click", "browser_type")}}
# sign-ins and one-time codes in addresses
IN_URL = re.compile(r"((?:[?&#]|&amp;)(?:[\w.-]*(?:token|secret|password|passwd|signature|session|session_?id|api_?key)|"
                    r"key|sig|sid|auth|code|state)=)[^&#\s)\"'<>\]]+", re.I)
LOGIN = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")


def log(chat, at, **row):
    """Something that isn't in the chat's messages, but matters when something goes wrong.
    at: how many messages were there then."""
    chat.setdefault("log", []).append({"at": at, "time": time.time(), **row, **({"window": True} if web.through else {})})


def forget_after(chat, at):
    """The messages from there on are gone, so what belongs to them goes too."""
    if chat.get("log"):
        chat["log"] = [r for r in chat["log"] if r["at"] <= at]


def make(chat, status=lambda text: None):
    """(name for the file, its text, whether the small AI looked for passwords)"""
    guard.recall(chat)
    chat = {k: v for k, v in chat.items() if k != "vault"}      # (its key has no part in this)
    chat = copy.deepcopy(chat)               # (what's found here isn't for the chat itself)
    checked = find_secrets(chat, status)
    hide = lambda t: clean(chat, t)          # noqa: E731
    title = hide(chat.get("title") or "Chat")
    pictures = chats.Pictures()
    return title, hide(write(chat, title, pictures)) + pictures.rest(), checked


def clean(chat, text):
    text = LOGIN.sub(r"\1(hidden)@", IN_URL.sub(r"\1(hidden)", text))
    return guard.shown(chat, guard.mask(chat, text, False))


def find_secrets(chat, status):
    """Puts the chat's passwords and keys in its list. False when there may be some and the small
    AI couldn't look."""
    unchecked = []
    for m in chat["messages"]:
        if m["role"] == "user":
            text = providers.user_text(m)
            m["text"] = guard.mask(chat, m.get("text") or "")      # also ones only known by their hash
            found = guard.by_rules(text)
            if not m.get("checked"):
                unchecked.append(text)
        else:
            found = guard.by_rules(_all(m), written=False)
        for v, kind in found:
            guard.add(chat, v, kind)
    for v, kind in guard.by_rules(_all(chat.get("log") or []), written=False):
        guard.add(chat, v, kind)
    text, end = "\n\n".join(unchecked), time.monotonic() + PATIENCE
    if not text.strip():
        return True
    status("Looking for passwords to take out…")
    try:
        for i in range(0, len(text), 30000):
            if time.monotonic() > end:
                raise guard.NotReady()
            for v, kind in guard.by_ai(text[i:i + 30000]):
                guard.add(chat, v, kind)
    except guard.NotReady:
        return not guard.ABOUT.search(text)
    return True


def _all(x):
    """Every text in it, one per line."""
    if isinstance(x, dict):
        return "\n".join(_all(v) for k, v in x.items() if k != "raw")
    return "\n".join(map(_all, x)) if isinstance(x, list) else x if isinstance(x, str) else ""


# --- writing it ---------------------------------------------------------------------------------------------

def write(chat, title, pictures=None):
    pictures = pictures or chats.Pictures()
    pages, body = [], []
    rows = list(chat.get("log") or [])

    def extras(before):
        while rows and rows[0]["at"] <= before:
            body.append(_row(rows.pop(0), pages))
    for i, m in enumerate(chat["messages"]):
        extras(i)
        if m["role"] == "user":
            files = "".join(pictures.add(f) + "\n\n" if f["kind"] == "image" else f"*Attached: {f['name']}*\n\n" + (block(f["data"]) + "\n\n" if f["kind"] == "text" else "")
                            for f in m.get("files") or [])
            body.append(f"## You\n\n{files}{m['text']}")
        elif m["role"] == "assistant":
            if (m.get("text") or "").strip():
                body.append(f"## MCOS AI\n\n{m['text'].strip()}")
            results = _results(chat["messages"], i)
            for c in m.get("calls") or []:
                body.append(_step(c["name"], c["args"], results.get(c["id"]), pages))
    extras(float("inf"))
    seen = "\n".join(f"{n}. {url} ({how})" for n, (url, how) in enumerate(pages, 1)) or "None."
    return "\n\n".join([
        f"# {title}",
        f"Exported from MCOS AI {paths.version() or '(not installed)'} on {datetime.datetime.now():%Y-%m-%d %H:%M}, with "
        "everything the AI did. Passwords and keys that were found are taken out.",
        f"## Pages it opened\n\n{seen}", *body]) + "\n"


def _results(messages, i):
    """What came out of the tools message i used. Only what's right after it: in older
    chats, calls further on can have the same id."""
    out = {}
    for m in messages[i + 1:]:
        if m["role"] != "tool":
            break
        out.setdefault(m["id"], m)
    return out


def _step(name, args, result, pages, who=""):
    from .assistant import SECRET
    text, bad = (result["text"], result.get("error")) if result else ("(It was still working on this.)", False)
    given = "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in args.items())
    how = HIDDEN if name == "open_page" and result and not result.get("window") else HOW.get(name, "")
    if how and not bad:
        url = re.search(r"^https?://\S+$", text[:3000], re.M)
        pages.append((url.group() if url else str(args.get("url") or "?"), how))
    elif how and args.get("url"):
        pages.append((str(args["url"]), how + ", didn't work"))
    if name == "web_search" and result:       # it reads the first results right away
        where = HOW["open_page"] if result.get("window") else HIDDEN
        pages += [(u, where) for u in re.findall(r"^From (https?://\S+):$", text, re.M)]
    if SECRET.search(given.replace("\"", "/").replace("'", "/").replace(" ", "/").replace("\n", "/")):
        text = "(left out: this is about files that can hold passwords or keys)"
    return (f"### {who}{name}{FAILED if bad else ''}\n\n" + (f"*{how}*\n\n" if how else "")
            + (block(given) + "\n\n" if given else "") + "Result:\n\n" + block(text))


def _row(r, pages):
    when, what = f"{datetime.datetime.fromtimestamp(r['time']):%H:%M:%S}", r["what"]
    if what == "step":
        return _step(r["name"], r["args"], r, pages, f"{r['who']}: ")
    if what == "page":
        how = HOW["research"] if r.get("window") else "for research, " + HIDDEN
        pages.append((r["url"], how + ("" if r["text"] else ", couldn't be read")))
        return (f"### Research page: {r['title']}\n\n{r['url']}\n\n*{how}, looking for: {r['words']}*\n\n"
                + (block(r["text"]) if r["text"] else "It couldn't be read."))
    return f"*{when} {r['text']}*" + ("\n\n" + block(r["detail"]) if r.get("detail") else "")


def block(text):
    """As it is, also when there's Markdown in it."""
    fence = "`" * max(3, *(len(t) + 1 for t in re.findall(r"`+", text)), 3)
    return f"{fence}\n{text}\n{fence}"


def file_name(title):
    return "MCOS AI - " + (re.sub(r"[/\\:*?\"<>|\s]+", " ", title).strip(" .")[:80] or "Chat") + ".md"
