# SPDX-License-Identifier: GPL-3.0-or-later
"""Talks to every AI the assistant can use, with one shape for all of them.

A conversation is a list of
    {"role": "user", "text": str, "files": [{"name", "kind": "text"|"image", "data", "mime"}]}
    {"role": "assistant", "text": str, "calls": [{"id", "name", "args"}], "raw": …}
    {"role": "tool", "id": call id, "name": str, "text": str, "error": bool,
     "image": a PNG picture of a screen (base64), sometimes}
"raw" keeps a company's own version of its answer (hidden reasoning, signatures). It's sent
back only to the same connection and model; every other model gets the plain version.

Plain HTTP from Python's standard library, because the app ships as a .deb, .rpm and Arch
package and the companies' SDKs aren't packaged for all three."""

import contextvars
import http.client
import json
import re
import threading
import urllib.error
import urllib.request
import uuid

from . import chatgpt, config, connections, ollama, ratings

ANTHROPIC_VERSION = "2026-10-21"
MAX_TOKENS = 64000
# models from before adaptive thinking
OLD_CLAUDE = re.compile(r"claude-(3|haiku-4|sonnet-4-5|sonnet-4-0|sonnet-4-2|opus-4-[0125]($|-)"
                        r"|opus-4-2)")
# these can decline a harmless request by mistake; Anthropic then lets another Claude answer
FALLBACK = re.compile(r"claude-(fable-5-[12]|opus-5(-[56])?|sonnet-5-[56])$")
BAD_JSON = "__bad_json__"


class ProviderError(Exception):
    """Shown to the person. link: a page that helps, with its button text. away: the company
    can't answer now, but another AI could."""

    def __init__(self, text, link=None, link_text="", settings=False, detail="", away=False):
        super().__init__(text)
        self.away = away
        self.link, self.link_text, self.settings = link, link_text, settings
        self.detail = detail
        self.asked_wrong = False


class Cancelled(Exception):
    pass


LONGEST = 8192                # tokens an own AI writes at once, about ten minutes on a slow computer
# In a team everybody waits for the one that's writing, so there it also counts for AIs that think first:
# on a home PC some of them think for hours when nothing stops them. A dict: "lost" once one never got to an
# answer, from then on it doesn't think any more.
hurried = contextvars.ContextVar("hurried", default=None)
# An own AI answers on the processor, beside another one that's at work on the graphics card. Ollama would have to
# throw that one out of the card's memory first, and only when it's done with its answer.
beside = contextvars.ContextVar("beside", default=False)


# --- how long an AI thinks before it answers ------------------------------------------------------

LEVELS = ("quick", "normal", "thorough")
_level = threading.local()


def level():
    now = getattr(_level, "now", None) or config.load().get("thinking")
    return now if now in LEVELS else "normal"


class thinking:  # noqa: N801
    """with thinking("quick"): for everything asked in this thread meanwhile."""

    def __init__(self, how):
        self.how = how

    def __enter__(self):
        self.old = getattr(_level, "now", None)
        _level.now = self.how

    def __exit__(self, *a):
        _level.now = self.old
        return False


# --- HTTP ------------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None               # a key must only ever go to the address it was given for


CONNECT_TIMEOUT = 15


class _Connection(http.client.HTTPSConnection):
    """Gives up soon when there's no way to the company, but lets a slow answer take its time."""

    def connect(self):
        wait, self.timeout = self.timeout, CONNECT_TIMEOUT
        try:
            super().connect()
        finally:
            self.timeout = wait
        self.sock.settimeout(wait)


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Connection, req, context=self._context)


_opener = urllib.request.build_opener(_NoRedirect, _Https)


def _open(url, headers, body=None, timeout=600):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "mcos-local-ai", **headers})
    return _opener.open(req, timeout=timeout)


def _sse(resp, cancelled):
    """The JSON events of a server-sent-events answer."""
    data = []
    for raw in resp:
        if cancelled():
            raise Cancelled()
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            text, data = "\n".join(data), []
            if text == "[DONE]":
                return
            yield json.loads(text)
    if data and data != ["[DONE]"]:
        yield json.loads("\n".join(data))


