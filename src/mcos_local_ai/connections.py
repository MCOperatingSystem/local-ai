# SPDX-License-Identifier: GPL-3.0-or-later
"""Which AIs the MCOS AI assistant can use: models on this computer, the person's ChatGPT plan,
and API keys of AI companies. Keys and sign-ins are kept in one file only this user can read;
the assistant's own file tools refuse to open the folder it's in."""

import json
import os
import re
import threading
import uuid

from . import catalog, config, ollama, paths, remote

# kind -> name, API style, address, page where a key is made, first letters of its keys.
# Claude has no plan sign-in on purpose: Anthropic doesn't allow other apps to offer it
# (https://code.claude.com/docs/en/legal-and-compliance). OpenAI does, for open-source apps
# (https://developers.openai.com/siwc/token-sharing-open-source): see chatgpt.py.
KINDS = {
    "anthropic": ("Claude", "anthropic", "https://api.anthropic.com",
                  "https://platform.claude.com/settings/keys", "Anthropic"),
    "openai": ("OpenAI", "responses", "https://api.openai.com/v1",
               "https://platform.openai.com/api-keys", "OpenAI"),
    "gemini": ("Google Gemini", "chat", "https://generativelanguage.googleapis.com/v1beta/openai",
               "https://aistudio.google.com/apikey", "Google"),
    "xai": ("xAI Grok", "chat", "https://api.x.ai/v1", "https://console.x.ai", "xAI"),
    "mistral": ("Mistral", "chat", "https://api.mistral.ai/v1",
                "https://console.mistral.ai/api-keys", "Mistral"),
    "deepseek": ("DeepSeek", "chat", "https://api.deepseek.com",
                 "https://platform.deepseek.com/api_keys", "DeepSeek"),
    "groq": ("Groq", "chat", "https://api.groq.com/openai/v1",
             "https://console.groq.com/keys", "Groq"),
    "openrouter": ("OpenRouter", "chat", "https://openrouter.ai/api/v1",
                   "https://openrouter.ai/settings/keys", "OpenRouter"),
    "custom": ("Another company", "chat", "", "", "that company"),
    "chatgpt": ("ChatGPT plan", "responses", "https://api.openai.com/v1", "", "OpenAI"),
    "local": ("On this computer", "ollama", "", "", ""),
}
KEY_KINDS = [k for k in KINDS if k not in ("chatgpt", "local")]
LOCAL = {"id": "local", "kind": "local", "name": "On this computer"}

# Not chat models (and "AI art" ones are never offered).
NOT_CHAT = re.compile(r"image|imagen|dall-?e|sora|veo|video|whisper|tts|speech|audio|realtime|"
                      r"transcri|embed|moderation|guard|rerank|ocr|flux|diffusion|lyria|"
                      r"instruct-0914|babbage|davinci|nano-banana", re.I)

_lock = threading.RLock()


def _file():
    return os.path.join(paths.root(), "connections.json")


def write_private(path, data):
    """Saves JSON readable by this user only, never half-written."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _load():
    try:
        with open(_file()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def saved():
    return [c for c in _load().get("connections", []) if c.get("kind") in KINDS]


def get(cid):
    return LOCAL if cid == "local" else next((c for c in saved() if c["id"] == cid), None)


def save(conn):
    """Adds or updates a connection; returns it with its id."""
    with _lock:
        data = _load()
        rows = data.setdefault("connections", [])
        conn = dict(conn)
        conn.setdefault("id", uuid.uuid4().hex[:12])
        for i, c in enumerate(rows):
            if c["id"] == conn["id"]:
                rows[i] = conn
                break
        else:
            rows.append(conn)
        write_private(_file(), data)
        return conn


def remove(cid):
    with _lock:
        data = _load()
        data["connections"] = [c for c in data.get("connections", []) if c["id"] != cid]
        write_private(_file(), data)


def host_id():
    """This computer's random id for "Sign in with ChatGPT" (says nothing about the person)."""
    with _lock:
        data = _load()
        if not data.get("host_id"):
            data["host_id"] = f"urn:uuid:{uuid.uuid4()}"
            write_private(_file(), data)
        return data["host_id"]


def style(conn):
    return KINDS[conn["kind"]][1]


def base(conn):
    return (conn.get("base") or KINDS[conn["kind"]][2]).rstrip("/")


def company(conn, model=""):
    """Who receives what's written in the chat ("" = nobody, it stays on this computer or the
    person's own home server)."""
    if conn["kind"] == "local":
        if ollama.is_cloud(model):
            return "Ollama"
        r = remote.active()
        return f"{remote.name()} (someone else's PC)" if r and remote.foreign(r) else ""
    if conn.get("own"):
        return ""                         # their own server, they said
    if conn["kind"] == "custom":
        return conn.get("name") or "that company"
    return KINDS[conn["kind"]][4]


def check_base(url):
    """A usable API address, or ValueError saying what's wrong. Plain http only works on the
    home network: a key must never cross the internet unencrypted."""
    from . import web
    url = url.strip().rstrip("/")
    url = re.sub(r"/(chat/completions|models)$", "", url)
    if not re.match(r"https?://[^/\s]+", url):
        raise ValueError("The address has to start with https://")
    if url.startswith("http://") and not web.is_private(url):
        raise ValueError("That address isn't encrypted (http). Use one that starts with "
                         "https://, or your key could be stolen on the way.")
    return url


def is_chat_model(mid):
    return not NOT_CHAT.search(mid) and not catalog.is_image_model(mid)


def local_models():
    """[(model name, label, context)] set up where the own models run now (this computer or
    the home PC). Private chats' aren't listed."""
    out, seen, away = [], set(), bool(remote.active())
    for p in config.visible():
        if p.get("home", away) != away:
            continue                      # (without "home": from before there was a switch)
        n = p.get("ollama_name")
        if n and n not in seen:
            seen.add(n)
            out.append((n, p.get("model_label") or n, int(p.get("ctx") or 8192)))
    return out


def model_context(name):
    return max([c for n, _, c in local_models() if n == name] or [8192])


def choices():
    """Every model that can be picked now: [(connection, model id, label)]."""
    out = [(LOCAL, n, lab) for n, lab, _ in local_models()]
    for c in saved():
        for m in c.get("models") or []:
            out.append((c, m["id"], m.get("name") or m["id"]))
    return out


def default_choice():
    """(connection id, model id) for a new chat: the last one used, else the first there is."""
    last = config.load().get("assistant_model")
    all_ = [(c["id"], m) for c, m, _ in choices()]
    if last and tuple(last) in all_:
        return tuple(last)
    return all_[0] if all_ else None


def remember_choice(cid, model):
    config.update(assistant_model=[cid, model])


def label(cid, model):
    return next((lab for c, m, lab in choices() if c["id"] == cid and m == model), model)
