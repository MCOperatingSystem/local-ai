# SPDX-License-Identifier: GPL-3.0-or-later
"""Web access for every coding helper: search the web and read pages as plain text (docs,
error messages, package pages). Reading only: nothing is sent except the search words and the
page address, and no sign-ins are used. The pages load in the AI's browser (own_browser.py)."""

import html
import html.parser
import ipaddress
import re
import socket
import threading
import urllib.parse
import urllib.request

from . import knowledge

UA = "Mozilla/5.0 (X11; Linux x86_64) mcos-local-ai"
MAX_TEXT = 12000
# Search engines that need no account and don't track, tried in order.
ENGINES = [("https://html.duckduckgo.com/html/", "q", True),
           ("https://lite.duckduckgo.com/lite/", "q", True),
           ("https://www.mojeek.com/search", "q", False)]
# How pages are loaded: own_browser.fetch wherever there's a screen, so the person can see every one
# of them. Without a screen (None) they're read as plain text.
through = None
OWN = ("duckduckgo.com", "mojeek.com", "mojeek.co.uk")

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": ("Search the web (documentation, error messages, libraries, how-tos). "
                        "Returns titles, links and snippets."),
        "parameters": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "open_page",
        "description": ("Read a web page as plain text (from web_search results or any "
                        "http(s) link). Use page=2, 3… for long pages."),
        "parameters": {"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string"}, "page": {"type": "number"}}}}},
]
NAMES = {t["function"]["name"] for t in TOOLS}


