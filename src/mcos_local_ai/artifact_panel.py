# SPDX-License-Identifier: GPL-3.0-or-later
"""Shows what the assistant made (artifacts.py) beside the chat. Apps and diagrams run in a browser of
their own that only ever loads the app itself: no internet, no other app's data, no camera. So an app
can't send away what's typed into it. What it keeps (localStorage) stays on this computer."""

import json
import os
import re
import time

from PyQt6.QtCore import QBuffer, QEvent, QIODevice
from PyQt6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QMenu, QMessageBox, QStackedWidget, QToolButton,
                             QVBoxLayout, QWidget)

from . import artifacts, computer_page, office, paths
from .widgets import NAME, Page, clear, lab, later, open_link, tool

AVAILABLE = computer_page.QWebEngineView is not None
SCHEME = b"mcos-artifact"
RULES = ("default-src 'self' data: blob: 'unsafe-inline' 'unsafe-eval'; connect-src 'self' data: blob:; "
         "form-action 'none'; base-uri 'none'")
# (a call could carry data out past those rules)
QUIET_JS = "for (const n of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'WebTransport']) " \
           "Object.defineProperty(window, n, {value: undefined});"

DIAGRAM = """<!DOCTYPE html><meta charset="utf-8"><style>body {{ margin: 24px; background: {bg}; }}
#d {{ display: flex; justify-content: center; }} #d svg {{ max-width: 100%; height: auto; }}</style>
<div id="d"></div><script src="/lib/mermaid.js"></script><script>
mermaid.initialize({{startOnLoad: false, theme: "{theme}", securityLevel: "strict"}});
mermaid.render("m", {text}).then(function(r) {{ document.getElementById("d").innerHTML = r.svg; }},
  function(e) {{ console.error("The diagram is wrong: " + (e && e.message || e));
    document.getElementById("d").textContent = "This diagram has a mistake in it."; }});
</script>"""


def _dark():
    from . import ui
    return ui.is_dark()


def page_of(a, text):
    """The web page that shows it."""
    if a["kind"] == "diagram":
        c = ("#1c221e", "dark") if _dark() else ("#ffffff", "default")
        # (</ would end the script)
        return DIAGRAM.format(bg=c[0], theme=c[1], text=json.dumps(text).replace("</", "<\\/"))
    return text


def alone(a, text):
    """The same as one file that works anywhere, with the libraries inside."""
    def inside(m):
        with open(os.path.join(paths.bundled("lib"), m.group(1)), encoding="utf-8") as f:
            return "<script>" + f.read().replace("</script", "<\\/script") + "</script>"
    return re.sub(r"<script\b[^>]*src=[\"']/lib/(chart\.js|mermaid\.js)[\"'][^>]*>\s*</script>", inside, page_of(a, text))


