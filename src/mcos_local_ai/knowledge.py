# SPDX-License-Identifier: GPL-3.0-or-later
"""What the assistant can look up without the internet.

* Wikipedia, from the copy the Offline Wikipedia app downloaded: on this computer, else on the
  home PC. AI crawlers are a real load on Wikipedia, so the assistant never loads pages from
  wikipedia.org, also when there's no copy: then it reads other websites. It doesn't start the
  50 GB download either, that's up to the person.
* Facts about every country (data/countries.json, made by tools/make-countries.py), which come
  with the app."""

import contextlib
import functools
import importlib.util
import json
import os
import re
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from . import paths

APP = "offline-wiki"
# the app's own reader, so both always understand the same files
READER = "/usr/lib/offline-wiki/offline_wiki/zim.py"
MAX_TEXT = 12000
STORE_HINT = ("If the person wants you to read Wikipedia, they can get the free app Offline Wikipedia "
              "from the MCOS Store and download Wikipedia in it (about 50 GB, or a smaller edition "
              "of about 14 GB). Mention that at most once.")
NOT_ONLINE = ("Pages on wikipedia.org aren't loaded, because AI traffic is a burden for Wikipedia. "
              "Nothing was opened. ")
_lock = threading.RLock()
_open = (None, None)            # (path, size, date), the ZimFile


# --- Wikipedia --------------------------------------------------------------------------------

