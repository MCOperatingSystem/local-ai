# SPDX-License-Identifier: GPL-3.0-or-later
"""Connectors: other services and programs the assistant can use, through the Model Context Protocol
(MCP), the same way as in Claude and others. Either an address (Streamable HTTP) or a program on this
computer (stdio). Speaks the 2026-07-28 protocol and, with older servers, the one with a handshake.

The assistant doesn't get every tool of every connector up front, which would fill an own AI's
memory: it sees their names, and reads how to use one when it needs it (extras.py).

Keys and sign-ins are in one file only this user can read. The AI never sees them."""

import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import connections, osdep, paths

NEW, OLD = "2026-07-28", "2025-11-25"
META = "io.modelcontextprotocol/"
MODERN = (-32020, -32021, -32022)        # errors only servers with the new protocol know
TIMEOUT = 120
_lock = threading.RLock()
_open = {}                    # connector id: its Session


class ConnectorError(Exception):
    pass


class SignIn(ConnectorError):
    """The service wants the person to sign in."""

    def __init__(self, text, about=""):
        super().__init__(text)
        self.about = about        # its WWW-Authenticate header


# --- the saved ones --------------------------------------------------------------------------------

def _file():
    return os.path.join(paths.root(), "connectors.json")


def every():
    try:
        with open(_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save(c):
    with _lock:
        rows = every()
        c.setdefault("id", uuid.uuid4().hex[:8])
        if any(r["id"] == c["id"] for r in rows):
            rows = [c if r["id"] == c["id"] else r for r in rows]
        else:
            rows.append(c)
        connections.write_private(_file(), rows)
        return c


def remove(cid):
    close(cid)
    with _lock:
        connections.write_private(_file(), [c for c in every() if c["id"] != cid])


def close(cid=None):
    with _lock:
        for k in [cid] if cid else list(_open):
            if s := _open.pop(k, None):
                s.close()


def understood(text):
    """What the person pasted, as connectors: an address, a command, or the JSON from a website
    ("mcpServers": …)."""
    text = text.strip()
    if text.startswith("{"):
        try:
            d = json.loads(text)
        except ValueError as e:
            raise ValueError("This JSON is incomplete. Copy all of it, from the first { to the last }.") from e
        d = d.get("mcpServers") or d.get("servers") or d
        if "command" in d or "url" in d:
            d = {"": d}
        out = []
        for name, s in d.items():
            if not isinstance(s, dict) or not (s.get("command") or s.get("url")):
                continue
            if s.get("url"):
                out.append({"name": name or _host(s["url"]), "url": _address(s["url"]),
                            "headers": {str(k): str(v) for k, v in (s.get("headers") or {}).items()}})
            else:
                out.append({"name": name or os.path.basename(s["command"]),
                            "command": [str(s["command"]), *map(str, s.get("args") or [])],
                            "env": {str(k): str(v) for k, v in (s.get("env") or {}).items()}})
        if not out:
            raise ValueError("There's no connector in this JSON.")
        return out
    if re.match(r"https?://", text):
        return [{"name": _host(text), "url": _address(text)}]
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", text) and "." in text.split("/")[0]:
        return [{"name": _host("https://" + text), "url": _address("https://" + text)}]
    try:
        words = shlex.split(text) if not osdep.WINDOWS else [w.strip("\"'") for w in shlex.split(text, posix=False)]
    except ValueError as e:
        raise ValueError("A quotation mark is missing in this command.") from e
    if not words:
        raise ValueError("Paste the connector's address or command.")
    known = [w for w in words[1:] if not w.startswith("-")]
    name = re.sub(r"@[^/]*$|^.*/", "", known[0]) if known else os.path.basename(words[0])
    return [{"name": name or words[0], "command": words, "env": {}}]


def _host(url):
    parts = [p for p in (urllib.parse.urlparse(url).hostname or "").split(".") if p not in ("www", "mcp", "api")]
    return (parts[-2] if len(parts) > 1 else parts[0] if parts else "Connector").capitalize()


def _address(url):
    try:
        return connections.check_base(url)
    except ValueError as e:
        raise ValueError(str(e)) from e


# --- talking to one -----------------------------------------------------------------------------------

def _meta(version):
    return {META + "protocolVersion": version, META + "clientInfo": {"name": "MCOS AI", "version": paths.version()},
            META + "clientCapabilities": {}}


HELLO = {"protocolVersion": OLD, "capabilities": {}, "clientInfo": {"name": "MCOS AI", "version": "1"}}


class Session:
    def __init__(self, c):
        self.c, self.count, self.modern, self.version = c, 0, None, NEW
        self.lock, self.found = threading.RLock(), None

    def tools(self):
        if self.found is None:
            rows, after = [], None
            for _ in range(20):
                d = self.ask("tools/list", {"cursor": after} if after else {})
                rows += [t for t in d.get("tools") or [] if isinstance(t, dict) and t.get("name")]
                after = d.get("nextCursor")
                if not after:
                    break
            self.found = rows
        return self.found

    def use(self, name, args):
        """(text, failed?, a PNG picture or None)"""
        d = self.ask("tools/call", {"name": name, "arguments": args})
        if d.get("resultType") == "input_required":
            return "This tool wants to ask the person something, which MCOS AI can't do yet.", True, None
        out, pic = [], None
        for x in d.get("content") or []:
            kind = x.get("type")
            if kind == "text":
                out.append(x.get("text") or "")
            elif kind == "image":
                pic = pic or (x if x.get("mimeType") == "image/png" else None)
                out.append("(a picture)")
            elif kind == "resource":
                r = x.get("resource") or {}
                out.append(r.get("text") or f"({r.get('uri')})")
            elif kind == "resource_link":
                out.append(f"{x.get('name')}: {x.get('uri')}")
        if not out and d.get("structuredContent") is not None:
            out.append(json.dumps(d["structuredContent"], ensure_ascii=False))
        return "\n".join(out) or "(nothing)", bool(d.get("isError")), pic and pic.get("data")

    def ask(self, method, params):
        with self.lock:
            if self.modern is None:
                self.meet()
            return self.result(self.send(method, params))

    def result(self, d):
        if e := d.get("error"):
            raise ConnectorError(str(e.get("message") or e)[:600])
        return d.get("result") or {}

    def body(self, method, params, note=False):
        d = {"jsonrpc": "2.0", "method": method, "params": dict(params)}
        if self.modern is not False:
            d["params"]["_meta"] = _meta(self.version)
        if not note:
            self.count += 1
            d["id"] = self.count
        return d

    def older(self, d):
        """After the first question: False when it speaks the new protocol. Picks its version."""
        e = d.get("error")
        if not e:
            return False
        if e.get("code") in MODERN:
            have = (e.get("data") or {}).get("supported") or []
            new = [v for v in have if v >= NEW]
            if e["code"] == -32022 and new and self.version not in new:
                self.version = max(new)
            return bool(have) and not new
        return True


class Program(Session):
    """A program on this computer; one line of JSON each way."""

    def __init__(self, c):
        super().__init__(c)
        self.p, self.waiting, self.said = None, {}, []

    def start(self):
        env = {**os.environ, **(self.c.get("env") or {})}
        first, *rest = self.c["command"]
        try:
            # (Windows finds "npx" only by its whole name, npx.cmd)
            self.p = subprocess.Popen([osdep.WINDOWS and shutil.which(first) or first, *rest], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, env=env, cwd=os.path.expanduser("~"),
                                      start_new_session=True)
        except OSError as e:
            word = self.c["command"][0]
            raise ConnectorError(f"\"{word}\" isn't installed on this computer." if isinstance(e, FileNotFoundError)
                                 else f"\"{word}\" can't be started: {e.strerror}") from e
        threading.Thread(target=self.listen, args=(self.p,), daemon=True).start()
        threading.Thread(target=self.errors, args=(self.p,), daemon=True).start()

    def errors(self, p):
        for line in p.stderr:
            self.said = (self.said + [line.decode("utf-8", "replace").strip()])[-5:]

    def listen(self, p):
        for line in p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue                  # some print other things too
            if "method" in d and "id" in d:       # it asks something: nothing of that is offered
                self.write({"jsonrpc": "2.0", "id": d["id"], **({"result": {}} if d["method"] == "ping" else {
                    "error": {"code": -32601, "message": "not supported"}})})
            elif (w := self.waiting.pop(d.get("id"), None)) is not None:
                w[1] = d
                w[0].set()
        for w in list(self.waiting.values()):
            w[0].set()

    def write(self, d):
        try:
            self.p.stdin.write(json.dumps(d).encode() + b"\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass                          # it ended; whoever waits hears of it

    def send(self, method, params, wait=TIMEOUT):
        if self.p is None or self.p.poll() is not None:
            if self.p is not None:
                self.modern = None
                self.p = None
                self.meet()
            else:
                self.start()
        d = self.body(method, params)
        w = self.waiting[d["id"]] = [threading.Event(), None]
        self.write(d)
        if self.p.poll() is not None:
            w[0].wait(1)
        elif not w[0].wait(wait):
            self.waiting.pop(d["id"], None)
            raise TimeoutError()
        if w[1] is None:
            raise ConnectorError(f"{self.c['name']} stopped. " + " ".join(self.said)[-400:])
        return w[1]

    def meet(self):
        self.modern = True
        try:
            old = self.older(self.send("server/discover", {}, 60))
        except TimeoutError:
            old = True
        if old:
            self.modern = False
            self.result(self.send("initialize", HELLO, 60))
            self.write(self.body("notifications/initialized", {}, note=True))

    def ask(self, method, params):
        try:
            return super().ask(method, params)
        except TimeoutError as e:
            raise ConnectorError(f"{self.c['name']} didn't answer.") from e

    def close(self):
        if self.p and self.p.poll() is None:
            self.p.stdin.close()
            try:
                self.p.wait(2)
            except subprocess.TimeoutExpired:
                self.p.terminate()


def _header(v):
    v = str(v).lower() if isinstance(v, bool) else str(v)
    if re.fullmatch(r"[\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?", v) and not re.fullmatch(r"=\?base64\?.*\?=", v):
        return v
    return f"=?base64?{base64.b64encode(v.encode()).decode()}?="


def marked(schema, way=()):
    """[(header, path)] of the values a tool wants in the headers too (x-mcp-header)."""
    out = []
    for k, p in (schema.get("properties") or {}).items() if isinstance(schema, dict) else ():
        if isinstance(p, dict):
            if p.get("x-mcp-header"):
                out.append((str(p["x-mcp-header"]), way + (k,)))
            out += marked(p, way + (k,))
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                       # the key only goes where it belongs


_web = urllib.request.build_opener(_NoRedirect)


def _http(url, data=None, headers=None, timeout=30):
    """(status, headers, answer) also for errors; ConnectorError without a connection."""
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "mcos-local-ai", **(headers or {})})
    try:
        with _web.open(req, timeout=timeout) as r:
            return r.status, r.headers, r.read(20_000_000)
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read(1_000_000)
    except (OSError, ValueError) as e:
        raise ConnectorError(f"Couldn't reach {urllib.parse.urlparse(url).hostname}: {getattr(e, 'reason', e)}") from e


