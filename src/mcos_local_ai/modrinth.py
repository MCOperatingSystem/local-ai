# SPDX-License-Identifier: GPL-3.0-or-later
"""Minecraft mods, modpacks, resource packs, shaders, data packs and plugins from Modrinth
(https://docs.modrinth.com), through its public API. Reading only, without an account: nothing is
sent except the search words, the Minecraft version and the mod loader.

Modrinth only finds what has every word of a search in it, so "disable toast popups" finds nothing at
all. That's why each word is looked for by itself as well when a search finds little."""

import concurrent.futures
import json
import re
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.modrinth.com/v2"
SITE = "https://modrinth.com"
KINDS = ("mod", "modpack", "resourcepack", "shader", "datapack", "plugin")
MANY = 8                      # how many a search shows
ENOUGH = 4                    # with fewer, the words are looked for one by one
# words of a question that say nothing about what the mod does
EMPTY = set("a an the and or of for to in on with without that this these those is are it its my me i you your any some "
            "kind kinds there can does do which what how mod mods modpack modpacks pack packs plugin plugins resourcepack "
            "shader shaders datapack datapacks minecraft modrinth fabric forge neoforge quilt client server "
            "disable disables remove removes hide hides stop stops turn off no".split())


class Problem(Exception):
    pass


def _get(path, **args):
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(args) if args else "")
    req = urllib.request.Request(url, headers={"User-Agent": "mcos-local-ai"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Problem("Modrinth gets too many questions right now. Try again in a minute." if e.code == 429
                      else f"Modrinth answered with an error ({e.code}).") from e
    except (OSError, ValueError) as e:
        raise Problem("Modrinth can't be reached. Is there internet?") from e


def _kind(kind):
    k = re.sub(r"[\s_-]", "", str(kind or "")).lower().removesuffix("s")
    return k if k in KINDS else "mod"


def _version(version):
    """"Minecraft 1.21.11" -> "1.21.11" """
    m = re.search(r"\d+(?:\.\d+)+\S*|\d\dw\d\d\w", str(version or ""))
    return m.group() if m else ""


def _loader(loader):
    return re.sub(r"[^a-z-]", "", str(loader or "").lower().replace("neo forge", "neoforge"))


def _hits(words, kind, version, loader, limit):
    facets = [[f"project_type:{kind}"]] + ([[f"versions:{version}"]] if version else []) + (
        [[f"categories:{loader}"]] if loader else [])
    return (_get("search", query=words, facets=json.dumps(facets), limit=limit) or {}).get("hits") or []


def _one_by_one(text):
    out = []
    for w in re.findall(r"[\w'+-]+", text.lower()):
        # ("toasts" doesn't find "toast", but the other way round it does)
        w = w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w
        if w not in EMPTY and len(w) > 1 and w not in out:
            out.append(w)
    return out[:6]


def find(text, kind="mod", version="", loader=""):
    """What fits best, first: what Modrinth finds for all the words, then what has most of them."""
    asked = [q.strip() for q in str(text).split(",") if q.strip()][:5]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        def each(words, limit):
            return list(pool.map(lambda w: _hits(w, kind, version, loader, limit), words))
        out, lists = {}, each(asked, MANY)
        for i in range(MANY):             # the best of every search before the second best of one
            for hits in lists:
                if i < len(hits):
                    out.setdefault(hits[i]["slug"], hits[i])
        if len(out) < ENOUGH:
            words = _one_by_one(" ".join(asked))
            score, more = {}, {}
            for hits in each(words, 20):
                for at, h in enumerate(hits):
                    more[h["slug"]] = h
                    score[h["slug"]] = score.get(h["slug"], 0) + 1 - at / 100
            for slug in sorted(more, key=lambda s: -score[s]):
                out.setdefault(slug, more[slug])
    return list(out.values())[:MANY]


def _count(n):
    return f"{n / 1e6:.1f} million" if n >= 1e6 else f"{n // 1000} thousand" if n >= 1000 else str(n)


def _for(version, loader):
    return " ".join(x for x in (version and f"for Minecraft {version}", loader and f"with {loader}") if x)


def _versions(all_):
    """The newest few, without snapshots when there are others."""
    full = sorted((v for v in all_ if re.fullmatch(r"\d+(\.\d+)+", v)), key=lambda v: [int(n) for n in v.split(".")]) or all_
    return ", ".join(full[:-9:-1]) + (" and older" if len(full) > 8 else "")


def search(text, kind="", version="", loader=""):
    kind, version, loader = _kind(kind), _version(version), _loader(loader)
    hits = find(text, kind, version, loader)
    fits = _for(version, loader)
    if not hits:
        if fits and (hits := find(text, kind)):
            head = f"Modrinth has nothing for that {fits}. These are only for other versions or loaders:"
        else:
            return ("Modrinth found nothing. Search again with one or two other words that would be in its name, like \"toast\" "
                    "or \"notification\" for popups.")
    else:
        head = f"On Modrinth{', ' + fits if fits else ''}:"
    rows = [f"{i}. {h['title']} ({h['slug']}), {_count(h['downloads'])} downloads\n{h['description']}\n"
            f"{SITE}/{h['project_type']}/{h['slug']}\nLoaders: {', '.join(c for c in h['categories'] if c in LOADERS) or '?'}. "
            f"Minecraft: {_versions(h['versions'])}" for i, h in enumerate(hits, 1)]
    return "\n\n".join([head, *rows, "(The ones further down may not fit. Look at one with modrinth_project before you "
                                     "recommend it, and give the person its link.)"])


LOADERS = ("fabric", "forge", "neoforge", "quilt", "legacy-fabric", "ornithe", "paper", "spigot", "bukkit", "purpur", "folia",
           "velocity", "bungeecord", "waterfall", "sponge", "iris", "optifine", "canvas", "vanilla", "datapack", "minecraft")


def _project(name):
    name = str(name).strip()
    if m := re.search(r"modrinth\.com/[\w-]+/([^/?#\s]+)", name):
        name = m.group(1)
    if re.fullmatch(r"[\w!@$()`.+,\"'-]{2,64}", name) and (p := _get("project/" + urllib.parse.quote(name, safe=""))):
        return p
    words = re.sub(r"[\[\],:\"]+", " ", name)
    hits = (_get("search", query=words, limit=5) or {}).get("hits") or []
    same = [h for h in hits if h["title"].lower() == name.lower()] or hits[:1]
    return _get("project/" + same[0]["slug"]) if same else None


def _plain(body):
    """A description without pictures and HTML."""
    body = re.sub(r"<!--.*?-->|!\[[^\]]*\]\([^)]*\)|</?[a-zA-Z][^>]*>", "", body or "", flags=re.S)
    body = re.sub(r"\[\s*\]\([^)]*\)", "", body)
    return re.sub(r"\n\s*\n+", "\n\n", body).strip()


def project(name, version="", loader=""):
    """(title, link and facts; its description) of one project, or None when there's none like that."""
    p = _project(name)
    if p is None:
        return None
    version, loader = _version(version), _loader(loader)
    sides = {"required": "needed", "optional": "works there too, not needed", "unsupported": "not for there"}
    rows = [f"{p['title']} ({p['project_type']}), {_count(p['downloads'])} downloads", p["description"],
            f"{SITE}/{p['project_type']}/{p['slug']}",
            f"Loaders: {', '.join(p['loaders'])}. Minecraft: {_versions(p['game_versions'])}",
            f"On the player's PC: {sides.get(p.get('client_side'), '?')}. On a server: {sides.get(p.get('server_side'), '?')}. "
            f"License: {(p.get('license') or {}).get('id') or '?'}"]
    args = {**({"game_versions": json.dumps([version])} if version else {}), **({"loaders": json.dumps([loader])} if loader else {})}
    files = _get(f"project/{p['id']}/version", include_changelog="false", **args) or []
    fits = _for(version, loader)
    if not files:
        rows.append(f"There is no file {fits}." if fits else "It has no files.")
    else:
        v = next((v for v in files if v["version_type"] == "release"), files[0])
        f = next((f for f in v["files"] if f.get("primary")), (v["files"] or [None])[0])
        rows.append(f"Newest file {fits}".rstrip() + f": {v['version_number']} ({v['version_type']}, {v['date_published'][:10]}), for "
                    f"{', '.join(v['loaders'])}, Minecraft {_versions(v['game_versions'])}" + (f"\n{f['url']}" if f else ""))
        for kind, words in (("required", "It also needs"), ("incompatible", "It doesn't work together with")):
            if ids := list(dict.fromkeys(d["project_id"] for d in v["dependencies"]
                                         if d["dependency_type"] == kind and d.get("project_id"))):
                got = _get("projects", ids=json.dumps(ids)) or []
                rows.append(f"{words}: " + ", ".join(f"{d['title']} ({SITE}/{d['project_type']}/{d['slug']})" for d in got))
    return "\n".join(rows), _plain(p.get("body"))