def is_wikipedia(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    return host == "wikipedia.org" or host.endswith(".wikipedia.org")


def title_of(url):
    """The article (or search words) a wikipedia.org address is about, or ""."""
    u = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(u.query)
    for key in ("title", "titles", "search", "srsearch", "page"):
        if q.get(key) and not q[key][0].startswith("Special:"):
            return q[key][0].replace("_", " ").strip()
    m = re.match(r"/(?:wiki|api/rest_v1/page/[\w-]+)/([^?#]+)", u.path)
    return urllib.parse.unquote(m.group(1)).replace("_", " ").strip() if m else ""


def loads_wikipedia(command):
    """Would this command fetch from wikipedia.org?"""
    return bool(re.search(r"\bwikipedia\.org\b", command, re.I) and re.search(
        r"\b(curl|wget|aria2c|lynx|w3m|elinks|urllib|requests|httpx|fetch|"
        r"wikipedia-api|xh)\b", command, re.I))


def zim_path():
    """The file that Offline Wikipedia has open, or None."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    try:
        with open(os.path.join(base, APP, "settings.json")) as f:
            path = json.load(f).get("file")
    except (OSError, ValueError, AttributeError):
        return None
    return path if isinstance(path, str) and os.path.isfile(path) and os.path.isfile(READER) \
        else None


@functools.cache
def _reader(path):
    spec = importlib.util.spec_from_file_location("mcos_offline_wiki_zim", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@contextlib.contextmanager
def _zim():
    """The opened copy, or None. One at a time: the full-text index isn't made for more."""
    global _open
    with _lock:
        path = zim_path()
        if not path:
            yield None
            return
        st = os.stat(path)
        key = (path, st.st_size, st.st_mtime)
        if _open[0] != key:
            if _open[1]:
                _open[1].close()
            _open = (None, None)
            _open = (key, _reader(READER).ZimFile(path))
        yield _open[1]


def _article_text(zim, e):
    from . import web
    markup = zim.content(e).decode("utf-8", "replace")
    _, text = web.page_text(markup)
    text = re.sub(r"\[(\d+|[a-z]|citation needed|edit)\]", "", text)     # footnote marks
    text = text.split("\nThis article is issued from Wikipedia.")[0]
    # the lists at the end are links and book titles
    end = re.search(r"\n(References|Notes|Citations|External links|Further reading)\s*\n", text)
    if end and end.start() > len(text) // 3:
        text = text[:end.start()]
    return re.sub(r" +\n", "\n", re.sub(r"\n +", "\n", text)).strip()


def _plain(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return " ".join(re.findall(r"\w+", "".join(c for c in s if not unicodedata.combining(c))))


def read_here(query, page=1):
    """The article that fits these words best, from this computer's copy, with the titles of
    others. None when there's no copy."""
    query = re.sub(r"\s+", " ", str(query)).strip()
    with _zim() as zim:
        if zim is None:
            return None
        if not query:
            return "Say which article or what to search for."
        found, seen = [], set()
        by_title = zim.title_search(query, 8)
        exact = [e for e in by_title if _plain(e.title) == _plain(query)]
        words = re.sub(r"[\W_]+", " ", query[:300]).lower()      # (no search operators)
        # an article with that very name, then what the words say, then longer names
        for e in exact + zim.fulltext_search(words, 8) + by_title:
            r = zim.resolve(e)
            if r is None or not r.mimetype.startswith("text/html") or r.index in seen:
                continue
            seen.add(r.index)
            found.append(r)
        name = os.path.basename(zim.path)
        when = re.search(r"_(\d{4}-\d{2})\.zim$", name)
        copy = "the offline copy" + (f" from {when.group(1)}" if when else "")
        if not found:
            return (f"Nothing about \"{query}\" in {copy} of English Wikipedia. Try other or fewer "
                    "words, in English, or use web_search.")
        text = _article_text(zim, found[0])
        pages = max(1, -(-len(text) // MAX_TEXT))
        page = min(pages, max(1, page))
        out = f"{found[0].title}\nFrom Wikipedia, {copy} (part {page} of {pages})"
        if "_mini_" in name:
            out += "\nThis copy only has the beginning of each article."
        out += "\n\n" + (text[(page - 1) * MAX_TEXT:page * MAX_TEXT] or "(empty)")
        if len(found) > 1 and page == 1:
            out += "\n\nOther articles: " + "; ".join(e.title for e in found[1:8])
        return out


def _home():
    """The connected home PC, when it has a copy."""
    from . import home
    d = home.link()
    if not d:
        return None
    home.look_again()
    return d if (d.get("specs") or {}).get("wikipedia") else None


def has_wikipedia():
    return bool(zim_path() or _home())


def wikipedia(query, page=1):
    """What the "wikipedia" tool says: (text, whether it failed)."""
    problem = ""
    try:
        text = read_here(query, page)
        if text is not None:
            return text, False
    except Exception as e:  # noqa: BLE001  (a damaged file, or a reader that doesn't fit)
        problem = f"The offline copy can't be read: {e} "
    if _home():
        from . import home
        try:
            return home.wikipedia(query, page), False
        except (OSError, ValueError, KeyError) as e:
            problem = problem or f"The copy on the home PC can't be reached: {e}. "
    return (problem or "There's no offline copy of Wikipedia. ") + "Use web_search and other " \
        "websites instead. " + ("" if problem else STORE_HINT), True


def instead_of(url):
    """For a wikipedia.org address: the article from the offline copy."""
    title = title_of(url)
    if not has_wikipedia():
        return NOT_ONLINE + "Use other websites for this. " + STORE_HINT, True
    if not title:
        return NOT_ONLINE + "Use the wikipedia tool: it reads an offline copy.", True
    return wikipedia(title)


# --- countries --------------------------------------------------------------------------------

@functools.cache
def _countries():
    with open(paths.bundled("countries.json"), encoding="utf-8") as f:
        return json.load(f)


ALSO = {"usa": "US", "us": "US", "america": "US", "uk": "GB", "britain": "GB",
        "great britain": "GB", "england": "GB", "scotland": "GB", "wales": "GB", "holland": "NL",
        "czechia": "CZ", "czech republic": "CZ", "ivory coast": "CI", "burma": "MM",
        "swaziland": "SZ", "eswatini": "SZ", "cape verde": "CV", "cabo verde": "CV",
        "macedonia": "MK", "east timor": "TL", "palestine": "PS", "vatican": "VA",
        "vatican city": "VA", "holy see": "VA", "uae": "AE", "turkey": "TR", "drc": "CD",
        "dr congo": "CD", "congo kinshasa": "CD", "congo brazzaville": "CG", "gambia": "GM",
        "bahamas": "BS", "congo": "CD CG", "korea": "KR KP"}


def _find(name):
    """The country with this name; both for Korea and Congo."""
    want = _plain(name).removeprefix("the ").removeprefix("republic of ")
    all_ = _countries()["countries"]
    names = [(c, {_plain(c["short"]).removeprefix("the "), _plain(c["name"]), c["code"].lower(),
                  c["code3"].lower()}) for c in all_]
    codes = ALSO.get(want, "").split()
    hit = [c for c, n in names if c["code"] in codes] or [c for c, n in names if want in n]
    if not hit and len(want) > 3:
        close = [c for c, n in names if any(want in x for x in n)]
        hit = close if len(close) == 1 else []
    return hit


def _short(n):
    return f"{n:,}"


def _miles(km2):
    n = km2 / 2.58998811
    return f"{n:.2f}" if n < 10 else _short(round(n))


def _density(c):
    return c["population"] / c["area_km2"]


def _speaks(c):
    rows = []
    for x in c["languages"]:
        note = "official" if x["official"] else "official in some regions" if x["regional"] else ""
        p = x["percent"]            # (not known for a few)
        share = "" if p is None else f"about {p:g}% speak it" if p >= 1 else "less than 1% speak it"
        rows.append(f"{x['name']} ({', '.join(t for t in (note, share) if t)})")
    return "; ".join(rows) or "not known"


def _about(c):
    names = {x["code"]: x["short"] for x in _countries()["countries"]}
    un = {"member": "UN member", "observer": "UN observer state"}.get(
        c["un"], "not a UN member (a territory, or not recognised by all)")
    region = c["region"] or c["continent"]
    return "\n".join([
        c["short"] + (f" (UN name: {c['name']})" if c["name"] != c["short"] else ""),
        f"Region: {region}. {un}. Capital: {c['capital'] or 'none'}. Currency: {c['currency']}.",
        f"Population: {_short(c['population'])} (UN "
        f"{'estimate for' if c['population_year'] == _countries()['year'] else 'count of'} {c['population_year']})",
        f"Size: {_short(c['area_km2'])} km² ({_miles(c['area_km2'])} sq mi"
        f"{'' if c['size_from'] == 'UN' else ', from ' + c['size_from']}), "
        f"{_density(c):,.1f} people per km²",
        f"Languages: {_speaks(c)}",
        "Land neighbours: " + (", ".join(names.get(n, n) for n in c["neighbours"]) or "none")])


UN_NOTE = {"member": "", "observer": " (UN observer)", "": " (not a UN member)"}
SORT = {"population": lambda c: c["population"], "size": lambda c: c["area_km2"],
        "density": _density}


def country_facts(countries="", language="", region="", sort="", smallest=False, limit=15):
    """What the "country_facts" tool says: (text, whether it failed)."""
    d = _countries()
    source = (f"\n\nSource: population from the UN's World Population Prospects (estimate for "
              f"{d['year']}); size from the UN's Demographic Yearbook; official languages from the "
              "UN's list of country names; how many speak them from Unicode CLDR.")
    asked = [x.strip() for x in re.split(r"[,;\n]", str(countries or "")) if x.strip()]
    if asked:
        out, missing = [], []
        for name in asked[:12]:
            if hit := _find(name):
                out += map(_about, hit)
            elif total := next((n for k, n in d["world"].items() if _plain(k) == _plain(name)), None):
                out.append(f"{name}: population {_short(total)} (UN estimate for {d['year']})")
            else:
                missing.append(name)
        if missing:
            out.append("Not in the list of countries: " + ", ".join(missing))
        return "\n\n".join(out) + (source if len(missing) < len(asked) else ""), \
            len(missing) == len(asked)
    found = d["countries"]
    if want := _plain(str(language or "")):
        found = [c for c in found if any(re.search(rf"\b{re.escape(want)}\b", _plain(x["name"]))
                                         for x in c["languages"])]
    if want := _plain(str(region or "")):
        if want != "world":
            found = [c for c in found if re.search(rf"\b{re.escape(want)}\b", _plain(
                f"{c['region']} {c['continent']}" +
                (" Americas America" if "America" in c["continent"] else "") +
                (" North America" if c["continent"] == "Northern America"
                 or c["region"] in ("Central America", "Caribbean") else "")))]
    if not found:
        return ("No country fits that. Regions are named like Europe, Western Africa or South "
                "America; languages like Portuguese."), True
    key = SORT.get(str(sort or "population").lower().strip(), SORT["population"])
    found = sorted(found, key=key, reverse=not smallest)
    limit = min(60, max(1, int(limit or 15)))
    rows = [f"{i}. {c['short']}{UN_NOTE[c['un']]}: "
            f"{_short(c['population'])} people, {_short(c['area_km2'])} km², {_density(c):,.1f} per km²"
            + (f", {_speaks({**c, 'languages': [x for x in c['languages'] if _plain(str(language)) in _plain(x['name'])]})}"
               if language else "") for i, c in enumerate(found[:limit], 1)]
    head = (f"{len(found)} countries and territories fit, {sum(c['un'] == 'member' for c in found)} "
            f"of them UN members. World population: {_short(d['world']['World'])}.")
    return head + "\n" + "\n".join(rows) + (
        f"\n…and {len(found) - limit} more" if len(found) > limit else "") + source, False
