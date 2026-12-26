# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets the assistant copy GitHub repositories and open pull requests without ever seeing the
sign-in (github.py). The AI works in an ordinary copy without any token in it and commits there with
git, in the sandbox its commands always run in.

Only this file uses the token. It never runs git with it inside the AI's folder, because a
repository's own settings and hooks can start programs. Instead the commits come out of that folder
as a file (git bundle, made in the sandbox) and go into a copy in MCOS AI's own folder, which the AI
can't open. From there they're sent, always to a new branch that starts with "mcos-ai/"."""

import base64
import collections
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse

from . import browsers, github, osdep, paths, providers

SITE = "https://github.com/"
BRANCH = "mcos-ai/"
MOST = 100_000_000            # bytes of new commits
Work = collections.namedtuple("Work", "repo mirror branch commit base files changes")
_lock = threading.Lock()
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "-c", "protocol.file.allow=always", "-c", "credential.helper=", "-c", "gc.auto=0"]


def ready():
    # (Windows has no sandbox to run git of a stranger's project in)
    return not osdep.WINDOWS and bool(github.token()) and shutil.which("git") is not None


def name(text):
    repo = github.parse_repo(str(text))
    if not repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or ".." in repo:
        raise ValueError("a repository is written like owner/name")
    return repo


def _env(signed_in):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
               GIT_ASKPASS="/bin/false", LC_ALL="C")
    if signed_in:                     # (not on the command line, where every program could read it)
        who = base64.b64encode(f"x-access-token:{github.token()}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"http.{SITE}.extraHeader",
                   GIT_CONFIG_VALUE_0="Authorization: Basic " + who)
    return env


def _run(argv, env, cancelled, out=None, cwd=None, timeout=3600):
    """The output of a program that can be stopped; ValueError with what it said when it fails."""
    with tempfile.TemporaryFile() as text, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out or text, stderr=err, env=env,
                             cwd=cwd)
        for _ in range(timeout * 5):
            try:
                p.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    p.terminate()
                    p.wait()
                    raise providers.Cancelled() from None
        else:
            p.kill()
            p.wait()
            raise ValueError("it took too long")
        text.seek(0)
        err.seek(0)
        if p.returncode:
            raise ValueError(err.read()[-1500:].decode("utf-8", "replace").strip() or "git failed")
        return text.read().decode("utf-8", "replace")


def _git(*args, cancelled=lambda: False, signed_in=False):
    return _run(["git", *SAFE, *args], _env(signed_in), cancelled)


def _theirs(folder, *args, cancelled=lambda: False, out=None):
    """git in the AI's folder, in the sandbox and without the token."""
    return _run([*browsers.sandbox(), "git", "-C", folder, *args], _env(False), cancelled, out)


def _mirror(repo, status, cancelled):
    """Our own copy of the repository, up to date. Returns its folder."""
    folder = os.path.join(paths.root(), "git", repo.lower().replace("/", "__") + ".git")
    if not os.path.isdir(folder):
        os.makedirs(folder)
        _git("init", "-q", "--bare", folder)
    status(f"Getting {repo} from GitHub…")
    _git("-C", folder, "fetch", "-q", "--prune", "--no-tags", SITE + repo + ".git",
         "+refs/heads/*:refs/heads/*", cancelled=cancelled, signed_in=True)
    return folder


def clone(repo, folder, status=lambda t: None, cancelled=lambda: False):
    main = github.api(f"/repos/{repo}")["default_branch"]
    with _lock:
        mirror = _mirror(repo, status, cancelled)
        _git("-C", mirror, "symbolic-ref", "HEAD", f"refs/heads/{main}")
        try:
            _git("clone", "-q", "--no-local", mirror, folder, cancelled=cancelled)
            who = github.user() or "mcos-ai"
            for key, value in (("remote.origin.url", SITE + repo + ".git"), ("user.name", who),
                               ("user.email", f"{who}@users.noreply.github.com")):
                _git("-C", folder, "config", key, value)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)       # (it didn't exist before)
            raise