def _headers(conn):
    if conn["kind"] == "chatgpt":
        return {"Authorization": "Bearer " + chatgpt.access_token(conn["id"])}
    if conn["kind"] == "anthropic":
        return {"x-api-key": conn["key"], "anthropic-version": ANTHROPIC_VERSION}
    return {"Authorization": "Bearer " + conn["key"]} if conn.get("key") else {}


def _details(body):
    """(code, message, param) from any company's error body."""
    try:
        d = json.loads(body)
    except ValueError:
        return "", body[:300], ""
    if isinstance(d, list) and d:
        d = d[0]
    if not isinstance(d, dict):
        return "", str(d)[:300], ""
    e = d.get("error", d)
    if isinstance(e, str):
        return "", e, ""
    if not isinstance(e, dict):
        e = d
    return (str(e.get("code") or e.get("type") or ""),
            str(e.get("message") or e.get("detail") or "")[:600], str(e.get("param") or ""))


def explain(conn, status, code, message):
    """A company's error in one plain sentence with what to do."""
    e = _explain(conn, status, code, message)
    e.away = conn["kind"] != "local" and not e.asked_wrong
    return e


def _explain(conn, status, code, message):
    who = connections.company(conn) or "The AI"
    low = f"{code} {message}".lower()
    key_page = connections.KINDS[conn["kind"]][3]
    if code == "subscription_sharing_usage_limit_exceeded":
        return ProviderError("You've used up what your ChatGPT plan gives MCOS AI for now.",
                             chatgpt.USAGE_PAGE, "Manage usage", detail=message)
    if code == "subscription_sharing_user_not_eligible":
        return ProviderError("Your ChatGPT account or workspace can't be used in other apps. "
                             "Use an API key instead.", settings=True, detail=message)
    if code.startswith("subscription_sharing_") and status in (429, 500, 503):
        return ProviderError("ChatGPT can't check your plan right now. Try again in a few "
                             "minutes.", detail=message)
    if re.search(r"credit balance|insufficient_quota|insufficient balance|billing|payment|"
                 r"exceeded your current quota", low) or status == 402:
        return ProviderError(f"Your {who} account has no credit left. API keys are paid for "
                             "separately from a monthly plan.", key_page or None,
                             f"Open {who}", detail=message)
    if status == 401 or "invalid api key" in low or "api key not valid" in low:
        if conn["kind"] == "chatgpt":
            return ProviderError("ChatGPT didn't accept your sign-in. Sign in again in "
                                 "Settings.", settings=True, detail=message)
        return ProviderError(f"{who} didn't accept the API key. Check it in Settings.",
                             settings=True, detail=message)
    if re.search(r"context.{0,20}(length|window)|too long|too many tokens|maximum context", low) \
            or status == 413:
        return _asked_wrong("This chat got too long for this AI. Start a new chat, or pick "
                            "another AI below.", message)
    if status == 404:
        return ProviderError(f"{who} doesn't offer this model to you. Pick another one below.",
                             detail=message)
    if status == 403:
        return ProviderError(f"{who} doesn't allow this for your account.", detail=message)
    if status == 429:
        return ProviderError(f"{who} says that was too much in a short time. Wait a minute and "
                             "try again.", detail=message)
    if status >= 500:
        return ProviderError(f"{who} has a problem right now. Try again in a few minutes.",
                             detail=message)
    return _asked_wrong(f"{who} couldn't answer that: {message or status}", message)


def _asked_wrong(text, detail):
    """The company is fine: it's this question it can't take."""
    e = ProviderError(text, detail=detail)
    e.asked_wrong = True
    return e


def _wrap(conn, fn):
    """Runs fn() and turns every kind of failure into a ProviderError."""
    try:
        return fn()
    except urllib.error.HTTPError as e:
        code, message, _ = _details(e.read().decode("utf-8", "replace"))
        raise explain(conn, e.code, code, message) from e
    except chatgpt.SignInError as e:
        raise ProviderError(str(e), settings=True, away=True) from e
    except ollama.OllamaError as e:
        raise ProviderError(str(e)) from e
    except (OSError, ValueError, KeyError) as e:
        who = connections.company(conn)
        raise ProviderError(f"Lost the connection to {who}. Check the internet and try again."
                            if who else "The AI on this computer stopped answering. Try again.",
                            detail=str(e), away=conn["kind"] != "local") from e


