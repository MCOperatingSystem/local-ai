# SPDX-License-Identifier: GPL-3.0-or-later
"""The AI's browser for real: the newest MC-Browser (downloaded, or the installed one) on a small
website of our own. Needs a screen: xvfb-run python3 tests/e2e_browser.py [FOLDER FOR A PICTURE]"""

import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import assistant, mcbrowser, own_browser, web  # noqa: E402

TOR = os.path.join(tempfile.mkdtemp(), "tor")
with open(TOR, "w") as f:
    f.write(f"#!/bin/sh\ntouch {TOR}.ran\n")
os.chmod(TOR, 0o755)
os.environ["PATH"] = os.path.dirname(TOR) + ":" + os.environ["PATH"]
seen = []


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, q = self.path.partition("?")
        cookie = self.headers.get("Cookie") or ""
        seen.append((path, cookie))
        kind, head, body = "text/html; charset=utf-8", {}, ""
        if path == "/":
            head["Set-Cookie"] = "signed=yes"          # ends with the browser, unless it's kept
            body = ("<title>Library</title><h1>The library</h1><form action=/find><label>Search "
                    "<input name=q></label></form><a href=/new target=_blank>New books</a>"
                    "<a href=/later onclick='setTimeout(()=>location=\"/later\",100);return false'>Later</a>")
        elif path == "/find":
            time.sleep(3)                               # (the old page is still there until then)
            body = f"<title>Found</title>You looked for {urllib.parse.parse_qs(q)['q'][0]}. We have it."
        elif path == "/new":
            body = "<title>New</title>Three new books. <a href=/>Back</a>"
        elif path == "/late":
            body = ("<title>Late</title><div id=x></div><script>setTimeout(()=>x.textContent="
                    "'Filled in by a script',900)</script>")
        elif path == "/on":
            self.send_response(302)
            self.send_header("Location", "/router")
            return self.end_headers()
        elif path == "/hop":
            body = "<script>location='/router'</script>"
        elif path == "/data":
            kind, body = "application/json", '{"books": 3}'
        elif path == "/file":
            kind, body = "application/zip", "PK"
        elif path == "/engine":
            body = "".join(f"<a href='https://books{i}.example/'>Book shop {i} for {q}</a>" for i in range(3))
        elif path == "/get":
            body = "<title>Get</title><a href=/file.zip>Get it</a> <a href='#'>Nothing</a>"
        elif path == "/file.zip":
            kind, body, head["Content-Disposition"] = "application/zip", "PK", "attachment"
        elif path == "/ask":
            body = "<title>Ask</title>hi<button onclick='alert(1)'>Ask me</button>"
        else:
            body = f"<title>{path}</title>page {path} cookie: {cookie}"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        for k, v in head.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
AT = f"http://127.0.0.1:{srv.server_port}"


def fails(fn, text):
    print(round(time.monotonic() - t, 1), "s:", text, flush=True)
    try:
        out = fn()
    except (OSError, RuntimeError) as e:
        assert text in str(e), e
        return
    raise AssertionError(f"it worked: {out!r}")


def number(page, text):
    return next(i["n"] for i in page["items"] if text in i["text"])


t = time.monotonic()
said = []
app = mcbrowser.get(said.append)
print("got it in", round(time.monotonic() - t, 1), "s:", sorted({s.split(" (")[0] for s in said}))
assert mcbrowser.get() == app


def on_screen():
    """Whether its window can be seen (X11)."""
    tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, check=True).stdout
    ids = [line.split()[0] for line in tree.splitlines() if '("Navigator"' in line]
    return any("IsViewable" in subprocess.run(["xwininfo", "-id", i], capture_output=True, text=True).stdout for i in ids)


def close_window():
    """What the X in its corner does."""
    from Xlib import display, protocol
    d = display.Display()
    tree = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, check=True).stdout
    w = d.create_resource_object("window", int(next(x.split()[0] for x in tree.splitlines() if '("Navigator"' in x), 16))
    w.send_event(protocol.event.ClientMessage(window=w, client_type=d.intern_atom("WM_PROTOCOLS"), data=(
        32, [d.intern_atom("WM_DELETE_WINDOW"), 0, 0, 0, 0])))
    d.sync()


assert not mcbrowser.is_open() and not mcbrowser.show()
t = time.monotonic()
b = own_browser.Browser()
b.open(AT + "/")
print("first page after", round(time.monotonic() - t, 1), "s")

# it stays off the screen until the person asks for it, and pages load all the same
assert not on_screen() and mcbrowser.is_open()
b._js("window.wrappedJSObject.n = 0; window.wrappedJSObject.eval('(function f() { n++; requestAnimationFrame(f) })()')")
time.sleep(3)
assert b._js("window.wrappedJSObject.n") > 2
own_browser.show()
time.sleep(0.5)
assert on_screen()
close_window()
time.sleep(0.5)
assert not on_screen() and b.read()["title"] == "Library"
b.open(AT + "/late")
own_browser.fetch(AT + "/who")
assert not on_screen()
own_browser.show()
b.open(AT + "/")

