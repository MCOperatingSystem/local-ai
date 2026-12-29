# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser extension in the real MC-Browser, with the program it talks to from the packages: a chat goes to Claude's
page (which isn't loaded: only its address is checked), and selected text comes back. Needs a screen
and the files in place: sudo packaging/install.sh / 9.9.9; xvfb-run python3 tests/e2e_extension.py"""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

HOME = tempfile.mkdtemp()
APP = os.environ.get("MCBROWSER")         # its folder; without it the newest one is downloaded
os.environ.update(HOME=HOME, MCOS_LOCAL_AI_HOME=os.path.join(HOME, "own"), MOZ_REMOTE_ALLOW_SYSTEM_ACCESS="1")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from mcos_local_ai import chats, claude_link, mcbrowser, own_browser  # noqa: E402

ID = "ai-link@mcos.org"
XPI = os.path.join(HOME, "mcos-ai-link.xpi")


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>Page</title><p>First line</p><p>Second line</p>")

    def log_message(self, *a):
        pass


def until(what, fn, most=20):
    end = time.monotonic() + most
    while time.monotonic() < end:
        if got := fn():
            return got
        time.sleep(0.1)
    raise AssertionError(f"timed out: {what}")


chat = chats.new("rules")
chat.update(title="Snake game", messages=[{"role": "user", "text": "Make a snake game"}])
chats.save(chat)
subprocess.run([os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "extension", "build.sh"), XPI, "9.9.9"], check=True)
site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
threading.Thread(target=site.serve_forever, daemon=True).start()


def window():                             # MCOS AI's window counts as open, so none is started
    while True:
        claude_link.window_is_open()
        time.sleep(1)


threading.Thread(target=window, daemon=True).start()
profile = os.path.join(HOME, "profile")
os.mkdir(profile)
with open(os.path.join(profile, "user.js"), "w") as f:
    for name in ("browser.shell.checkDefaultBrowser", "browser.aboutwelcome.enabled", "xpinstall.signatures.required"):     # (it's signed only for a release)
        f.write(f'user_pref("{name}", false);\n')
browser = subprocess.Popen([os.path.join(APP or mcbrowser.get(), "mcbrowser"), "--new-instance", "--profile", profile,
                            "--remote-debugging-port", "0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    said = os.path.join(profile, "WebDriverBiDiServer.json")
    until("the browser starts", lambda: os.path.exists(said) and os.path.getsize(said), 60)
    with open(said) as f:
        link = own_browser.Link(json.load(f)["ws_port"], lambda *a: None)

    def ask(method, /, **params):
        return link.result(link.start(method, **params).get(timeout=30))

    def chrome(js):
        r = ask("script.evaluate", expression=js, target={"context": top}, awaitPromise=True)
        assert r["type"] == "success", r
        return r["result"].get("value")
    ask("session.new", capabilities={})
    ask("webExtension.install", extensionData={"type": "archivePath", "path": XPI}, **{"moz:permanent": True})
    tab = until("a tab", lambda: ask("browsingContext.getTree")["contexts"])[0]["context"]
    ask("browsingContext.navigate", context=tab, url=f"http://127.0.0.1:{site.server_port}/", wait="complete")
    top = ask("browsingContext.getTree", **{"moz:scope": "chrome"})["contexts"][0]["context"]
    ask("script.evaluate", expression="getSelection().selectAllChildren(document.body)", target={"context": tab}, awaitPromise=False)

    # back: right-click on selected text
    ask("input.performActions", context=tab, actions=[{"type": "pointer", "id": "mouse", "actions": [
        {"type": "pointerMove", "x": 40, "y": 25}, {"type": "pointerDown", "button": 2}, {"type": "pointerUp", "button": 2}]}])
    item = "[...document.getElementById('contentAreaContextMenu').children].find(e => /Send to MCOS AI/.test(e.label))"
    until("the menu", lambda: chrome(f"document.getElementById('contentAreaContextMenu').state == 'open' && !!{item}"))
    chrome(f"document.getElementById('contentAreaContextMenu').activateItem({item})")
    (_, got), = until("the text comes back", claude_link.waiting)
    assert got == {"text": "First line\n\nSecond line", "chat": "", "source": "127.0.0.1"}, got
    print("selected text came back")

    # there: its button in the toolbar
    chrome("""(async () => {
      const {ExtensionParent} = ChromeUtils.importESModule("resource://gre/modules/ExtensionParent.sys.mjs");
      const ext = WebExtensionPolicy.getByID("%s").extension;
      await ExtensionParent.apiManager.global.browserActionFor(ext).openPopup(window, true); })()""" % ID)
    time.sleep(2)
    fill = """const d = content.document, c = d.getElementById("chat");
      if (![...c.options].some(o => o.text == "Snake game")) throw new Error("the chat isn't in the list");
      c.selectedIndex = 1; d.getElementById("task").value = "Make it 3D"; d.getElementById("web").click();"""
    chrome("document.querySelector('.webextension-popup-browser').messageManager.loadFrameScript(%s, false)"
           % json.dumps("data:," + urllib.parse.quote(fill)))
    url = until("Claude's page", lambda: chrome(
        "(gBrowser.tabs.length > 1 && (gBrowser.selectedBrowser.currentURI.spec.startsWith('https://claude.ai') ? "
        "gBrowser.selectedBrowser.currentURI.spec : gBrowser.userTypedValue)) || ''"))
    u = urllib.parse.urlparse(url)
    prompt = urllib.parse.parse_qs(u.query)["prompt"][0]
    assert (u.netloc, u.path) == ("claude.ai", "/code") and "Make a snake game" in prompt and prompt.endswith("Make it 3D"), url
    print("the chat went to Claude's page, filled in")
finally:
    if len(sys.argv) > 1:
        subprocess.run(["import", "-window", "root", sys.argv[1]])
    browser.terminate()
    browser.wait(20)
