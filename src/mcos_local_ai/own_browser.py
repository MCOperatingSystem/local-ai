# SPDX-License-Identifier: GPL-3.0-or-later
"""The AI's one browser: MC-Browser in a window of its own, with its own cookies. Everything MCOS AI
does on the web happens there. It stays off the screen until the person presses "Open browser"; then they see
all of it, and can click and type in it too, for example to sign in. There's no second, hidden way: web.py reads its pages here as well.

* Browser is what the assistant uses for sites that need clicking: one tab, with the sign-ins.
* fetch() is for searching and reading: a new tab for each page, in a container without the sign-ins,
  so just looking something up never shows a site who the person is.

The AI works with a page's text and its numbered links, buttons and boxes, so any AI can use it, also
ones that can't see pictures. The browser is driven with WebDriver BiDi, which MC-Browser has built in."""

import atexit
import base64
import json
import os
import queue
import re
import socket
import struct
import subprocess
import threading
import time

from . import knowledge, mcbrowser, osdep

AVAILABLE = mcbrowser.AVAILABLE
KEEP = 8                      # tabs with pages it read that stay open
MOST = 3_000_000              # letters of a page

# --- what runs in a page --------------------------------------------------------------------------------

# Numbers everything usable (unless keep) and describes it.
READ_JS = r"""(function(keep) {
  var q = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],' +
          '[role=menuitem],[role=checkbox],[contenteditable=""],[contenteditable=true]';
  var all = Array.from(document.querySelectorAll(q)), items = [];
  var n = 0, map = window.__mcos || (window.__mcos = new Map());
  if (!keep) map.clear();
  function clean(s) { return (s || '').toString().replace(/\s+/g, ' ').trim().slice(0, 120); }
  function name(e) {
    var l = e.labels && e.labels.length ? e.labels[0].innerText : '';
    var b = /^(submit|button|reset)$/i.test(e.type) ? e.value : '';
    var img = e.querySelector ? e.querySelector('img[alt]') : null;
    return clean(e.getAttribute('aria-label') || l || b ||
      (/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) ? '' : e.innerText) || e.placeholder ||
      e.title || e.name || (img && img.alt));
  }
  function usable(e) {
    var r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility != 'hidden' && !e.disabled &&
      e.type != 'hidden';
  }
  function describe(e, id) {
    var t = e.tagName, box = t == 'TEXTAREA' || t == 'SELECT' || e.isContentEditable ||
      (t == 'INPUT' && !/^(submit|button|reset|checkbox|radio|image|file)$/i.test(e.type));
    var hint = [e.type, e.autocomplete, e.name, e.id].join(' ');
    var f = e.form, text = name(e) || '(no name)';
    if (box && e.value && !/password/i.test(e.type)) text += ' (now: ' + clean(e.value) + ')';
    if (t == 'SELECT') text += ' (choices: ' + Array.from(e.options).slice(0, 30).map(
      function(o) { return clean(o.text); }).join(' | ') + ')';
    if (/^(checkbox|radio)$/i.test(e.type)) text += e.checked ? ' (ticked)' : ' (not ticked)';
    return {n: id, kind: box ? 'box' : (t == 'A' ? 'link' : 'button'), text: text,
      secret: box && /password|cc-|card.?n|cvc|cvv|iban|one-time/i.test(hint),
      sends: !!f && (f.method || 'get').toLowerCase() == 'post' &&
        (box || /^(submit|image)$/i.test(e.type)),
      url: location.href};
  }
  if (keep) map.forEach(function(e, id) { if (e.isConnected) items.push(describe(e, id)); });
  else for (var i = 0; i < all.length && n < 150; i++)
    if (usable(all[i])) { n++; map.set(n, all[i]); items.push(describe(all[i], n)); }
  return JSON.stringify({title: document.title, url: location.href, items: items,
    text: (document.body ? document.body.innerText : '').replace(/\n\s*\n+/g, '\n\n')});
})(%s)"""

# shows the person where the AI clicks and types
GLOW = """function glow(e) { try { e.animate([{outline: '4px solid #1f9d57', outlineOffset: '2px'},
  {outline: '4px solid transparent', outlineOffset: '8px'}], 1500); } catch (x) {} }"""