# --- the models a connection offers -------------------------------------------------------------

def list_models(conn):
    """[{"id", "name"}] this connection can chat with (also checks that the key works)."""
    base = connections.base(conn)

    def get():
        if conn["kind"] == "anthropic":
            rows, after = [], ""
            while True:
                with _open(f"{base}/v1/models?limit=100{after}", _headers(conn), timeout=30) as r:
                    d = json.load(r)
                rows += d.get("data") or []
                if not d.get("has_more") or not d.get("last_id"):
                    break
                after = "&after_id=" + d["last_id"]
            return [{"id": m["id"], "name": m.get("display_name") or m["id"],
                     "max": m.get("max_tokens")} for m in rows]
        with _open(base + "/models", _headers(conn), timeout=30) as r:
            d = json.load(r)
        if conn["kind"] == "chatgpt" and isinstance(d.get("models"), list):
            return [{"id": m["slug"], "name": m.get("display_name") or m["slug"]}
                    for m in d["models"] if m.get("visibility") == "list"]
        rows = d.get("data") if isinstance(d, dict) else d
        if conn["kind"] == "openai":
            # a plain list with everything OpenAI ever made: newest chat models first
            rows = sorted((m for m in rows if re.match(r"gpt-|o\d|chatgpt", m["id"])
                           and not re.search(r"\d{4}-\d{2}-\d{2}|-\d{4}$|search|codex-mini|"
                                             r"gpt-3|-latest$", m["id"])),
                          key=lambda m: -(m.get("created") or 0))
        return [{"id": m["id"].removeprefix("models/"),
                 "name": m.get("name") if conn["kind"] == "openrouter" and m.get("name")
                 else m["id"].removeprefix("models/")} for m in rows or []]

    out = [m for m in _wrap(conn, get) if connections.is_chat_model(m["id"])]
    if not out:
        raise ProviderError(f"{connections.company(conn)} didn't list any chat models for you.")
    return out


# --- one answer ----------------------------------------------------------------------------------

def stream(conn, model, system, messages, tools, event=lambda kind, piece: None,
           cancelled=lambda: False, ctx=None):
    """One answer. event("text"|"thinking", piece) while it's written. Returns the assistant
    message (with "calls" when the AI wants to use tools)."""
    fn = {"anthropic": _anthropic, "responses": _responses, "chat": _chat,
          "ollama": _ollama}[connections.style(conn)]
    key = f"{conn['id']}/{model}"
    msg = _wrap(conn, lambda: fn(conn, model, system, repair(messages), tools, event,
                                 cancelled, key, ctx))
    msg["role"] = "assistant"
    return msg


def repair(messages):
    """Every tool call needs its result right after it (a stopped answer may lack some)."""
    out, open_ = [], {}

    def close():
        for cid, name in open_.items():
            out.append({"role": "tool", "id": cid, "name": name, "error": True,
                        "text": "Stopped by the person before it finished."})
        open_.clear()

    for m in messages:
        if m["role"] == "tool":
            if m["id"] in open_:
                del open_[m["id"]]
                out.append(m)
            continue
        close()
        if m["role"] == "assistant":
            if not m.get("text") and not m.get("calls"):
                continue
            open_.update({c["id"]: c["name"] for c in m.get("calls") or []})
        out.append(m)
    close()
    return out


def args_of(text):
    """A tool call's arguments; broken JSON is marked, so the tool isn't run with half of it."""
    try:
        args = json.loads(text) if text and text.strip() else {}
        if isinstance(args, dict):
            return args
    except ValueError:
        pass
    return {BAD_JSON: text}


def user_text(m):
    parts = [f'<file name="{f["name"]}">\n{f["data"]}\n</file>'
             for f in m.get("files") or [] if f["kind"] == "text"]
    # note: what MCOS AI adds for the AI (assistant.remind); the chat doesn't show it
    return "\n\n".join(parts + [t for t in (m["text"], m.get("note")) if t])


def _images(m):
    return [f for f in m.get("files") or [] if f["kind"] == "image"]


