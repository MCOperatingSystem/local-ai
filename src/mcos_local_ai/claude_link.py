# SPDX-License-Identifier: GPL-3.0-or-later
"""Hands a chat to Claude, and takes back what Claude made. For people with a Claude plan.

Anthropic doesn't let other apps use a Claude plan, or drive claude.ai with a program
(https://code.claude.com/docs/en/legal-and-compliance and the Consumer Terms). So MCOS AI never does:
the person hands something over with a click, Anthropic's own page or program opens with the message
filled in, and the person sends it there. Both kinds of link are made for this:
* https://claude.ai/code?prompt=…  (code.claude.com/docs/en/web-quickstart, "Pre-fill sessions")
* claude-cli://open?q=…            (code.claude.com/docs/en/deep-links)

The way back is the same: what Claude Code gives back (--mcp, below), or what the person picked on a page
with the browser extension (extension/), lands in MCOS AI's message box. The person sends it, or not.
No AI in MCOS AI can start any of this.

A private chat is never handed over. What an own AI found with its tools stays home, and passwords and
keys are taken out, like for every online AI (guard.py).

Claude Code sees only chats that were handed over: the copies in folder()."""

import copy
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.parse
import uuid

from . import chats, connections, export, guard, paths, projects

DOCS = "https://code.claude.com/docs/en/quickstart"
WEB = "https://claude.ai/code"
NAME = "mcos-ai"              # what Claude Code calls this connection
LINK = 7500                   # letters a web link may have; browsers and sites refuse very long ones
CLI = 5000                    # letters of a message Claude Code takes from a link
KEEP = 30 * 24 * 3600
MOST = 400_000                # letters that come back at once
BROWSER_HOST = "org.mcos.ai"  # what the extension calls this program
CUT = "(The beginning is left out here because it's too long.)\n\n"


class NotAllowed(Exception):
    pass


def folder():
    return os.path.join(paths.root(), "claude")


def _handed(cid):
    if not re.fullmatch(r"[0-9a-f]{32}", str(cid)):
        raise ValueError("there's no such chat")
    return os.path.join(folder(), "handed", f"{cid}.json")


def _back():
    return os.path.join(folder(), "back")


def tidy():
    """Copies and answers nobody needs any more."""
    for d in (os.path.join(folder(), "handed"), _back()):
        for n in os.listdir(d) if os.path.isdir(d) else ():
            p = os.path.join(d, n)
            try:
                if time.time() - os.path.getmtime(p) > KEEP:
                    os.remove(p)
            except OSError:
                pass


def forget(cid):
    try:
        os.remove(_handed(cid))
    except (OSError, ValueError):
        pass


# --- to Claude --------------------------------------------------------------------------------------

def hand_over(chat, extra="", status=lambda text: None):
    """Makes the copy that Claude may see: {id, title, text, last, repo, folder, checked}. extra: what
    the person typed but didn't send yet. checked: whether the small AI looked for passwords."""
    if chat.get("vault") or not chat.get("id"):
        raise NotAllowed("A private chat never goes to Claude or any other company.")
    guard.recall(chat)
    chat = copy.deepcopy(chat)
    if extra.strip():
        chat["messages"].append({"role": "user", "text": extra.strip()})
    checked = export.find_secrets(chat, status)
    chat["messages"] = guard.without_home(chat["messages"])
    parts, last = [], ""
    for m in chat["messages"]:
        text = (m.get("text") or "").strip()
        if m["role"] == "tool":
            continue
        files = "".join(f"Attached file {f['name']}:\n{export.block(f['data'])}\n\n" if f["kind"] == "text" else
                        f"(Attached picture {f['name']}: not in this copy)\n\n" for f in m.get("files") or [])
        if not (text or files):
            continue
        if m["role"] == "user":
            last = text or last
        parts.append(f"## {'The person' if m['role'] == 'user' else 'MCOS AI'}\n\n{files}{text}")
    p = projects.load(chat["project"]) if chat.get("project") else None
    where = os.path.realpath(os.path.expanduser(p["folder"])) if p and p.get("folder") else ""
    hide = lambda t: export.clean(chat, t)          # noqa: E731
    out = {"id": chat["id"], "title": hide(chat.get("title") or chats.title_from(last)), "text": hide("\n\n".join(parts)),
           "last": hide(last), "repo": repository(chat), "folder": where if os.path.isdir(where) else "",
           "checked": checked, "time": time.time()}
    connections.write_private(_handed(out["id"]), out)
    return out


def repository(chat):
    """The GitHub project the chat is about, as owner/name, or ""."""
    said = [m.get("text") or "" for m in chat["messages"] if m["role"] == "user"]
    refs = [r.split("#")[0] for r in chat.get("pulls") or [] if isinstance(r, str)]
    for t in reversed(said):
        if m := re.search(r"github\.com/([\w-]+/[\w.-]+)", t):
            return m[1].rstrip(".").removesuffix(".git")
    return refs[-1] if refs and re.fullmatch(r"[\w-]+/[\w.-]+", refs[-1]) else ""