class Address(Session):
    """A service on the web (or on the home network)."""
    session = None

    def headers(self, d):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             **(self.c.get("headers") or {})}
        if self.c.get("sign_in"):
            h["Authorization"] = "Bearer " + access_token(self.c)
        if self.modern is False:
            h["MCP-Protocol-Version"] = self.version
            if self.session:
                h["Mcp-Session-Id"] = self.session
            return h
        h.update({"MCP-Protocol-Version": self.version, "Mcp-Method": d["method"]})
        if "name" in d["params"]:
            h["Mcp-Name"] = _header(d["params"]["name"])
        if d["method"] == "tools/call":
            spec = next((t for t in self.found or [] if t["name"] == d["params"]["name"]), {})
            for name, way in marked(spec.get("inputSchema") or {}):
                v = d["params"]["arguments"]
                for k in way:
                    v = v.get(k) if isinstance(v, dict) else None
                if v is not None and re.fullmatch(r"[!#$%&'*+.^_`|~\w-]+", name):
                    h["Mcp-Param-" + name] = _header(v)
        return h

    def send(self, method, params, note=False):
        d = self.body(method, params, note)
        status, head, raw = _http(self.c["url"], json.dumps(d).encode(), self.headers(d), TIMEOUT)
        if status in (401, 403) and not note:
            raise SignIn(f"{self.c['name']} wants you to sign in." if status == 401 else
                         f"{self.c['name']} doesn't allow this.", head.get("WWW-Authenticate") or "")
        self.session = head.get("Mcp-Session-Id") or self.session
        if note:
            return {}
        text = raw.decode("utf-8", "replace")
        rows = []
        if "event-stream" in (head.get("Content-Type") or ""):
            for ev in re.split(r"\r?\n\r?\n", text):
                data = "\n".join(x[5:].lstrip() for x in ev.splitlines() if x.startswith("data:"))
                rows.append(data)
        else:
            rows.append(text)
        for r in rows:
            try:
                x = json.loads(r)
            except ValueError:
                continue
            if isinstance(x, dict) and ("result" in x or "error" in x) and x.get("id") in (d["id"], None):
                if status == 404 and self.modern is False and self.session:
                    break
                return x
        if self.modern is False and status == 404 and self.session:
            self.session = None           # it forgot us (restarted): shake hands again
            self.meet()
            return self.send(method, params)
        if self.modern is True and self.found is None and method == "tools/list":
            return {"error": {"code": 0, "message": f"HTTP {status}"}}
        raise ConnectorError(f"{self.c['name']} answered with an error ({status}).")

    def meet(self):
        if self.modern is None:
            self.modern = True
            if not self.older(self.send("tools/list", {})):
                return
        self.modern, self.version = False, OLD
        self.version = self.result(self.send("initialize", HELLO)).get("protocolVersion") or OLD
        self.send("notifications/initialized", {}, note=True)

    def close(self):
        pass


