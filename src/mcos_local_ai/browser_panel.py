# SPDX-License-Identifier: GPL-3.0-or-later
"""The browser beside the chat. The person sees everything the AI does in it and can click and
type in it too, for example to sign in. The AI works with the page's text and its numbered
links, buttons and boxes, so any AI can use it, also ones that can't see pictures."""

import json
import re
import time

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout, QWidget

from . import computer_page
from .computer_page import _Gui

if computer_page.QWebEngineView is not None:
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
    from PyQt6.QtWebEngineWidgets import QWebEngineView

    # the page's own scripts can't see or change what runs here
    WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value

    class Page(QWebEnginePage):
        def createWindow(self, kind):
            return self                # "open in a new tab" stays in this one

        def acceptNavigationRequest(self, url, kind, main):
            return url.scheme() in ("http", "https", "about", "data", "blob")

AVAILABLE = computer_page.QWebEngineView is not None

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

CLICK_JS = """(function() { var e = window.__mcos && window.__mcos.get(%d);
  if (!e || !e.isConnected) return false; e.scrollIntoView({block: 'center'}); e.focus();
  e.click(); return true; })()"""

TYPE_JS = r"""(function(id, text, send) {
  var e = window.__mcos && window.__mcos.get(id); if (!e || !e.isConnected) return false;
  e.scrollIntoView({block: 'center'}); e.focus();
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


class Panel(QWidget):
    """What the person sees: address bar and page."""

    def __init__(self, on_close):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("browserbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 8, 8, 8)
        self.view = QWebEngineView()
        self.view.setPage(Page(computer_page.shared_profile(), self.view))
        for text, tip, slot in (("‹", "Back", self.view.back), ("›", "Forward", self.view.forward),
                                ("⟳", "Load again", self.view.reload)):
            row.addWidget(self._button(text, tip, slot))
        self.address = QLineEdit()
        self.address.setPlaceholderText("Type a website and press Enter")
        self.address.returnPressed.connect(self._go)
        row.addWidget(self.address, 1)
        row.addWidget(self._button("✕", "Close the browser", on_close))
        lay.addWidget(bar)
        lay.addWidget(self.view, 1)
        self.view.setMinimumWidth(320)
        self.view.urlChanged.connect(lambda u: self.address.setText(u.toString()))

    @staticmethod
    def _button(text, tip, slot):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda: slot())
        return b

    def _go(self):
        u = self.address.text().strip()
        if "://" not in u:
            u = "https://" + u if "." in u and " " not in u else \
                computer_page.HOME + "?q=" + bytes(QUrl.toPercentEncoding(u)).decode()
        self.view.load(QUrl(u))


class Browser:
    """What the assistant uses, from its own thread. show() -> Panel makes it visible."""

    def __init__(self, show):
        self.gui, self._show, self.panel = _Gui(), show, None

    def _view(self):
        self.panel = self.gui.run(self._show)
        return self.panel.view

    def _js(self, code):
        view = self._view()
        return self.gui.run(lambda cb: view.page().runJavaScript(code, WORLD, cb), wait_js=True)

    def open(self, url):
        view = self._view()
        self.gui.run(lambda: view.load(QUrl(url)))
        self._settle()

    def _settle(self, least=0.6, most=20):
        """Waits until the page stopped loading."""
        time.sleep(least)
        view, end = self._view(), time.monotonic() + most
        while time.monotonic() < end and self.gui.run(view.page().isLoading):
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

    def click(self, n):
        if not self._js(CLICK_JS % int(n)):
            raise RuntimeError("that's gone from the page; read it again")
        self._settle()

    def type(self, n, text, send):
        if not self._js(TYPE_JS % (int(n), json.dumps(text), json.dumps(bool(send)))):
            raise RuntimeError("that couldn't be filled in; read the page again")
        self._settle(least=0.6 if send else 0.2)