def _end(text, fits):
    """As much of the end of text as fits."""
    if fits(text):
        return text
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        low, high = (mid, high) if fits(CUT + text[len(text) - mid:]) else (low, mid - 1)
    return CUT + text[len(text) - low:] if low else ""


def web_link(message, repo=""):
    """Claude Code on claude.ai with the message filled in."""
    q = {"prompt": message, **({"repositories": repo} if repo else {})}
    return f"{WEB}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}"


def for_web(h):
    """The link for a chat that was handed over. The end of the chat is in it, as far as it fits."""
    begin = f"Go on with this and do what I asked last. It's my chat with MCOS AI, \"{h['title']}\":\n\n"
    text = _end(h["text"], lambda t: len(web_link(begin + t, h["repo"])) <= LINK)
    return web_link(begin + text, h["repo"])


def for_program(h):
    """The link that opens Claude Code on this computer. It reads the chat itself (--mcp)."""
    ask = h["last"][:CLI - 1000]
    message = (f"{ask}\n\nThis comes from my chat \"{h['title'][:100]}\" in MCOS AI. Read it first with the {NAME} tool "
               f"read_chat, id {h['id']}. When you're done, give the result back with its tool give_back.")
    q = {"q": message, **({"cwd": h["folder"]} if h["folder"] else {})}
    return "claude-cli://open?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def program():
    """Claude Code on this computer, or None. As Anthropic published it: MCOS AI only opens it."""
    own = os.path.expanduser("~/.local/bin/claude")
    return shutil.which("claude") or (own if os.access(own, os.X_OK) else None)


def opens_links():
    """Claude Code opens links only after it was used once."""
    return os.path.exists(os.path.join(paths.data_home(), "applications", "claude-code-url-handler.desktop"))


def start_command():
    """A terminal with Claude Code, for signing in the first time."""
    for term, args in (("konsole", ["-e"]), ("gnome-terminal", ["--"]), ("kgx", ["--"]), ("xfce4-terminal", ["-x"]),
                       ("alacritty", ["-e"]), ("kitty", []), ("xterm", ["-e"])):
        if shutil.which(term):
            return [term, *args, program()]
    return None


def own_command():
    here = os.path.join(os.path.dirname(__file__), "..", "mcos-local-ai")
    return [shutil.which("mcos-local-ai")] if __file__.startswith("/usr/") and shutil.which("mcos-local-ai") else \
        [sys.executable, os.path.realpath(here)]