# clicking and typing
p = b.read()
assert p["title"] == "Library" and "The library" in p["text"], p
b.type(number(p, "Search"), "The Hobbit", True)
p = b.read()
assert "You looked for The Hobbit" in p["text"], p
b.open(AT + "/")
first = b.tab
b.click(number(b.read(), "New books"))
p = b.read()
assert p["title"] == "New" and b.tab != first, p      # it goes along into the new tab
w = own_browser.window()
extra = w.new_tab()                                   # like an add-on's welcome page
w.link.start("browsingContext.navigate", context=extra, url="about:license", wait="complete").get(timeout=20)
if len(sys.argv) > 1:
    time.sleep(1)
    subprocess.run(["import", "-window", "root", os.path.join(sys.argv[1], "browser.png")])
w.close_tab(b.tab)                                    # the person closes it
assert b.read()["title"] == "Library" and b.tab == first
b.click(number(b.read(), "Later"))
assert "page /later" in b.read()["text"]

# a click that downloads something says so, and one that does nothing too
goes = tempfile.mkdtemp()
own_browser.downloads = lambda: goes
w.link.ask("browser.setDownloadBehavior", userContexts=["default"],
           downloadBehavior={"type": "allowed", "destinationFolder": goes})
ai = assistant.Assistant(lambda r: "once", b)
b.open(AT + "/get")
p = b.read()
text = ai.run("browser_click", {"number": number(p, "Get it")})[0]
assert text.startswith("Downloaded: ") and "file.zip" in text and os.listdir(goes) == ["file.zip"], (text, os.listdir(goes))
b.open(AT + "/later")
b.open(AT + "/get")
text = ai.run("browser_click", {"number": number(b.read(), "Get it")})[0]
assert "Downloaded: " in text, text

# reading: in a tab of its own, without the sign-ins
web.through = own_browser.fetch
kind, body = web._get(AT + "/who")
assert "html" in kind and "page /who cookie: <" in body, body
assert ("/who", "") in seen
b.open(AT + "/who")
assert "signed=yes" in b.read()["text"]
assert "Filled in by a script" in web.page_text(web._get(AT + "/late")[1])[1]
assert web._get(AT + "/data") == ("application/json", '{"books": 3}')
fails(lambda: web._get(AT + "/file"), "download")
fails(lambda: web._get("http://127.0.0.1:9/"), "didn't")
seen.clear()
for path in ("/on", "/hop"):                          # it isn't sent on to where it may not go
    fails(lambda: web._get(AT + path, allow=lambda u: "router" not in u), "isn't allowed")
assert not [x for x in seen if x[0] == "/router"], seen
assert "page /router" in web._get(AT + "/on")[1]
web.ENGINES[:] = [(AT + "/engine", "q", True)]
assert [r[1] for r in web.search("old maps")] == [f"https://books{i}.example/" for i in range(3)]
out, jobs = {}, []
for i in range(12):                                   # research reads several at once
    jobs.append(threading.Thread(target=lambda i=i: out.update({i: web._get(f"{AT}/many{i}")[1]})))
    jobs[-1].start()
for j in jobs:
    j.join()
assert all(f"page /many{i} " in out[i] for i in range(12)), out
web._get(AT + "/one-more")
assert len(w.read) <= own_browser.KEEP, w.read

# a page that asks something doesn't hang it
b.open(AT + "/ask")
n = number(b.read(), "Ask me")
person = threading.Timer(1.5, lambda: w.link.ask("browsingContext.handleUserPrompt", context=b.tab, accept=True))
person.start()
b.click(n)
assert "hi" in b.read()["text"]

# nobody else can use it, and a second MCOS AI gets a window of its own
fails(lambda: own_browser.Link(w.program.port, lambda *a: None).ask("session.new", capabilities={}), "active sessions")
other = own_browser.Window(lambda s: None, lambda: False)
assert other.program.profile != w.program.profile
other.close()
assert not os.path.exists(TOR + ".ran")               # the port for that is for the person's own MC-Browser

# sign-ins outlast closing it, and it comes back when the person closed it
own_browser.close()
assert w.program.p.returncode == 0, w.program.p.returncode
assert not mcbrowser.is_open()
seen.clear()
b.open(AT + "/again")
assert "signed=yes" in b.read()["text"], b.read()
assert not on_screen()
w = own_browser.window()
assert len(w.tabs) == 1, w.tabs
w.program.p.kill()
w.program.p.wait()
time.sleep(0.5)
fails(b.read, "no website is open")
b.open(AT + "/after")
assert "page /after" in b.read()["text"]

# if MCOS AI crashes, its browser ends too
code = ("import sys,os; sys.path.insert(0, sys.argv[1]); from mcos_local_ai import own_browser as o; "
        "w = o.window(); print(w.program.p.pid, flush=True); os.kill(os.getpid(), 9)")
pid = int(subprocess.run([sys.executable, "-c", code, sys.path[0]], capture_output=True, text=True).stdout)
for _ in range(100):
    try:
        with open(f"/proc/{pid}/stat") as f:
            if f.read().split(") ")[1][0] == "Z":
                break
    except OSError:
        break
    time.sleep(0.1)
else:
    raise AssertionError("the browser is still there")
own_browser.close()
print(json.dumps({"ok": True}))
shutil.rmtree(os.environ["MCOS_LOCAL_AI_HOME"], ignore_errors=True)
