# SPDX-License-Identifier: GPL-3.0-or-later
"""Signing in to GitHub (for the task list): with a token. The app opens GitHub's "new token"
page with the right boxes ticked, or takes the token of the gh command line if it's signed in.
The token stays on this computer (file only the person can read) and is handed to the AI's own
computer so it can clone, push and open pull requests."""

import json
import os
import urllib.error
import urllib.request

from . import paths


API = "https://api.github.com"


class GitHubError(Exception):
    pass


def _file():
    return os.path.join(paths.root(), "github.json")


def token():
    try:
        with open(_file()) as f:
            return json.load(f).get("token") or None
    except (OSError, ValueError):
        return None


def user():
    try:
        with open(_file()) as f:
            return json.load(f).get("login")
    except (OSError, ValueError):
        return None


def save(tok):
    """Checks the token with GitHub and keeps it. Returns the account name."""
    login = api("/user", tok=tok).get("login")
    if not login:
        raise GitHubError("GitHub didn't accept that token.")
    os.makedirs(paths.root(), exist_ok=True)
    fd = os.open(_file() + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": tok, "login": login}, f)
    os.replace(_file() + ".tmp", _file())
    return login


def sign_out():
    try:
        os.remove(_file())
    except FileNotFoundError:
        pass


# a classic token with these boxes already ticked: the person only presses "Generate"
NEW_TOKEN_URL = ("https://github.com/settings/tokens/new?scopes=repo,workflow"
                 "&description=Local%20AI%20tasks")


def from_gh_cli():
    """The token of the GitHub command line (gh), if it's installed and signed in."""
    import shutil
    import subprocess
    if not shutil.which("gh"):
        return None
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    tok = r.stdout.strip()
    return tok if r.returncode == 0 and tok else None


def api(path, tok=None, method="GET", body=None):
    tok = tok or token()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "mcos-local-ai",
               "X-GitHub-Api-Version": "2022-11-28"}
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(API + path, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise GitHubError(f"GitHub said {e.code} for {path}.") from e
    except OSError as e:
        raise GitHubError(f"Couldn't reach GitHub: {e}") from e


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
