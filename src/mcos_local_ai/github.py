# SPDX-License-Identifier: GPL-3.0-or-later
"""Signing in to GitHub (for the task list): the device flow, so the person only types a short
code on github.com, or a pasted token. The token stays on this computer (file only the person
can read) and is handed to the AI's own computer so it can clone, push and open pull
requests."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import paths


# MC OS's OAuth app (MCOperatingSystem org), device flow enabled
CLIENT_ID = "Ov23lisKRc12sEHa8txf"
SCOPES = "repo workflow"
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


def _post(url, fields):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Accept": "application/json",
                                          "User-Agent": "mcos-local-ai"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:      # GitHub says why in the body
        try:
            return json.load(e)
        except ValueError:
            raise GitHubError(f"GitHub answered with an error ({e.code}).") from e
    except OSError as e:
        raise GitHubError(f"Couldn't reach GitHub: {e}") from e


def device_start():
    """-> {"user_code", "verification_uri", "device_code", "interval", "expires_in"}"""
    r = _post("https://github.com/login/device/code", {"client_id": CLIENT_ID, "scope": SCOPES})
    if "device_code" not in r:
        raise GitHubError(r.get("error_description") or "GitHub sign-in isn't available.")
    return r


def device_wait(start, cancelled=lambda: False):
    """Waits until the person typed the code on github.com. Returns the account name."""
    interval = int(start.get("interval") or 5)
    end = time.time() + int(start.get("expires_in") or 900)
    while time.time() < end:
        for _ in range(interval * 10):
            if cancelled():
                raise GitHubError("Cancelled.")
            time.sleep(0.1)
        r = _post("https://github.com/login/oauth/access_token",
                  {"client_id": CLIENT_ID, "device_code": start["device_code"],
                   "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        if r.get("access_token"):
            return save(r["access_token"])
        err = r.get("error")
        if err == "slow_down":
            interval += 5
        elif err != "authorization_pending":
            raise GitHubError(r.get("error_description") or err or "Sign-in failed.")
    raise GitHubError("The code ran out. Try again.")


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