def session(c):
    with _lock:
        if c["id"] not in _open:
            _open[c["id"]] = Address(c) if c.get("url") else Program(c)
        return _open[c["id"]]


def check(c):
    """Connects and remembers the names of its tools."""
    s = Address(c) if c.get("url") else Program(c)
    try:
        c["tools"] = [{"name": t["name"], "about": re.sub(r"\s+", " ", str(t.get("description") or ""))[:120]}
                      for t in s.tools()]
    except ConnectorError:
        s.close()
        raise
    save(c)
    with _lock:
        old, _open[c["id"]] = _open.get(c["id"]), s
    if old:
        old.close()
    return c


def find(name):
    rows = [c for c in every() if c.get("tools")]
    c = next((c for c in rows if c["name"].lower() == str(name).lower().strip()), None)
    if c is None:
        raise ConnectorError("There's no connector called that. There are: " + ", ".join(c["name"] for c in rows))
    return c


# --- signing in (OAuth) -----------------------------------------------------------------------------------

def _get(url):
    status, _, raw = _http(url, headers={"Accept": "application/json"})
    try:
        d = json.loads(raw) if status == 200 else None
    except ValueError:
        d = None
    return d if isinstance(d, dict) else None


def _safe(url, what):
    u = urllib.parse.urlparse(str(url or ""))
    if u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost"):
        raise ConnectorError(f"This service's {what} isn't encrypted, so MCOS AI doesn't use it.")
    return url