def prepare(folder, branch, status=lambda t: None, cancelled=lambda: False):
    """Takes over the folder's new commits. Nothing is sent yet."""
    slug = re.sub(r"[^a-z0-9]+", "-", branch.lower().removeprefix(BRANCH)).strip("-")[:60]
    if not slug:
        raise ValueError("the branch needs a name")
    repo = name(_theirs(folder, "config", "--get", "remote.origin.url").strip())
    if _theirs(folder, "status", "--porcelain", "--untracked-files=no").strip():
        raise ValueError("there are changes that aren't committed yet. Commit them first")
    commit = _theirs(folder, "rev-parse", "HEAD").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("that isn't a git repository with commits")
    main = github.api(f"/repos/{repo}")["default_branch"]
    ref = f"refs/mcos/{slug}"
    with _lock:
        mirror = _mirror(repo, status, cancelled)
        with tempfile.NamedTemporaryFile(suffix=".bundle") as f:
            try:
                _theirs(folder, "bundle", "create", "-q", "-", "HEAD", "--not", "--remotes=origin",
                        cancelled=cancelled, out=f)
            except ValueError as e:
                if "empty bundle" in str(e):
                    raise ValueError("there are no new commits in that folder") from e
                raise
            if os.path.getsize(f.name) > MOST:
                raise ValueError("these commits are too big for GitHub")
            _git("-C", mirror, "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", f.name,
                 f"+HEAD:{ref}", cancelled=cancelled)
        if _git("-C", mirror, "rev-parse", ref).strip() != commit:
            raise ValueError("the commits changed meanwhile. Try again")
        base = _git("-C", mirror, "merge-base", f"refs/heads/{main}", ref).strip()
        files = _git("-C", mirror, "diff", "--no-ext-diff", "--stat=100", "--stat-count=60", base, ref)
        # every commit on its own: what a later one takes out again would still be public
        changes = _git("-C", mirror, "log", "-p", "--no-ext-diff", "--no-textconv", "--format=%B",
                       f"{base}..{ref}")
    return Work(repo, mirror, BRANCH + slug, commit, main, files.strip(), changes)


def publish(work, title, text, status=lambda t: None, cancelled=lambda: False):
    """Sends it and opens the pull request, or adds to the one that's open. Returns its link."""
    status("Sending it to GitHub…")
    try:
        with _lock:
            _git("-C", work.mirror, "push", "-q", SITE + work.repo + ".git",
                 f"{work.commit}:refs/heads/{work.branch}", cancelled=cancelled, signed_in=True)
    except ValueError as e:
        if "non-fast-forward" in str(e) or "fetch first" in str(e):
            raise ValueError("a branch with this name has other commits already. Pick another "
                             "name") from e
        if "403" in str(e) or "denied" in str(e).lower():
            raise ValueError(f"the person's GitHub account may not write to {work.repo}") from e
        raise
    owner = work.repo.split("/")[0]
    there = github.api(f"/repos/{work.repo}/pulls?state=open&head="
                       + urllib.parse.quote(f"{owner}:{work.branch}"))
    if there:
        return there[0]["html_url"]
    return github.api(f"/repos/{work.repo}/pulls", method="POST", body={
        "title": title, "body": text, "head": work.branch, "base": work.base})["html_url"]


def reading(path):
    """An address of GitHub's API that's only about projects, or ValueError."""
    path = path.strip().removeprefix(github.API)
    path = path if path.startswith("/") else "/" + path
    if not re.match(r"/(repos/[\w.-]+/[\w.-]+(/|\?|$)|search/|user/repos(\?|$))", path) or \
            ".." in path or re.search(r"[\s#]", path):
        raise ValueError("only paths like /repos/owner/name/issues can be read")
    return path


def read(path):
    import json
    got = github.api(path)
    return got if isinstance(got, str) else json.dumps(_short(got), ensure_ascii=False, indent=1)


def _short(x):
    """Without the dozens of links and ids that GitHub adds everywhere."""
    if isinstance(x, dict):
        return {k: _short(v) for k, v in x.items()
                if k == "html_url" or not (k.endswith("url") or k in ("node_id", "_links", "gravatar_id",
                                                                      "permissions", "reactions"))}
    return [_short(v) for v in x] if isinstance(x, list) else x