def connect_program():
    """Tells Claude Code about MCOS AI, with its own command. Nothing happens when it knows already."""
    r = subprocess.run([program(), "mcp", "add", "--transport", "stdio", "--scope", "user", NAME, "--", *own_command(), "--mcp"],
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if r.returncode and "already exists" not in r.stdout + r.stderr:
        raise OSError((r.stderr or r.stdout).strip()[-300:] or "Claude Code didn't answer")


def open_program(link):
    subprocess.Popen(["xdg-open", link], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


# --- back from Claude ----------------------------------------------------------------------------------

def give_back(text, chat="", source="Claude Code"):
    """Puts something in front of the person, in MCOS AI's message box."""
    text = str(text).strip()
    if not text:
        raise ValueError("there's no text in it")
    if len(text) > MOST:
        raise ValueError(f"it's too long: {MOST} letters is the most")
    tidy()
    connections.write_private(os.path.join(_back(), f"{time.time():017.6f}-{uuid.uuid4().hex[:8]}.json"),
                              {"text": text, "chat": chat, "source": source})


def waiting():
    """What came back and isn't in a chat yet, oldest first: [(file, {text, chat, source})]."""
    try:
        names = sorted(n for n in os.listdir(_back()) if n.endswith(".json"))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(_back(), n)
        try:
            with open(p) as f:
                d = json.load(f)
            out.append((p, {"text": str(d["text"]), "chat": str(d["chat"]), "source": str(d["source"])}))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _sign():
    return os.path.join(folder(), "window")


def window_is_open():
    """The window says every second that it's there."""
    os.makedirs(folder(), mode=0o700, exist_ok=True)
    with open(_sign(), "w"):
        pass


def open_window():
    """Opens MCOS AI if it isn't open."""
    try:
        if time.time() - os.path.getmtime(_sign()) < 10:
            return
    except OSError:
        pass
    subprocess.Popen(own_command(), start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


# --- Claude Code asks here (mcos-local-ai --mcp) -------------------------------------------------------------

TOOLS = [
    {"name": "read_chat", "description": "Read a chat that the person handed to you from MCOS AI, the assistant on their "
     "computer. The newest messages are at the end.", "annotations": {"readOnlyHint": True},
     "inputSchema": {"type": "object", "required": ["id"], "properties": {
         "id": {"type": "string", "description": "The chat's id, from the person's message"},
         "page": {"type": "integer", "description": "Part of a long chat, from 1. Leave it out for the last one"}}}},
    {"name": "give_back", "description": "Give your result to MCOS AI when the work on a chat is done: what you made or "
     "changed, in which folder or pull request, and what's left to do. The person sees it in MCOS AI's message box.",
     "inputSchema": {"type": "object", "required": ["id", "text"], "properties": {
         "id": {"type": "string", "description": "The chat's id"},
         "text": {"type": "string", "description": "The result, in Markdown"}}}}]
PAGE = 40_000


def _call(name, a):
    with open(_handed(a.get("id"))) as f:
        h = json.load(f)
    if name == "read_chat":
        n = max(1, -(-len(h["text"]) // PAGE))
        page = min(n, max(1, int(a.get("page") or n)))
        head = f"# {h['title']}\n" + (f"(part {page} of {n})\n" if n > 1 else "")
        return head + "\n" + h["text"][(page - 1) * PAGE:page * PAGE]
    if name == "give_back":
        give_back(a.get("text") or "", h["id"])
        return "It's in MCOS AI now."
    raise ValueError(f"there's no tool called {name}")


def answer(d):
    """One message of Claude Code (MCP over stdio). None when it doesn't want an answer."""
    if not isinstance(d, dict) or "id" not in d or "method" not in d:
        return None
    method, p = d["method"], d.get("params") or {}
    if method == "initialize":
        r = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
             "serverInfo": {"name": NAME, "title": "MCOS AI", "version": paths.version()}}
    elif method == "ping":
        r = {}
    elif method == "tools/list":
        r = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            r = {"content": [{"type": "text", "text": _call(p.get("name"), p.get("arguments") or {})}]}
        except FileNotFoundError:
            r = {"content": [{"type": "text", "text": "This chat wasn't handed over, or it was deleted."}], "isError": True}
        except (OSError, ValueError, TypeError, AttributeError) as e:
            r = {"content": [{"type": "text", "text": f"That didn't work: {e}"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": d["id"], "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": d["id"], "result": r}


def serve():
    for line in sys.stdin:
        try:
            out = answer(json.loads(line))
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if out:
            print(json.dumps(out), flush=True)
    return 0


# --- the browser extension asks here (mcos-ai-browser-link) ------------------------------------------------------
# The browser starts this program for the extension only (allowed_extensions in data/org.mcos.ai.json), so
# websites can't reach it. It answers one request and ends.

def from_browser(d):
    do = d.get("do")
    if do == "chats":
        return {"chats": [{"id": c["id"], "title": c["title"]} for c in chats.rows()[:15]], "program": bool(program())}
    if do == "back":
        source = re.sub(r"\s+", " ", str(d.get("source") or "a website"))[:100]
        give_back(str(d.get("text") or ""), "", source)
        open_window()
        return {}
    if do == "hand":
        task, repo = str(d.get("task") or "").strip(), str(d.get("repo") or "")
        repo = repo if re.fullmatch(r"[\w-]+/[\w.-]+", repo) else ""
        checked = True
        if d.get("chat"):
            h = hand_over(chats.load(_known(d["chat"])), task)
            h["repo"], checked = repo or h["repo"], h["checked"]
        elif not task:
            raise ValueError("write what Claude should do first")
        if d.get("where") != "program":
            return {"link": for_web(h) if d.get("chat") else web_link(task, repo), "checked": checked}
        ready()
        q = {"q": task[:CLI], **({"repo": repo} if repo else {})}
        return {"link": for_program(h) if d.get("chat") else "claude-cli://open?" + urllib.parse.urlencode(
            q, quote_via=urllib.parse.quote), "checked": checked}
    if do == "open":              # after the person saw that nobody checked for passwords, or right away
        link = str(d.get("link") or "")
        if not link.startswith("claude-cli://open?"):
            raise ValueError("that isn't a link to Claude Code")
        open_program(link)
        return {}
    raise ValueError("this version of MCOS AI doesn't know that. Update it")


def _known(cid):
    if not re.fullmatch(r"[0-9a-f]{32}", str(cid)):
        raise ValueError("there's no such chat")
    return cid


def ready():
    """Claude Code on this computer can open the link and read the chat, or ValueError with what to do."""
    if not program():
        raise ValueError(f"Claude Code isn't on this computer yet. Get it from {DOCS}, or use Claude in the browser")
    if not opens_links():
        raise ValueError("Claude Code has to be used once first: open it in a terminal, sign in and say hello")
    connect_program()


def browser_host(read=None, write=None):
    read, write = read or sys.stdin.buffer, write or sys.stdout.buffer
    head = read.read(4)
    if len(head) < 4:
        return 1
    try:
        d = json.loads(read.read(struct.unpack("=I", head)[0]))
        out = {"ok": True, **from_browser(d)}
    except NotAllowed as e:
        out = {"ok": False, "why": str(e)}
    except FileNotFoundError:
        out = {"ok": False, "why": "This chat isn't there any more."}
    except (OSError, ValueError, KeyError, AttributeError, subprocess.SubprocessError) as e:
        out = {"ok": False, "why": f"That didn't work: {e}."}
    data = json.dumps(out).encode()
    write.write(struct.pack("=I", len(data)) + data)
    write.flush()
    return 0