def discover(c, about=""):
    """(who signs people in there: its metadata, the resource's name, scopes)"""
    u = urllib.parse.urlparse(c["url"])
    base, way = f"{u.scheme}://{u.netloc}", u.path.rstrip("/")
    told = re.search(r'resource_metadata="([^"]+)"', about)
    res = None
    for url in ([told.group(1)] if told else []) + [f"{base}/.well-known/oauth-protected-resource{way}",
                                                    f"{base}/.well-known/oauth-protected-resource"]:
        if res := _get(_safe(url, "sign-in")):
            break
    res = res or {}
    issuer = (res.get("authorization_servers") or [base])[0].rstrip("/")
    i = urllib.parse.urlparse(_safe(issuer, "sign-in"))
    root, path = f"{i.scheme}://{i.netloc}", i.path.rstrip("/")
    meta = None
    for url in dict.fromkeys((f"{root}/.well-known/oauth-authorization-server{path}",
                              f"{root}/.well-known/openid-configuration{path}",
                              f"{root}{path}/.well-known/openid-configuration")):
        if meta := _get(url):
            break
    if not meta or not meta.get("authorization_endpoint") or not meta.get("token_endpoint"):
        raise ConnectorError(f"{c['name']} wants a sign-in, but doesn't say how. Many services give you a key "
                             "instead: put it in the key box.")
    if meta.get("issuer") and meta["issuer"].rstrip("/") != issuer:
        raise ConnectorError(f"{c['name']}'s sign-in names the wrong issuer, so MCOS AI stopped.")
    if "S256" not in (meta.get("code_challenge_methods_supported") or ["S256"]):
        raise ConnectorError(f"{c['name']}'s sign-in isn't safe enough (no PKCE).")
    for k in ("authorization_endpoint", "token_endpoint"):
        _safe(meta[k], "sign-in")
    scope = re.search(r'scope="([^"]+)"', about)
    return meta, res.get("resource") or c["url"], scope.group(1) if scope else " ".join(res.get("scopes_supported") or [])