CLICK_JS = GLOW + """(function() { var e = window.__mcos && window.__mcos.get(%d);
  if (!e || !e.isConnected) return false; e.scrollIntoView({block: 'center'}); e.focus();
  glow(e); e.click(); return true; })()"""

TYPE_JS = GLOW + r"""(function(id, text, send) {
  var e = window.__mcos && window.__mcos.get(id); if (!e || !e.isConnected) return false;
  e.scrollIntoView({block: 'center'}); e.focus(); glow(e);
  if (e.tagName == 'SELECT') {
    var o = Array.from(e.options).find(function(o) {
      return o.text.trim().toLowerCase() == text.trim().toLowerCase() || o.value == text; });
    if (!o) return false; e.value = o.value;
  } else if (e.isContentEditable) {
    document.execCommand('selectAll'); document.execCommand('insertText', false, text);
  } else {
    var p = e.tagName == 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
    Object.getOwnPropertyDescriptor(p.prototype, 'value').set.call(e, text);
  }
  e.dispatchEvent(new Event('input', {bubbles: true}));
  e.dispatchEvent(new Event('change', {bubbles: true}));
  if (send) {
    var k = {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true};
    var go = e.dispatchEvent(new KeyboardEvent('keydown', k));
    e.dispatchEvent(new KeyboardEvent('keyup', k));
    if (go && e.form) e.form.requestSubmit();
  }
  return true; })(%d, %s, %s)"""


# a page that's about to be left still says it's complete until the next one answers
LEAVES_JS = "window.__mcosLeaves = false; addEventListener('beforeunload', function() { window.__mcosLeaves = true; }, {once: true}); true"
LEAVING = 8                   # seconds a website gets to answer after a click
READY_JS = "document.readyState == 'complete' && (window.__mcosLeaves ? 'leaving' : 'ready')"


# --- talking with the browser ----------------------------------------------------------------------------

class Closed(RuntimeError):
    def __init__(self):
        super().__init__("the browser was closed")


class Refused(RuntimeError):
    """The browser's own error. kind: its short name."""

    def __init__(self, kind, text):
        self.kind = kind
        super().__init__(text)