class _Text(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre",
             "section", "article", "table", "ul", "ol", "dt", "dd", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.title, self._in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in ("td", "th"):
            self.out.append(" ")
        if tag == "a" and not self.skip:
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def is_private(url):
    """True for addresses on this computer or the home network (routers, NAS, local apps)."""
    host = (urllib.parse.urlparse(url).hostname or "").rstrip(".")
    if not host:
        return True
    try:
        found = {i[4][0].split("%")[0] for i in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal"))
    return any(not ipaddress.ip_address(a).is_global for a in found)


def page_text(markup):
    p = _Text()
    p.feed(markup)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return p.title.strip(), text


class _Guard(urllib.request.HTTPRedirectHandler):
    """Asks allow(address) before following a redirect."""

    def __init__(self, allow):
        self.allow = allow

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if knowledge.is_wikipedia(newurl):
            raise OSError("it sends you on to Wikipedia. " + knowledge.NOT_ONLINE)
        if not self.allow(newurl):
            raise OSError(f"it sends you on to {newurl}, which isn't allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, timeout=30, data=None, allow=lambda url: True):
    if knowledge.is_wikipedia(url):
        raise OSError(knowledge.NOT_ONLINE)
    if through:
        return through(url, timeout, data, allow)
    req = urllib.request.Request(url, data=data,
                                 headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.build_opener(_Guard(allow)).open(req, timeout=timeout) as r:
        kind = r.headers.get("Content-Type", "")
        data = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
    return kind, data.decode(charset, errors="replace")


def search_results(markup, limit=8):
    """DuckDuckGo's plain HTML results -> [(title, url, snippet)]."""
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
                         r'(?=<a[^>]+class="result__a"|$)', markup, re.S):
        href, title, rest = m.groups()
        href = html.unescape(href)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        url = q.get("uddg", [href])[0]
        if url.startswith("//"):
            url = "https:" + url
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        clean = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()  # noqa: E731
        if "duckduckgo.com/y.js" in url:       # ads
            continue
        out.append((clean(title), url, clean(sn.group(1) if sn else "")))
        if len(out) >= limit:
            break
    return out


def any_links(markup, limit=8):
    """Results from any engine's page: outside links with their text, in page order."""
    out, seen = [], set()
    for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', markup, re.S):
        href = html.unescape(m.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        url = q.get("uddg", [href])[0]
        if url.startswith("//"):
            url = "https:" + url
        host = urllib.parse.urlparse(url).netloc.lower()
        title = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if not url.startswith("http") or any(host.endswith(o) for o in OWN) or \
                len(title) < 4 or url in seen:
            continue
        seen.add(url)
        out.append((title, url, ""))
        if len(out) >= limit:
            break
    return out


# The United Nations and its agencies: their documents come first where they turn up.
UN = ("un.org", "who.int", "unhcr.org", "unicef.org", "unesco.org", "fao.org", "ilo.org", "undp.org", "unep.org",
      "wfp.org", "ohchr.org", "unctad.org", "unodc.org", "unwomen.org", "unfpa.org", "unaids.org", "unece.org",
      "unicri.org", "unhabitat.org", "unfccc.int", "ipcc.ch", "wmo.int", "itu.int", "icj-cij.org", "ifad.org",
      "iom.int", "reliefweb.int")

# Small AIs don't think of asking for UN documents, so searches about what the UN works on always do.
UN_TOPICS = re.compile(
    r"\b(refugees?|asylum|displaced people|human rights|genocide|war crimes?|humanitarian|peacekeep\w*|"
    r"famines?|malnutrition|undernourish\w*|world hunger|extreme poverty|child labou?r|human trafficking|"
    r"world population|population (of|growth|density)|life expectancy|(infant|child|maternal) mortality|birth rates?|"
    r"climate change|global warming|greenhouse gas(es)?|sustainable development|"
    r"pandemics?|epidemics?|measles|malaria|tuberculosis|cholera|polio|"
    r"international law|united nations|security council|general assembly|geneva conventions?)\b", re.I)


def is_un(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in UN)


def search(q, get=None, un=False):
    """[(title, url, snippet)]. UN documents among the results come first; un: also looks for some at un.org,
    for questions they fit (UN_TOPICS always do)."""
    un = un or bool(UN_TOPICS.search(q))
    try:
        found = _search(q, get)
    except RuntimeError:
        if not un:
            raise
        found = []
    if un:
        why = None
        for more in (q + " site:un.org", "un.org United Nations " + q):     # (engines often refuse "site:")
            try:
                there = [r for r in _search(more, get) if is_un(r[1])][:4]
            except RuntimeError as e:
                why = e
                continue
            if there:
                found = there + found
                break
        if not found and why:
            raise why
    found = list({r[1]: r for r in reversed(found)}.values())[::-1]
    return sorted(found, key=lambda r: not is_un(r[1]))


PAGES = 3                     # results of a search that are read right away


def read_results(found, q, most, cancelled=lambda: False):
    """[(url, text)]: what the first results say about it, up to most letters of each. AIs, above all small
    ones, otherwise answer from the results' few words and never open any."""
    from .projects import best
    rows, hosts = [], set()
    for _, url, _ in found:
        host = urllib.parse.urlparse(url).hostname
        if host in hosts or knowledge.is_wikipedia(url) or is_private(url):
            continue
        hosts.add(host)
        rows.append([url, ""])
        if len(rows) == PAGES + 1:         # (one more than needed: some don't load)
            break

    def load(row):
        try:
            kind, body = _get(row[0], timeout=12, allow=lambda u: not is_private(u))
            text = page_text(body)[1] if "html" in kind or body.lstrip()[:1] == "<" else body
            if len(text) > 200:
                row[1] = text if len(text) <= most else "\n…\n".join(
                    t for _, t in best([("", text)], q, most)) or text[:most]
        except Exception:  # noqa: BLE001 — some pages don't load; others do
            pass
    jobs = [threading.Thread(target=load, args=(r,), daemon=True) for r in rows]
    for j in jobs:
        j.start()
    for j in jobs:
        while j.is_alive() and not cancelled():
            j.join(0.2)
    return [tuple(r) for r in rows if r[1]][:PAGES]


def _search(q, get=None):
    get = get or _get
    errors = []
    for engine in list(ENGINES):
        url, key, post = engine
        try:
            if post:
                _, markup = get(url, data=urllib.parse.urlencode({key: q}).encode())
            else:
                _, markup = get(url + "?" + urllib.parse.urlencode({key: q}))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{url}: {e}")
            continue
        res = search_results(markup) or any_links(markup)
        if res:
            if engine in ENGINES and ENGINES[0] != engine:      # the others don't answer here: this one first
                ENGINES.remove(engine)
                ENGINES.insert(0, engine)
            return res
        errors.append(f"{url}: no results")
    raise RuntimeError("; ".join(errors))


def run(name, args, get=None):
    """Runs a web tool for the model. Returns text."""
    get = get or _get
    try:
        if name == "web_search":
            q = str(args.get("query") or "").strip()
            if not q:
                return "empty search"
            try:
                res = search(q, get)
            except RuntimeError:
                return "No results (the search engines didn't answer)."
            return "\n\n".join(f"{i}. {t}\n{u}\n{s}" for i, (t, u, s) in enumerate(res, 1))
        if name == "open_page":
            url = str(args.get("url") or "").strip()
            if not re.match(r"https?://", url):
                return "Only http(s) links can be opened."
            if knowledge.is_wikipedia(url):
                return knowledge.instead_of(url)[0]
            kind, body = get(url)
            if "html" in kind or body.lstrip()[:1] == "<":
                title, text = page_text(body)
            else:
                title, text = "", body
            n = max(1, int(float(args.get("page") or 1)))
            chunk = text[(n - 1) * MAX_TEXT:n * MAX_TEXT]
            pages = max(1, -(-len(text) // MAX_TEXT))
            head = f"{title}\n{url} (page {n} of {pages})\n\n" if title else \
                f"{url} (page {n} of {pages})\n\n"
            return head + (chunk or "(no more text)")
    except Exception as e:  # noqa: BLE001
        return f"Couldn't load it: {e}"
    return f"unknown web tool {name}"