def _form(url, **fields):
    status, _, raw = _http(url, urllib.parse.urlencode({k: v for k, v in fields.items() if v}).encode(),
                           {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"})
    try:
        d = json.loads(raw)
    except ValueError:
        d = {}
    if status >= 400 or not d.get("access_token"):
        raise ConnectorError(str(d.get("error_description") or d.get("error") or f"error {status}"))
    return d


def sign_in(c, open_browser, cancelled=lambda: False, about="", wait=600):
    """Signs in on the service's own page in the person's browser."""
    meta, resource, scope = discover(c, about)
    box, state = {}, secrets.token_urlsafe(24)

    class Back(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            ok = u.path == "/callback" and secrets.compare_digest(q.get("state", ""), state)
            if ok:
                box.setdefault("q", q)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<p>You can close this page and go back to MCOS AI.</p>" if ok else b"")

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Back)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        redirect = f"http://127.0.0.1:{srv.server_port}/callback"
        if not meta.get("registration_endpoint"):
            raise ConnectorError(f"{c['name']} only lets apps in that it knows. If it gives you a key, put that "
                                 "into the key box.")
        status, _, raw = _http(_safe(meta["registration_endpoint"], "sign-in"), json.dumps({
            "client_name": "MCOS AI", "redirect_uris": [redirect], "application_type": "native",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"}).encode(), {"Content-Type": "application/json"})
        try:
            client = json.loads(raw)
            client["client_id"]
        except (ValueError, KeyError, TypeError) as e:
            raise ConnectorError(f"{c['name']} didn't let MCOS AI sign in ({status}).") from e
        verifier = secrets.token_urlsafe(48)
        ask = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect, "state": state,
               "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
               "code_challenge_method": "S256", "resource": resource, **({"scope": scope} if scope else {})}
        page = meta["authorization_endpoint"]
        open_browser(page + ("&" if "?" in page else "?") + urllib.parse.urlencode(ask))
        end = time.monotonic() + wait
        while "q" not in box:
            if cancelled() or time.monotonic() > end:
                raise ConnectorError("You didn't finish signing in.")
            time.sleep(0.2)
        q = box["q"]
        if q.get("iss") and meta.get("issuer") and q["iss"].rstrip("/") != meta["issuer"].rstrip("/"):
            raise ConnectorError("The answer came from someone else, so MCOS AI stopped.")
        if not q.get("code"):
            raise ConnectorError(q.get("error_description") or "You didn't allow it.")
        tok = _form(meta["token_endpoint"], grant_type="authorization_code", code=q["code"], redirect_uri=redirect,
                    client_id=client["client_id"], client_secret=client.get("client_secret"), code_verifier=verifier,
                    resource=resource)
    finally:
        srv.shutdown()
        srv.server_close()
    c["sign_in"] = {"token_endpoint": meta["token_endpoint"], "client_id": client["client_id"],
                    "client_secret": client.get("client_secret"), "resource": resource, **_kept(tok)}
    return c


def _kept(tok):
    out = {"access": tok["access_token"], "until": time.time() + int(tok.get("expires_in") or 3600 * 24 * 365)}
    if tok.get("refresh_token"):
        out["refresh"] = tok["refresh_token"]
    return out


def access_token(c):
    with _lock:
        s = c["sign_in"]
        if s["until"] - 60 < time.time() and s.get("refresh"):
            try:
                tok = _form(s["token_endpoint"], grant_type="refresh_token", refresh_token=s["refresh"],
                            client_id=s["client_id"], client_secret=s.get("client_secret"), resource=s["resource"])
            except ConnectorError as e:
                raise SignIn(f"{c['name']}'s sign-in ran out. Sign in again in Settings.") from e
            s.update(_kept(tok))
            if c.get("id"):
                save(c)
        return s["access"]