class Link:
    """A WebSocket to the browser. ask() from any thread; on_event is called in the reading thread."""

    def __init__(self, port, on_event):
        self.on_event, self.n, self.waiting = on_event, 0, {}
        self.lock, self.sending, self.over, self.left = threading.Lock(), threading.Lock(), False, b""
        self.s = socket.create_connection(("127.0.0.1", port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET /session HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.left:
            self._more()
        top, self.left = self.left.split(b"\r\n\r\n", 1)
        if b" 101" not in top.split(b"\r\n")[0]:
            raise RuntimeError("the AI's browser can't be reached")
        self.s.settimeout(None)
        threading.Thread(target=self._listen, daemon=True).start()

    def _more(self):
        got = self.s.recv(1 << 16)
        if not got:
            raise OSError("closed")
        self.left += got

    def _take(self, n):
        if len(self.left) < n:
            parts, have = [self.left], len(self.left)
            while have < n:
                got = self.s.recv(1 << 16)
                if not got:
                    raise OSError("closed")
                parts.append(got)
                have += len(got)
            self.left = b"".join(parts)
        out, self.left = self.left[:n], self.left[n:]
        return out

    def _send(self, kind, data):
        n, mask = len(data), os.urandom(4)
        size = bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else \
            b"\xff" + struct.pack(">Q", n)
        pad = (mask * (n // 4 + 1))[:n]
        data = (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")
        with self.sending:
            self.s.sendall(bytes([128 | kind]) + size + mask + data)

    def _listen(self):
        text = b""
        try:
            while True:
                a, b = self._take(2)
                n = b & 127
                if n > 125:
                    n = struct.unpack(*((">H", self._take(2)) if n == 126 else (">Q", self._take(8))))[0]
                data, kind = self._take(n), a & 15
                if kind == 8:
                    break
                if kind == 9:
                    self._send(10, data)
                if kind > 2:
                    continue
                text += data
                if a & 128:
                    self._got(json.loads(text))
                    text = b""
        except (OSError, ValueError, struct.error):
            pass
        with self.lock:
            self.over = True
            waiting, self.waiting = self.waiting, {}
        for q in waiting.values():
            q.put(None)
        self.on_event("closed", {})
        self.s.close()

    def _got(self, m):
        if m.get("type") == "event":
            return self.on_event(m["method"], m["params"])
        with self.lock:
            q = self.waiting.pop(m.get("id"), None)
        if q:
            q.put(m)

    def start(self, method, q=None, /, **params):
        """Sends it; the answer comes into the queue."""
        q = q or queue.Queue()
        with self.lock:
            if self.over:
                raise Closed()
            self.n += 1
            n = self.n
            self.waiting[n] = q
        try:
            self._send(1, json.dumps({"id": n, "method": method, "params": params}).encode())
        except OSError:
            raise Closed() from None
        return q

    @staticmethod
    def result(m):
        if m is None:
            raise Closed()
        if m.get("type") == "error":
            raise Refused(m.get("error", ""), m.get("message") or m.get("error") or "it didn't work")
        return m["result"]

    def ask(self, method, /, wait=30, **params):
        try:
            return self.result(self.start(method, **params).get(timeout=wait))
        except queue.Empty:
            raise TimeoutError("the browser didn't answer. The page may be asking something in a small "
                               "window: the person has to press \"Open browser\" and answer that first") from None


class Window:
    """The open browser. tabs: {tab: the tab that opened it}, only those with the sign-ins."""

    def __init__(self, status, cancelled):
        self.program = mcbrowser.Program(mcbrowser.get(status, cancelled))
        self.moving = threading.Lock()     # one tab opens or closes at a time
        self.lock, self.tabs, self.read, self.watched, self.busy = threading.Lock(), {}, [], {}, set()
        self.downloads = []                # what began to download in the tabs with the sign-ins
        try:
            self.link = Link(self.program.port, self.event)
            self.link.ask("session.new", capabilities={"alwaysMatch": {     # (questions are for the person)
                "unhandledPromptBehavior": {"default": "ignore"}}})
            for c in self.link.ask("browser.getUserContexts")["userContexts"]:
                if c["userContext"] != "default":        # left from last time
                    self.link.ask("browser.removeUserContext", userContext=c["userContext"])
            self.reading = self.link.ask("browser.createUserContext")["userContext"]
            self.link.ask("browser.setDownloadBehavior", downloadBehavior={"type": "denied"},
                          userContexts=[self.reading])
            self.link.ask("session.subscribe", events=[
                "browsingContext.contextCreated", "browsingContext.contextDestroyed"])
            self.link.ask("session.subscribe", events=["network.beforeRequestSent", "browsingContext.downloadWillBegin"],
                          userContexts=[self.reading])
            # (saved right away, like the person's own browsers do it, without a window that asks where)
            os.makedirs(to := downloads(), exist_ok=True)
            self.link.ask("browser.setDownloadBehavior", userContexts=["default"],
                          downloadBehavior={"type": "allowed", "destinationFolder": to})
            self.link.ask("session.subscribe", events=["browsingContext.downloadWillBegin", "browsingContext.downloadEnd"],
                          userContexts=["default"])
            for _ in range(100):           # (its window may take a moment)
                if old := [t["context"] for t in self.link.ask("browsingContext.getTree", maxDepth=0)["contexts"]]:
                    break
                time.sleep(0.05)
            for t in old[1:]:              # last time's tabs were only there for the sign-ins
                self.close_tab(t)
            with self.lock:
                self.tabs = {t: None for t in old[:1]}
        except BaseException:
            self.program.p.terminate()
            self.program.stop(3)
            raise

    def alive(self):
        return self.program.alive() and not self.link.over

    # what happens in it (called in the reading thread: nothing here may wait for an answer)

    def event(self, name, p):
        if name == "browsingContext.contextCreated" and p.get("parent") is None:
            with self.lock:
                if p.get("userContext") == "default":
                    self.tabs[p["context"]] = p.get("originalOpener")
        elif name == "browsingContext.contextDestroyed":
            with self.lock:
                self.tabs.pop(p["context"], None)
                if p["context"] in self.read:
                    self.read.remove(p["context"])
        elif name == "browsingContext.downloadWillBegin":
            if q := self.watched.get(p["context"]):
                q.put({"type": "error", "message": "ABORTED"})
            else:
                self.downloads.append({"id": p.get("navigation"), "name": p.get("suggestedFilename") or "a file",
                                       "status": "", "path": ""})
        elif name == "browsingContext.downloadEnd":
            for d in self.downloads:
                if d["id"] == p.get("navigation") and not d["status"]:
                    d.update(status=p.get("status") or "", path=p.get("filepath") or "")
        elif name == "network.beforeRequestSent" and p.get("isBlocked"):
            q = self.watched.get(p.get("context")) if p.get("navigation") else None
            if q:
                q.put(p)
            else:
                self.pass_on(p)

    def pass_on(self, p):
        try:
            self.link.start("network.continueRequest", request=p["request"]["request"])
        except Closed:
            pass

    # tabs

    def new_tab(self, reading=False):
        with self.moving:
            t = self.link.ask("browsingContext.create", type="tab", background=True,
                              **({"userContext": self.reading} if reading else {}))["context"]
        with self.lock:
            if reading:
                self.read.append(t)
                self.busy.add(t)
                old = [x for x in self.read if x not in self.busy][:max(0, len(self.read) - KEEP)]
            else:
                self.tabs.setdefault(t, None)
                old = []
        self.show(t)
        for x in old:
            self.close_tab(x)
        return t

    def close_tab(self, tab):
        try:
            with self.moving:
                self.link.ask("browsingContext.close", context=tab)
        except Refused:
            pass                           # the person was faster

    def show(self, tab):
        """Makes it the tab in front. The window stays where it is: the person may be doing something else."""
        mcbrowser.tell(self.program.door, f"tab {tab}")

    def js(self, tab, code):
        r = self.link.ask("script.evaluate", expression=code, awaitPromise=False, userActivation=True,
                          target={"context": tab, "sandbox": "mcos"})   # (the page can't see into that)
        if r["type"] == "exception":
            raise RuntimeError(r["exceptionDetails"].get("text") or "the page didn't answer")
        return r["result"].get("value")

    def close(self):
        """Closes it, but keeps the sign-ins: those that would end with the browser are kept with its
        open tabs, so one empty tab stays for next time."""
        try:
            tabs = [t["context"] for t in self.link.ask("browsingContext.getTree", wait=5, maxDepth=0)["contexts"]]
            self.link.ask("browsingContext.create", wait=5, type="tab", background=True)
            for t in tabs:
                self.link.ask("browsingContext.close", wait=5, context=t)
            self.link.ask("browser.close", wait=5)
        except (RuntimeError, TimeoutError):
            if self.program.alive():
                self.program.p.terminate()
        self.program.stop()


_window, _opening = None, threading.Lock()


def window(status=lambda text: None, cancelled=lambda: False):
    """The browser; opens it if it isn't open."""
    global _window
    while not _opening.acquire(timeout=0.3):
        if cancelled():
            raise mcbrowser.Stopped()
    try:
        if _window and not _window.alive():
            old, _window = _window, None
            old.program.stop(3)
        if _window is None:
            _window = Window(status, cancelled)
        return _window
    finally:
        _opening.release()


def show(status=lambda text: None):
    """The person wants to see it: on the screen and in front, also when it wasn't open yet."""
    if not mcbrowser.show():
        window(status)
        mcbrowser.show()


@atexit.register
def close():
    global _window
    with _opening:
        w, _window = _window, None
        if w:
            w.close()


def downloads():
    """The person's folder for downloads."""
    if not osdep.LINUX:
        return os.path.join(os.path.expanduser("~"), "Downloads")
    try:
        out = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    home = os.path.expanduser("~")
    return out if os.path.isabs(out) and out.rstrip("/") != home else os.path.join(home, "Downloads")


def _plain(error):
    """Firefox's error codes in words an AI can pass on."""
    text = str(error)
    for code, said in (("System access", "no website is open yet. Use browser_open"),
                       ("UNKNOWN_HOST", "there's no website with that address"),
                       ("OFFLINE", "there's no internet"), ("NET_TIMEOUT", "the website didn't answer"),
                       ("CONNECTION_REFUSED", "the website didn't answer"),
                       ("BLOCKED", "the browser blocks that address"), ("ABORTED", "it's a download, not a page"),
                       ("SEC_ERROR", "the website isn't secure"), ("SSL_ERROR", "the website isn't secure")):
        if code in text:
            return said
    return text.split("\n")[0][:200]


# --- searching and reading -----------------------------------------------------------------------------

def fetch(url, timeout=30, data=None, allow=lambda url: True):
    """(kind, page) of an address, for web.py. Every address it's sent on to is asked about first."""
    if data:                               # (the search engines take their words either way)
        url += "?" + (data.decode() if isinstance(data, bytes) else data)
    w = window()
    tab, q = w.new_tab(reading=True), queue.Queue()
    w.watched[tab] = q
    stop = None
    try:
        catch = w.link.ask("network.addIntercept", phases=["beforeRequestSent"], contexts=[tab])["intercept"]
        try:
            end, why, trouble = time.monotonic() + timeout, "", None
            w.link.start("browsingContext.navigate", q, context=tab, url=url, wait="complete")
            loaded, settle = 0, None       # when the page counts as finished
            while True:
                left = (settle or end) - time.monotonic()
                try:
                    m = q.get(timeout=max(0.01, left))
                except queue.Empty:
                    if settle and settle < end and w.js(tab, EMPTY_JS) and \
                            time.monotonic() - loaded < 3:
                        settle = time.monotonic() + 0.4      # still empty: its scripts fill it in later
                        continue
                    break
                if m is None:
                    raise Closed()
                if "request" in m:                    # it wants to go to an address
                    to = m["request"]["url"]
                    if to.partition("#")[0] != url.partition("#")[0] and not to.startswith(("about:", "data:", "blob:")):
                        why = ("it sends you on to Wikipedia. " + knowledge.NOT_ONLINE) if knowledge.is_wikipedia(to) \
                            else "" if allow(to) else f"it sends you on to {to}, which isn't allowed"
                    if why:
                        stop = why
                        w.link.start("network.failRequest", request=m["request"]["request"])
                        break
                    w.pass_on(m)
                    if settle:
                        settle = min(end, time.monotonic() + 3)
                    continue
                if m.get("type") == "error":
                    trouble = m
                loaded = time.monotonic()
                settle = min(end, loaded + 0.3)
                if trouble:
                    break
        finally:
            w.watched.pop(tab, None)
            while not q.empty():           # nothing may stay stuck
                m = q.get()
                if m and "request" in m:
                    w.pass_on(m)
            w.link.start("network.removeIntercept", intercept=catch)
        if stop:
            raise OSError(stop)
        if trouble:
            raise OSError("the page didn't load: " + _plain(trouble.get("message")))
        page = w.js(tab, PAGE_JS)
        if not page:
            raise OSError("the page couldn't be read")
        page = json.loads(page)
        return page["kind"], page["body"]
    except Refused as e:
        raise OSError("the page was closed" if e.kind == "no such frame" else _plain(e)) from e
    except (RuntimeError, TimeoutError) as e:
        raise OSError(str(e)) from e
    finally:
        with w.lock:
            w.busy.discard(tab)


EMPTY_JS = "document.scripts.length > 0 && (!document.body || document.body.innerText.trim().length < 200)"
PAGE_JS = """JSON.stringify((function() { var k = document.contentType, h = /html/.test(k);
  return {kind: k, body: (h ? document.documentElement.outerHTML :
    (document.body || document.documentElement).textContent).slice(0, %d)}; })())""" % MOST


# --- sites that need clicking ----------------------------------------------------------------------------

class Browser:
    """What the assistant uses, from its own thread."""

    def __init__(self):
        self.tab = self.window = None
        self.before = []              # the tabs it went on from

    def _here(self, new=False):
        """(window, tab). A page that opened in a new tab comes first; when that's closed, the one it
        came from."""
        w = window()
        if w is not self.window:
            self.window, self.tab, self.before = w, None, []
        with w.lock:
            tabs = dict(w.tabs)
        if self.tab not in tabs:
            while self.before and self.before[-1] not in tabs:
                self.before.pop()
            self.tab = self.before.pop() if self.before else self._website(w, tabs)
        if self.tab is None:
            if not new:
                raise RuntimeError("no website is open yet. Use browser_open")
            self.tab = w.new_tab()
        return w, self.tab

    @staticmethod
    def _website(w, tabs):
        """The newest open website: add-ons open tabs of their own too."""
        open_ = [t for t in w.link.ask("browsingContext.getTree", maxDepth=0)["contexts"] if t["context"] in tabs]
        sites = [t["context"] for t in open_ if t["url"].startswith("http")]
        return (sites or [t["context"] for t in open_ if t["url"].startswith("about:")] or [None])[-1]

    def _js(self, code):
        w, tab = self._here()
        try:
            return w.js(tab, code)
        except Refused as e:
            raise RuntimeError("the page was closed" if e.kind == "no such frame" else _plain(e)) from e

    def open(self, url):
        w, tab = self._here(new=True)
        w.show(tab)
        try:
            m = w.link.start("browsingContext.navigate", context=tab, url=url, wait="complete").get(timeout=20)
            w.link.result(m)
        except queue.Empty:
            pass                           # what's there by now can be read
        except Refused as e:
            raise RuntimeError("the page didn't load: " + _plain(e)) from e
        self._settle(0.3)

    def _settle(self, least=0.6, most=20, had=None):
        """Waits until the page stopped loading, or something began to download (had: how many did before)."""
        time.sleep(least)
        w, _ = self._here()
        end, had = time.monotonic() + most, len(w.downloads) if had is None else had
        leave = time.monotonic() + LEAVING
        while time.monotonic() < end:
            try:
                state = self._js(READY_JS)
                if state == "ready" or len(w.downloads) > had or state == "leaving" and time.monotonic() > leave:      # (a download doesn't leave)
                    break
            except (Closed, TimeoutError):
                raise
            except RuntimeError:
                pass                       # between two pages
            time.sleep(0.2)
        time.sleep(0.3)

    def read(self, keep=False):
        """{"title", "url", "text", "items"}. keep: with the numbers of the last reading."""
        raw = self._js(READ_JS % json.dumps(bool(keep)))
        if not raw:
            raise RuntimeError("the page couldn't be read")
        page = json.loads(raw)
        if not re.match(r"https?:", page["url"]):
            page["text"] = page["text"] or "No website is open yet. Use browser_open."
        return page

    def _follow(self, before):
        """Goes along when a click opened a new tab."""
        w = self.window
        with w.lock:
            new = [t for t, opener in w.tabs.items() if opener == self.tab and t not in before]
        if new:
            self.before.append(self.tab)
            self.tab = new[-1]
            self._settle(0.2)

    def _do(self, code, least, problem):
        w, tab = self._here()
        w.show(tab)
        with w.lock:
            before, had = set(w.tabs), len(w.downloads)
        self._js(LEAVES_JS)
        if not self._js(code):
            raise RuntimeError(problem)
        self._settle(least, had=had)
        self._follow(before)

    def click(self, n):
        """What began to download because of it: [{"name", "status", "path"}]."""
        w, _ = self._here()
        had = len(w.downloads)
        self._do(CLICK_JS % int(n), 0.6, "that's gone from the page; read it again")
        new = w.downloads[had:]
        end = time.monotonic() + 3         # (a small one is done by then)
        while any(not d["status"] for d in new) and time.monotonic() < end:
            time.sleep(0.1)
        return new

    def type(self, n, text, send):
        self._do(TYPE_JS % (int(n), json.dumps(text), json.dumps(bool(send))), 0.6 if send else 0.2,
                 "that couldn't be filled in; read the page again")