if AVAILABLE:
    from PyQt6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings,
                                       QWebEngineUrlRequestInterceptor, QWebEngineUrlRequestJob, QWebEngineUrlScheme,
                                       QWebEngineUrlSchemeHandler)
    from PyQt6.QtWebEngineWidgets import QWebEngineView

    # has to happen before the app starts
    if not QWebEngineUrlScheme.schemeByName(SCHEME).name():
        _s = QWebEngineUrlScheme(SCHEME)
        _s.setSyntax(QWebEngineUrlScheme.Syntax.Host)
        _s.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled)
        QWebEngineUrlScheme.registerScheme(_s)

    class Files(QWebEngineUrlSchemeHandler):
        """mcos-artifact://ID/?v=2 is version 2 of it, and /lib/ has the libraries."""

        def requestStarted(self, job):
            url, body, kind = job.requestUrl(), None, b"text/html"
            try:
                if url.path().startswith("/lib/"):
                    name = os.path.basename(url.path())
                    if name in ("chart.js", "mermaid.js"):
                        with open(os.path.join(paths.bundled("lib"), name), "rb") as f:
                            body, kind = f.read(), b"text/javascript"
                elif url.path() in ("", "/"):
                    # (a host can't start with a digit and stay as it is everywhere, so there's an "a" before it)
                    a = artifacts.load(url.host()[1:])
                    v = re.search(r"\bv=(\d+)", url.query())
                    if a:
                        body = (f'<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="{RULES}">'
                                + re.sub(r"\A\s*<!doctype[^>]*>", "", page_of(
                                    a, artifacts.read(a, v and v.group(1))), flags=re.I)).encode()
            except (OSError, ValueError):
                pass
            if body is None:
                return job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            buf = QBuffer(job)
            buf.setData(body)
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            job.reply(kind + b";charset=utf-8", buf)

    class Wall(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url, first = info.requestUrl(), info.firstPartyUrl()
            ok = url.scheme() in ("data", "blob") or url.scheme().encode() == SCHEME and \
                url.host() in (first.host(), "") or url.scheme().encode() == SCHEME and not first.host()
            info.block(not ok)

    class Out(QWebEnginePage):
        """A link that wants a new window: it isn't loaded here, the person is asked."""

        def __init__(self, page):
            super().__init__(page.profile(), page)
            self.first = page

        def acceptNavigationRequest(self, url, kind, main):
            self.first.outside(url)
            later(0, self.first, self.deleteLater)
            return False

    class View(QWebEnginePage):
        def __init__(self, profile, parent, said):
            super().__init__(profile, parent)
            self.said, self.used = said, 0
            parent.loadFinished.connect(self.watch)

        def watch(self, ok=True):
            if w := self.parent().focusProxy():
                w.removeEventFilter(self)
                w.installEventFilter(self)

        def eventFilter(self, w, e):
            if e.type() in (QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress):
                self.used = time.monotonic()
            return False

        def createWindow(self, kind):
            return Out(self)

        def outside(self, url):
            # (only right after a click: an app can't keep asking by itself)
            if url.scheme() in ("http", "https", "mailto") and time.monotonic() - self.used < 2:
                self.used = 0
                later(0, self, lambda: QMessageBox.question(
                    self.parent(), NAME, f"Open this link in your browser?\n\n{url.toString()[:500]}")
                    == QMessageBox.StandardButton.Yes and open_link(url.toString()))

        def acceptNavigationRequest(self, url, kind, main):
            if url.scheme().encode() == SCHEME or url.scheme() in ("about", "data", "blob") and not main:
                return True
            if kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                self.outside(url)
            return False

        def javaScriptConsoleMessage(self, level, text, line, source):
            if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                self.said(f"{text[:300]} (line {line})")

    _kept = {}

    def profile():
        if not _kept:
            where = os.path.join(paths.root(), "artifact-data")
            os.makedirs(where, mode=0o700, exist_ok=True)
            p = QWebEngineProfile("mcos-artifacts", QApplication.instance())
            p.setPersistentStoragePath(where)
            p.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
            _kept.update(profile=p, files=Files(p), wall=Wall(p))
            p.installUrlSchemeHandler(SCHEME, _kept["files"])
            p.setUrlRequestInterceptor(_kept["wall"])
            s = QWebEngineScript()
            s.setSourceCode(QUIET_JS)
            s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld.value)
            s.setRunsOnSubFrames(True)
            p.scripts().insert(s)
            p.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
            p.downloadRequested.connect(download)
        return _kept["profile"]

    def download(d):
        """An app that offers a file, like a spreadsheet it made."""
        path, _ = QFileDialog.getSaveFileName(None, "Save", os.path.join(os.path.expanduser("~"), d.downloadFileName()))
        if path:
            d.setDownloadDirectory(os.path.dirname(path))
            d.setDownloadFileName(os.path.basename(path))
            d.accept()