def _raw(m, key):
    r = m.get("raw") or {}
    return r.get("data") if r.get("key") == key else None


def _anthropic(conn, model, system, messages, tools, event, cancelled, key, ctx):
    msgs = []

    def add(role, blocks):
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += blocks
        else:
            msgs.append({"role": role, "content": list(blocks)})

    for m in messages:
        if m["role"] == "user":
            add("user", [{"type": "image", "source": {"type": "base64", "media_type": f["mime"],
                                                      "data": f["data"]}} for f in _images(m)]
                + [{"type": "text", "text": user_text(m) or "(see the picture)"}])
        elif m["role"] == "tool":
            add("user", [{"type": "tool_result", "tool_use_id": m["id"],
                          "content": m["text"] or "(nothing)" if not m.get("image") else [
                              {"type": "text", "text": m["text"] or "(the screen)"},
                              {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                           "data": m["image"]}}],
                          "is_error": bool(m.get("error"))}])
        else:
            add("assistant", _raw(m, key) or
                ([{"type": "text", "text": m["text"]}] if m["text"].strip() else []) +
                [{"type": "tool_use", "id": _safe_id(c["id"]), "name": c["name"],
                  "input": c["args"]} for c in m.get("calls") or []])
    for m in msgs:
        for b in m["content"]:
            if b.get("type") == "tool_result":
                b["tool_use_id"] = _safe_id(b["tool_use_id"])
    limit = next((x.get("max") for x in conn.get("models") or [] if x["id"] == model), None)
    body = {"model": model, "max_tokens": min(MAX_TOKENS, limit or MAX_TOKENS), "stream": True,
            "system": system, "messages": msgs, "cache_control": {"type": "ephemeral"}}
    if tools:
        body["tools"] = [{"name": t["name"], "description": t["description"],
                          "input_schema": t["parameters"], "eager_input_streaming": True}
                         for t in tools]
    betas = []
    if not OLD_CLAUDE.match(model):
        betas.append("thinking-binding-controls-2026-08-01")
        body["thinking"] = {"type": "adaptive", "display": "summarized",
                            "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
        body["output_config"] = {"effort": {"quick": "low", "thorough": "high"}.get(level(), "medium")}
    if FALLBACK.match(model):
        betas.append("server-side-fallback-2026-07-01")
        body["fallbacks"] = "default"
    headers = _headers(conn)
    if betas:
        headers["anthropic-beta"] = ",".join(betas)
    blocks, partial, stop, done = {}, {}, None, False
    with _open(connections.base(conn) + "/v1/messages", headers, body) as r:
        for ev in _sse(r, cancelled):
            t = ev.get("type")
            if t == "content_block_start":
                blocks[ev["index"]] = dict(ev["content_block"])
                if ev["content_block"].get("type") == "text" and ev["content_block"].get("text"):
                    event("text", ev["content_block"]["text"])
            elif t == "content_block_delta":
                b, d = blocks[ev["index"]], ev["delta"]
                if d["type"] == "text_delta":
                    b["text"] = b.get("text", "") + d["text"]
                    event("text", d["text"])
                elif d["type"] == "thinking_delta":
                    b["thinking"] = b.get("thinking", "") + d["thinking"]
                    event("thinking", d["thinking"])
                elif d["type"] == "signature_delta":
                    b["signature"] = b.get("signature", "") + d["signature"]
                elif d["type"] == "input_json_delta":
                    partial[ev["index"]] = partial.get(ev["index"], "") + d["partial_json"]
            elif t == "message_delta":
                stop = (ev.get("delta") or {}).get("stop_reason") or stop
            elif t == "message_stop":
                done = True
            elif t == "error":
                e = ev.get("error") or {}
                raise explain(conn, 529 if e.get("type") == "overloaded_error" else 500,
                              str(e.get("type")), str(e.get("message")))
    if not done:
        raise OSError("the answer was cut off")
    content = [blocks[i] for i in sorted(blocks)]
    text = "".join(b.get("text", "") for b in content if b["type"] == "text")
    if stop == "refusal":
        raise ProviderError("Claude declined to answer that.")
    calls = []
    for i in sorted(blocks):
        if blocks[i]["type"] == "tool_use":
            args = args_of(partial.get(i, ""))
            blocks[i]["input"] = {"invalid_json": args[BAD_JSON]} if BAD_JSON in args else args
            calls.append({"id": blocks[i]["id"], "name": blocks[i]["name"], "args": args})
    if stop != "tool_use":          # cut off: never run a half-written tool call
        return {"text": text + _cut(stop in ("max_tokens", "model_context_window_exceeded")),
                "calls": [], **({} if calls else {"raw": {"key": key, "data": content}})}
    return {"text": text, "calls": calls, "raw": {"key": key, "data": content}}


def _cut(yes):
    return "\n\n*(The answer reached its maximum length. Say \"go on\" for the rest.)*" \
        if yes else ""


def _safe_id(cid):
    return re.sub(r"[^a-zA-Z0-9_-]", "_", cid)


def _responses(conn, model, system, messages, tools, event, cancelled, key, ctx):
    items = []
    for m in messages:
        if m["role"] == "user":
            items.append({"role": "user", "content": [
                {"type": "input_image", "image_url": f"data:{f['mime']};base64,{f['data']}"}
                for f in _images(m)] + [{"type": "input_text", "text": user_text(m)}]})
        elif m["role"] == "tool":
            items.append({"type": "function_call_output", "call_id": m["id"],
                          "output": m["text"] or "(nothing)" if not m.get("image") else [
                              {"type": "input_text", "text": m["text"] or "(the screen)"},
                              {"type": "input_image", "image_url": "data:image/png;base64," + m["image"]}]})
        elif (raw := _raw(m, key)) is not None:
            items += raw
        else:
            if m["text"].strip():
                items.append({"role": "assistant", "content": m["text"]})
            items += [{"type": "function_call", "call_id": c["id"], "name": c["name"],
                       "arguments": json.dumps(c["args"])} for c in m.get("calls") or []]
    body = {"model": model, "instructions": system, "input": items, "store": False,
            "stream": True, "include": ["reasoning.encrypted_content"]}
    if level() != "normal" and re.match(r"gpt-[5-9]|o\d", model):
        body["reasoning"] = {"effort": "low" if level() == "quick" else "high"}
    if tools:
        body["tools"] = [{"type": "function", "strict": False, **t} for t in tools]
    url = connections.base(conn) + "/responses"
    try:
        resp = _open(url, _headers(conn), body)
    except urllib.error.HTTPError as e:
        code, message, param = _details(e.read().decode("utf-8", "replace"))
        if e.code != 400 or "include" not in f"{param} {message}":
            raise explain(conn, e.code, code, message) from e
        # this model or plan has no hidden reasoning to hand back: carry on without it
        del body["include"]
        body["input"] = [i for i in items if i.get("type") != "reasoning"]
        resp = _open(url, _headers(conn), body)
    out, texts, calls, cut = [], [], [], False
    with resp as r:
        for ev in _sse(r, cancelled):
            t = ev.get("type")
            if t in ("response.output_text.delta", "response.refusal.delta"):
                texts.append(ev["delta"])
                event("text", ev["delta"])
            elif t == "response.reasoning_summary_text.delta":
                event("thinking", ev["delta"])
            elif t == "response.output_item.added" and ev["item"].get("type") == "reasoning":
                event("thinking", "")
            elif t == "response.output_item.done":
                item = {k: v for k, v in ev["item"].items() if k not in ("id", "status")}
                if item.get("type") == "function_call":
                    calls.append({"id": item["call_id"], "name": item["name"],
                                  "args": args_of(item.get("arguments"))})
                if item.get("type") != "reasoning" or item.get("encrypted_content"):
                    out.append(item)
            elif t == "response.completed":
                break
            elif t == "response.incomplete":
                cut = True
                break
            elif t in ("response.failed", "error"):
                e = (ev.get("response") or {}).get("error") or ev.get("error") or ev
                code = str(e.get("code") or "")
                raise explain(conn, 429 if "limit" in code else 500, code,
                              str(e.get("message") or ""))
        else:
            raise OSError("the answer was cut off")
    if cut:
        return {"text": "".join(texts) + _cut(True), "calls": []}
    return {"text": "".join(texts), "calls": calls, "raw": {"key": key, "data": out}}


def _chat(conn, model, system, messages, tools, event, cancelled, key, ctx):
    """The "OpenAI-compatible" API most other companies offer."""
    msgs = [{"role": "system", "content": system}]
    for m in pictures_after(messages):
        if m["role"] == "user":
            pics = _images(m)
            text = user_text(m)
            msgs.append({"role": "user", "content": text if not pics else [
                {"type": "image_url", "image_url": {
                    "url": f"data:{f['mime']};base64,{f['data']}"}} for f in pics]
                + ([{"type": "text", "text": text}] if text else [])})
        elif m["role"] == "tool":
            msgs.append({"role": "tool", "tool_call_id": m["id"],
                         "content": m["text"] or "(nothing)"})
        else:
            a = {"role": "assistant", "content": m["text"]}
            if m.get("calls"):
                a["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                    "name": c["name"], "arguments": json.dumps(c["args"])}} for c in m["calls"]]
            a.update(_raw(m, key) or {})
            msgs.append(a)
    body = {"model": model, "messages": msgs, "stream": True}
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    text, calls, index, extra, finish, any_ = "", [], {}, {}, None, False
    with _open(connections.base(conn) + "/chat/completions", _headers(conn), body) as r:
        for ev in _sse(r, cancelled):
            if ev.get("error"):
                code, message, _ = _details(json.dumps(ev))
                raise explain(conn, 500, code, message)
            for ch in ev.get("choices") or []:
                any_ = True
                d = ch.get("delta") or {}
                finish = ch.get("finish_reason") or finish
                think = d.get("reasoning_content") or d.get("reasoning")
                if isinstance(think, str) and think:
                    event("thinking", think)
                    if conn["kind"] == "deepseek":
                        extra["reasoning_content"] = extra.get("reasoning_content", "") + think
                if conn["kind"] == "openrouter" and d.get("reasoning_details"):
                    extra.setdefault("reasoning_details", []).extend(d["reasoning_details"])
                c = d.get("content")
                if isinstance(c, list):       # Mistral's thinking models send parts
                    c = "".join(p.get("text", "") for p in c if p.get("type") == "text")
                if c:
                    text += c
                    event("text", c)
                for tc in d.get("tool_calls") or []:
                    _merge_call(calls, index, tc)
    if not any_ or finish is None:
        raise OSError("the answer was cut off")
    if finish == "length":
        return {"text": text + _cut(True), "calls": []}
    for i, tc in enumerate(calls):
        tc["id"] = tc.get("id") or "call_" + uuid.uuid4().hex[:12]
        tc.setdefault("type", "function")
    out = [{"id": tc["id"], "name": tc["function"]["name"],
            "args": args_of(tc["function"]["arguments"])} for tc in calls]
    if calls and not any(BAD_JSON in c["args"] for c in out):
        extra["tool_calls"] = calls            # with Gemini's thought signatures
    return {"text": text, "calls": out, **({"raw": {"key": key, "data": extra}} if extra else {})}


def _merge_call(calls, index, tc):
    """Adds a piece of a tool call to the calls so far (index: number in the stream -> call)."""
    i = tc.get("index")
    cur = index.get(i) if i is not None else None
    if cur is None or (tc.get("id") and cur.get("id") and tc["id"] != cur["id"]):
        cur = {"function": {"name": "", "arguments": ""}}
        calls.append(cur)
        index[i] = cur
    fn = tc.get("function") or {}
    cur["function"]["name"] += fn.get("name") or ""
    a = fn.get("arguments")
    cur["function"]["arguments"] += a if isinstance(a, str) else json.dumps(a) if a else ""
    for k, v in tc.items():
        if k not in ("index", "function") and v:
            cur[k] = v


def letters(m):
    """About how much room a message takes."""
    return len(user_text(m) if m["role"] == "user" else m.get("text") or "") + \
        len(json.dumps(m.get("calls") or "")) + 3000 * (len(_images(m)) + bool(m.get("image")))


def room(system, tools, ctx):
    """How many letters of a chat fit into an own AI's memory. About 3 letters are one token; a third
    stays free for thinking and the answer. The rules and the tools are plain English, with about 4
    letters in a token."""
    return max(3000, (ctx or 8192) * 2 - (len(system) + len(json.dumps(tools or []))) * 3 // 4)


LONG = 500                        # a tool's result with more letters than this can be shortened


def shorter(text):
    return text[:200] + "\n…(older result, shortened)…\n" + text[-200:] if len(text) > LONG else text


def fitted(messages, room):
    """The chat with older tool results shortened, so that it fits into room letters. Otherwise the
    runner drops the oldest messages, and with them what the person asked for. Several are
    shortened at once: what the runner has read already then stays the same for a while."""
    out, total = [], 0
    for m in messages:
        out.append(m)
        total += letters(m)
        if total <= room:
            continue
        for i, old in enumerate(out[:-1]):
            if total <= room * 0.6:
                break
            text = old.get("text") or ""
            if old["role"] == "tool" and len(text) > LONG:
                out[i] = {**old, "text": shorter(text)}
                total -= len(text) - len(out[i]["text"])
    return out


SCREEN = "(The picture from the tool.)"


def pictures_after(messages):
    """For APIs whose tool results are only text: a tool's picture comes in a message of its own,
    after all results of that step."""
    out, pics = [], []
    for m in [*messages, None]:
        if pics and (m is None or m["role"] != "tool"):
            out.append({"role": "user", "text": SCREEN, "files": pics})
            pics = []
        if m is not None:
            out.append(m)
            if m.get("image"):
                pics.append({"name": "screen.png", "kind": "image", "mime": "image/png", "data": m["image"]})
    return out


def _ollama_body(model, system, messages, tools, ctx):
    msgs = [{"role": "system", "content": system}]
    messages = fitted(pictures_after(messages), room(system, tools, ctx))
    for m in messages:
        if m["role"] == "user":
            u = {"role": "user", "content": user_text(m)}
            if _images(m):
                u["images"] = [f["data"] for f in _images(m)]
            msgs.append(u)
        elif m["role"] == "tool":
            msgs.append({"role": "tool", "tool_name": m["name"], "content": m["text"]})
        else:
            a = {"role": "assistant", "content": m["text"]}
            if m.get("calls"):
                a["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["args"]}}
                                   for c in m["calls"]]
            msgs.append(a)
    # shift: with it a model that thinks in circles forgets the question and goes on for hours
    body = {"model": model, "messages": msgs, "stream": True, "shift": False,
            "options": {"num_ctx": ctx or 8192}}
    if level() != "normal":
        if "gpt-oss" in model:            # this one always thinks, but not always as long
            body["think"] = "low" if level() == "quick" else "high"
        elif level() == "quick":
            body["think"] = False
    if beside.get():
        body["options"]["num_gpu"] = 0
        body["options"]["num_predict"] = 1024
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
        entry = ratings.known(model)
        if hurried.get() is not None:
            body["options"]["num_predict"] = LONGEST
            if hurried.get().get("lost"):
                body["think"] = False
        elif ctx and entry and not entry.get("thinks"):
            # a small one can repeat itself inside a tool call until its memory is full, and nobody sees it
            body["options"]["num_predict"] = min(LONGEST, max(4096, ctx // 3))
    return body


def _no_more_thinking():
    if hurried.get() is not None:
        hurried.get()["lost"] = True


def _unfinished(text):
    _no_more_thinking()               # what it thought took the room that the call needed
    return {"text": text, "calls": [], "broken": True}, False


def warm(model, system, messages, tools, ctx):
    """Has the runner load an own model and read everything up to the next question, so that only
    the question itself is left when it comes. Asks for one word, which is thrown away."""
    body = _ollama_body(model, system, repair(messages), tools, ctx)
    body["stream"] = False
    body["options"]["num_predict"] = 1
    ollama.call("/api/chat", body, timeout=300)


CANT_SEE = "This AI can't look at pictures. Pick another one below."
UNSEEN = "(There was a picture here that you can't see.)"


def seen_by(model, messages):
    """The chat without its pictures when an own AI can't look at any. ProviderError when the newest
    question has one: it would only guess what's in it."""
    if not any(_images(m) or m.get("image") for m in messages) or ollama.sees(model):
        return messages
    asked = [m for m in messages if m["role"] == "user"]
    if asked and _images(asked[-1]):
        raise ProviderError(CANT_SEE)
    out = []
    for m in messages:
        if _images(m) or m.get("image"):
            m = {k: v for k, v in m.items() if k != "image"}
            m["text"] = f"{m['text']}\n{UNSEEN}".strip()
            if m.get("files"):
                m["files"] = [f for f in m["files"] if f["kind"] != "image"]
        out.append(m)
    return out


def _ollama(conn, model, system, messages, tools, event, cancelled, key, ctx):
    messages = seen_by(model, messages)
    body = _ollama_body(model, system, messages, tools, ctx)
    try:
        msg, lost = _ollama_answer(body, messages, event, cancelled)
    except ollama.OllamaError as e:
        if "think" not in body or "think" not in str(e).lower():
            raise
        del body["think"]             # this one doesn't think at all, or can't leave it
        msg, lost = _ollama_answer(body, messages, event, cancelled)
    if lost:                          # it thought until its memory was full: once more without
        _no_more_thinking()
        try:
            msg, lost = _ollama_answer({**body, "think": False}, messages, event, cancelled)
        except ollama.OllamaError:
            pass                      # this one can't answer without thinking
    if lost:
        if hurried.get() is not None:
            raise ProviderError("It only thought and never got to an answer.")
        raise ProviderError("The AI thought until its memory was full and never got to an answer. Ask "
                            "for a smaller step, start a new chat, or pick another AI below.")
    return msg


# llama-server's words for a tool call that stopped in the middle, mostly because the memory was full
UNFINISHED = "invalid tool call arguments"


def _ollama_answer(body, messages, event, cancelled):
    """(message, whether it only thought until it was cut off)"""
    try:
        resp = ollama.request("/api/chat", body, timeout=1800)
    except urllib.error.HTTPError as e:
        why = ollama._error_text(e)
        if UNFINISHED in why:
            return _unfinished("")
        if "does not support tools" in why:
            del body["tools"]
            resp = ollama.request("/api/chat", body, timeout=1800)
        elif ("image" in why.lower() or "vision" in why.lower()) and any(
                m.get("images") and m["content"] == SCREEN for m in body["messages"]):
            # it can still work with commands
            for m in body["messages"]:
                if m["content"] == SCREEN:
                    m.pop("images", None)
                    m["content"] = ("(You can't see pictures, so you can't see this one. Use commands instead. If it "
                                    "can't be done without seeing, tell the person to pick an AI that sees pictures.)")
            return _ollama_answer(body, messages, event, cancelled)
        elif "image" in why.lower() or "vision" in why.lower():
            raise ProviderError(CANT_SEE,
                                detail=why) from e
        else:
            raise ollama.OllamaError(why) from e
    text, calls, done, cut = "", [], False, False
    thought = wrote = 0
    with resp as r:
        for line in r:
            if cancelled():
                raise Cancelled()
            d = json.loads(line)
            if d.get("error"):
                if UNFINISHED in d["error"]:
                    return _unfinished(text)
                raise ollama.OllamaError(d["error"])
            m = d.get("message") or {}
            if m.get("thinking"):
                thought += len(m["thinking"].encode())
                event("thinking", m["thinking"])
            if m.get("content"):
                text += m["content"]
                event("text", m["content"])
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                a = fn.get("arguments")
                calls.append({"id": "local_" + uuid.uuid4().hex[:12],
                              "name": fn.get("name") or "",
                              "args": a if isinstance(a, dict) else args_of(a)})
            if d.get("done"):
                done, cut, wrote = True, d.get("done_reason") == "length", d.get("eval_count") or 0
                ratings.note(body["model"], d)
    if not done:
        raise OSError("the answer was cut off")
    # Ollama says nothing about a tool call it can't read (a mistake in its JSON, a tool that isn't there) and
    # leaves it out. It only shows in how much more was written than arrived.
    broken = "tools" in body and not calls and wrote > 20 + (thought + len(text.encode())) / 2
    if broken and cut:
        _no_more_thinking()
    return {"text": text + _cut(cut and not broken), "calls": [] if cut else calls, **({"broken": True} if broken else {})}, \
        cut and not text.strip() and not calls and not (broken and not thought)
