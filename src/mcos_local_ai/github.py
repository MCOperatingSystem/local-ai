# SPDX-License-Identifier: GPL-3.0-or-later
"""Signing in to GitHub, for pull_requests.py: with a token. The app opens GitHub's "new token"
page with the right boxes ticked, or takes the token of the gh command line if it's signed in.
The token stays on this computer, in a file that only the person can read and no AI can open."""

import json
import os
import shutil
import urllib.error
import urllib.request

from . import paths


API = "https://api.github.com"
SAFE = "https://"


class GitHubError(Exception):
    code = 0                  # GitHub's own number for what went wrong


def _file():
    return os.path.join(paths.root(), "github.json")


def _saved():
    try:
        with open(_file()) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def token():
    return _saved().get("token") or None


def user():
    return _saved().get("login")


def until():
    """The day the sign-in runs out ("2027-01-26"), or "" when it doesn't or isn't known."""
    return _saved().get("until") or ""


def email():
    """The address GitHub knows a commit by without showing the person's own one."""
    got = _saved()
    if got.get("login") and not got.get("id"):       # signed in with an older version
        try:
            got["id"] = api("/user")["id"]
            _keep(got)
        except (GitHubError, OSError, KeyError, TypeError):
            pass
    who = got.get("login") or "mcos-ai"
    return f"{got['id']}+{who}@users.noreply.github.com" if got.get("id") else f"{who}@users.noreply.github.com"


def _keep(what):
    os.makedirs(paths.root(), exist_ok=True)
    fd = os.open(_file() + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(what, f)
    os.replace(_file() + ".tmp", _file())


def save(tok):
    """Checks the token with GitHub and keeps it. Returns the account name."""
    answer = {}
    try:
        me = api("/user", tok=tok, headers=answer)
    except GitHubError as e:
        if e.code == 401:
            raise GitHubError("GitHub didn't accept that token. Copy all of it, or make a new one.") from e
        raise
    login = me.get("login") if isinstance(me, dict) else None
    if not login:
        raise GitHubError("GitHub didn't accept that token.")
    _keep({"token": tok, "login": login, "id": me.get("id"),
           "until": str(answer.get("github-authentication-token-expiration") or "")[:10]})
    return login


def sign_out():
    try:
        os.remove(_file())
    except FileNotFoundError:
        pass


# a classic token with these boxes already ticked: the person only presses "Generate"
NEW_TOKEN_URL = ("https://github.com/settings/tokens/new?scopes=repo,workflow"
                 "&description=MCOS%20AI")


def from_gh_cli():
    """The token of the GitHub command line (gh), if it's installed and signed in."""
    import subprocess
    if not shutil.which("gh"):
        return None
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    tok = r.stdout.strip()
    return tok if r.returncode == 0 and tok else None


class _Redirect(urllib.request.HTTPRedirectHandler):
    """GitHub keeps logs and files on other servers. The token isn't for those."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not newurl.startswith(API + "/"):
            if not newurl.startswith(SAFE) or req.get_method() != "GET":
                raise GitHubError("GitHub sent this somewhere else, so it was stopped.")
            for h in list(new.headers):
                if h.lower() in ("authorization", "x-github-api-version", "accept"):
                    del new.headers[h]
        return new


_opener = urllib.request.build_opener(_Redirect)
MOST = 60_000_000             # bytes of one answer; only logs get that long


def api(path, tok=None, method="GET", body=None, accept="application/vnd.github+json", headers=None,
        raw=None):
    """GitHub's answer. headers: a dict that gets the answer's headers, in small letters. raw: str for the
    answer as it is, or an open file that gets it."""
    tok = tok or token()
    send = {"Accept": accept, "User-Agent": "mcos-local-ai", "X-GitHub-Api-Version": "2022-11-28"}
    if tok:
        send["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(API + path, method=method, headers=send,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with _opener.open(req, timeout=30) as r:
            if headers is not None:
                headers.update((k.lower(), v) for k, v in r.headers.items())
            if raw not in (None, str):
                shutil.copyfileobj(r, raw)
                return None
            text = r.read(MOST).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise _problem(e, path, bool(tok)) from e
    except OSError as e:
        raise GitHubError(f"Couldn't reach GitHub: {e}") from e
    if raw is str:
        return text
    try:
        return json.loads(text) if text else None
    except ValueError:
        return text


def _problem(e, path, signed_in):
    why = ""
    try:
        got = json.loads(e.read(20_000))
        why = got.get("message") or ""
        why += "".join(f" {x if isinstance(x, str) else x.get('message') or x.get('code') or ''}"
                       for x in got.get("errors") or [])
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    if e.code == 401 and signed_in:
        text = "The sign-in for GitHub isn't valid any more. Sign in again in Settings, under GitHub."
    elif e.code in (403, 429) and e.headers.get("x-ratelimit-remaining") == "0":
        text = "GitHub wants a break: too much was asked in the last hour. Try again later."
    elif e.code == 404:
        text = f"GitHub has nothing at {path}, or the person's account may not see it."
    else:
        text = f"GitHub said {e.code} for {path}. {why}".strip()
    out = GitHubError(text)
    out.code = e.code
    return out


def pages(path, most=300, key=None):
    """All rows of a list, page by page. key: where the rows are, if the answer has more than them."""
    out, n = [], 1
    while len(out) < most:
        got = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={n}")
        rows = (got.get(key) if key else got) or []
        out += rows
        if len(rows) < 100:
            break
        n += 1
    return out[:most]


def graphql(query, **variables):
    """For what GitHub's ordinary API doesn't have, like which review comments are settled."""
    got = api("/graphql", method="POST", body={"query": query, "variables": variables})
    if not isinstance(got, dict) or got.get("errors") or not got.get("data"):
        errors = got.get("errors") if isinstance(got, dict) else None
        raise GitHubError("GitHub said: " + (errors[0].get("message") if errors else "nothing"))
    return got["data"]


def parse_issue(text):
    """"owner/repo#12" or an issue/PR link -> (owner/repo, 12), else None."""
    text = text.strip()
    if "github.com/" in text:
        parts = text.split("github.com/", 1)[1].split("/")
        if len(parts) >= 4 and parts[2] in ("issues", "pull") and parts[3].split("#")[0].isdigit():
            return f"{parts[0]}/{parts[1]}", int(parts[3].split("#")[0])
        return None
    if "#" in text:
        repo, num = text.rsplit("#", 1)
        if repo.count("/") == 1 and num.isdigit():
            return repo, int(num)
    return None


def parse_repo(text):
    """"owner/repo" or a repo link -> "owner/repo", else None."""
    text = text.strip().removesuffix(".git").rstrip("/")
    if "github.com/" in text:
        text = "/".join(text.split("github.com/", 1)[1].split("/")[:2])
    if text.count("/") == 1 and all(p and " " not in p for p in text.split("/")):
        return text
    return None


def issue(repo, number):
    """The issue's title and text, with its comments."""
    i = api(f"/repos/{repo}/issues/{number}")
    text = (i.get("body") or "").strip()
    if i.get("comments"):
        for c in api(f"/repos/{repo}/issues/{number}/comments?per_page=30"):
            text += f"\n\nComment by {c.get('user', {}).get('login')}:\n{c.get('body') or ''}"
    return i.get("title") or f"Issue {number}", text