class Panel(QWidget):
    def __init__(self, on_close):
        super().__init__()
        self.a, self.version, self.code = None, 0, False
        self.errors, self.ready = {}, {}          # id: [errors] and when its page was done
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("browserbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(2)
        self.title = tool("", None, "small", "What was made in this chat")
        self.title.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.list = QMenu(self.title)
        self.list.aboutToShow.connect(self.fill)
        self.title.setMenu(self.list)
        row.addWidget(self.title)
        row.addStretch(1)
        self.older = tool("‹", lambda: self.show_version(self.version - 1), "small", "The version before")
        self.which = lab("", "soft", False)
        self.newer = tool("›", lambda: self.show_version(self.version + 1), "small", "The next version")
        self.look = tool("", self.flip, "small")
        for w in (self.older, self.which, self.newer, self.look, tool("Save as", self.save, "small"),
                  tool("✕", on_close, "small", "Close")):
            row.addWidget(w)
        lay.addWidget(bar)
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(320)
        lay.addWidget(self.stack, 1)
        self.text = Page()
        self.stack.addWidget(self.text)
        self.view = None

    def web(self):
        if self.view is None:
            self.view = QWebEngineView()
            page = View(profile(), self.view, lambda t: self.errors.setdefault(self.a["id"], []).append(t))
            self.view.setPage(page)
            self.view.loadFinished.connect(lambda ok: self.a and self.ready.update({self.a["id"]: time.monotonic()}))
            self.stack.addWidget(self.view)
        return self.view

    def show_one(self, aid):
        a = artifacts.load(aid)
        if a is None:
            return False
        self.a, self.code = a, False
        self.show_version(a["versions"])
        return True

    def show_version(self, n):
        a = self.a
        self.version = min(a["versions"], max(1, n))
        runs = a["kind"] in ("app", "diagram")
        self.title.setText(a["title"][:40] + ("…" if len(a["title"]) > 40 else "") + " ▾")
        for w in (self.older, self.which, self.newer):
            w.setVisible(a["versions"] > 1)
        self.older.setEnabled(self.version > 1)
        self.newer.setEnabled(self.version < a["versions"])
        self.which.setText(f"{self.version} of {a['versions']}")
        self.look.setVisible(a["kind"] != "code")
        self.look.setText("Show it" if self.code else "Text" if a["kind"] == "document" else "Code")
        self.errors[a["id"]] = []
        self.ready.pop(a["id"], None)
        text = artifacts.read(a, self.version)
        if runs and not self.code and AVAILABLE:
            from PyQt6.QtCore import QUrl
            view = self.web()
            view.load(QUrl(f"{SCHEME.decode()}://a{a['id']}/?v={self.version}"))
            self.stack.setCurrentWidget(view)
            return
        from . import ui
        clear(self.text.lay)
        if runs and not AVAILABLE:
            self.text.lay.addWidget(lab("To run it here, this computer needs PyQt6-WebEngine. You can save it and open it "
                                        "in your browser.", "soft"))
        if a["kind"] == "document" and not self.code:
            self.text.lay.addWidget(ui.Answer(text))
        else:
            w = ui.Code({"app": "HTML", "diagram": "Mermaid", "document": "Markdown"}.get(a["kind"], "Code"))
            w.show_text(text)
            self.text.lay.addWidget(w)
        self.text.lay.addStretch(1)
        self.text.verticalScrollBar().setValue(0)
        self.stack.setCurrentWidget(self.text)

    def flip(self):
        self.code = not self.code
        self.show_version(self.version)

    def fill(self):
        self.list.clear()
        for a in artifacts.every(self.a.get("chat")) or [self.a]:
            act = self.list.addAction(a["title"], lambda aid=a["id"]: self.show_one(aid))
            act.setCheckable(True)
            act.setChecked(a["id"] == self.a["id"])

    def faults(self, aid, most=6):
        """The errors of one that was just opened. Called from the AI's thread, so it can wait."""
        end = time.monotonic() + most
        while time.monotonic() < end:
            done = self.ready.get(aid)
            if done and time.monotonic() - done > 0.6:
                break
            time.sleep(0.1)
        return list(dict.fromkeys(self.errors.get(aid) or []))

    def save(self):
        a, text = self.a, artifacts.read(self.a, self.version)
        kinds = {"app": "Web page (*.html)", "diagram": "Picture (*.svg);;Web page (*.html);;Mermaid (*.mmd)",
                 "document": "Word (*.docx);;PDF (*.pdf);;Markdown (*.md)", "code": "Any file (*)"}[a["kind"]]
        name = re.sub(r"[/\\:*?\"<>|]+", " ", a["title"]).strip()
        path, kind = QFileDialog.getSaveFileName(self, "Save as", os.path.join(os.path.expanduser("~"), name), kinds)
        if not path:
            return
        ending = re.search(r"\*(\.\w+)", kind or "")
        if ending and not os.path.splitext(path)[1]:
            path += ending.group(1)
        if path.endswith(".svg") and self.view:
            return self.view.page().runJavaScript(
                "(document.querySelector('#d svg') || {}).outerHTML || ''", lambda svg: self.write(path, svg))
        if path.endswith(office.KINDS):
            return self.write(path, text, office.make)
        self.write(path, alone(a, text) if path.endswith((".html", ".htm")) else text)

    def write(self, path, text, how=None):
        from .assistant import save_text
        try:
            (how or save_text)(path, text)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, NAME, f"This couldn't be saved: {e}")
