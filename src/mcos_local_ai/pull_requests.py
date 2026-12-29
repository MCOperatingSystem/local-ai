# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets the assistant copy GitHub repositories and open pull requests without ever seeing the
sign-in (github.py). The AI works in an ordinary copy without any token in it and commits there with
git, in the sandbox its commands always run in.

Only this file uses the token. It never runs git with it inside the AI's folder, because a
repository's own settings and hooks can start programs. Instead the commits come out of that folder
as a file (git bundle, made in the sandbox) and go into a copy in MCOS AI's own folder, which the AI
can't open. From there they're sent: to a branch that starts with "mcos-ai/", or on top of the branch of
a pull request that's open already. Never to a project's main branch, and nothing there is ever replaced.

The AI's copy is a folder on this computer, or one in its safe computer (Safe)."""

import base64
import collections
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse

from . import browsers, github, github_view, osdep, paths, providers, vm

SITE = "https://github.com/"
BRANCH = "mcos-ai/"
MOST = 100_000_000            # bytes of new commits
Work = collections.namedtuple("Work", "repo mirror branch commit base files changes number")
_lock = threading.Lock()
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
        "-c", "protocol.file.allow=always", "-c", "credential.helper=", "-c", "gc.auto=0"]
if osdep.WINDOWS:             # (Windows' own list of trusted websites, and files exactly as they are in the project)
    SAFE += ["-c", "http.sslBackend=schannel", "-c", "core.autocrlf=false", "-c", "core.longpaths=true"]


def ready():
    return bool(github.token()) and shutil.which("git") is not None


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


class Safe(str):
    """A folder in the AI's safe computer."""


def _theirs(folder, *args, cancelled=lambda: False, out=None):
    """git in the AI's folder, in the sandbox and without the token."""
    if isinstance(folder, Safe):
        # (what comes out of there is cut off: it could be endless)
        script = f"cd {vm.WORK} && set -o pipefail && " + " ".join(
            vm._q(a) for a in ("git", "-C", folder, *args)) + f" | head -c {MOST + 1}"
        return _run([*vm.ssh_cmd(), "bash -c " + vm._q(script)], None, cancelled, out)
    if osdep.WINDOWS:                 # (there's no sandbox to run git of a stranger's project in)
        raise ValueError("on Windows, only work in the safe computer can be sent to GitHub. Copy the project there with github_clone")
    return _run([*browsers.sandbox(), "git", "-C", folder, *args], _env(False), cancelled, out)


def _mirror(repo, status, cancelled, number=None):
    """Our own copy of the repository, up to date. Returns its folder."""
    folder = os.path.join(paths.root(), "git", repo.lower().replace("/", "__") + ".git")
    if not os.path.isdir(folder):
        os.makedirs(folder)
        _git("init", "-q", "--bare", folder)
    status(f"Getting {repo} from GitHub…")
    _git("-C", folder, "fetch", "-q", "--prune", "--no-tags", SITE + repo + ".git",
         "+refs/heads/*:refs/heads/*", *([f"+refs/pull/{number}/head:refs/mcos-pull/{number}"] if number else []),
         cancelled=cancelled, signed_in=True)
    return folder


def pull(repo, number):
    """An open pull request, as GitHub's API has it."""
    p = github.api(f"/repos/{repo}/pulls/{int(number)}")
    if p["state"] != "open":
        raise ValueError(f"pull request {number} is {'merged' if p.get('merged') else 'closed'} already. Make a new one")
    return p


def _own_branch(repo, p):
    """The branch new commits for this pull request go to, or None when they can't."""
    ref, there = p["head"]["ref"], (p["head"].get("repo") or {}).get("full_name") or ""
    main = p["base"]["repo"]["default_branch"]
    return ref if there.lower() == repo.lower() and ref not in (main, p["base"]["ref"]) else None


def clone(repo, folder, status=lambda t: None, cancelled=lambda: False, number=None):
    """Copies a repository to a new folder, or into the safe computer. number: with this pull request's
    changes, ready to go on with it. Returns what the AI should know about the project."""
    main = github.api(f"/repos/{repo}")["default_branch"]
    p = pull(repo, number) if number else None
    branch = p["head"]["ref"] if p else main
    with _lock, tempfile.TemporaryDirectory(dir=_root()) as tmp:
        mirror = _mirror(repo, status, cancelled, number)
        _git("-C", mirror, "symbolic-ref", "HEAD", f"refs/heads/{main}")
        # (for the safe computer it's made here first, then copied in)
        to = os.path.join(tmp, os.path.basename(folder)) if isinstance(folder, Safe) else folder
        try:
            _git("clone", "-q", "--no-local", mirror, to, cancelled=cancelled)
            for key, value in (("remote.origin.url", SITE + repo + ".git"), ("user.name", github.user() or "mcos-ai"),
                               ("user.email", github.email())):
                _git("-C", to, "config", key, value)
            if p:
                _git("-C", to, "fetch", "-q", "--no-tags", mirror, f"refs/mcos-pull/{number}", cancelled=cancelled)
                _git("-C", to, "checkout", "-q", "-B", branch, "FETCH_HEAD", cancelled=cancelled)
            about = _about(to)
            if isinstance(folder, Safe):
                status("Copying it into the safe computer…")
                vm.copy_in(to, skip=())
                if osdep.WINDOWS:     # (which can't tell programs, links and capital letters apart)
                    for key, value in (("filemode", "true"), ("symlinks", "true"), ("ignorecase", "false")):
                        _theirs(folder, "config", "core." + key, value)
                    _theirs(folder, "reset", "-q", "--hard")
        except BaseException:
            if not isinstance(folder, Safe):
                shutil.rmtree(folder, ignore_errors=True)       # (it didn't exist before)
            raise
    return about


def _root():
    os.makedirs(paths.root(), exist_ok=True)
    return paths.root()


NOTES = ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md", "CONTRIBUTING.md")


def _about(folder):
    """A project's own notes on how to work on it, its files and its newest commits."""
    out = ["Files: " + ", ".join(sorted(f + "/" * os.path.isdir(os.path.join(folder, f)) for f in os.listdir(folder)
                                        if f != ".git")[:80])]
    try:
        out.append("Newest commits:\n" + _git("-C", folder, "log", "-8", "--format=%s").strip())
    except ValueError:
        pass                          # there are none
    for f in NOTES:
        p = os.path.join(folder, f)
        if os.path.isfile(p) and not os.path.islink(p):
            with open(p, encoding="utf-8", errors="replace") as h:
                out.append(f"How this project wants to be worked on ({f}):\n{h.read(5000)}")
            break
    for f in (".github/pull_request_template.md", ".github/PULL_REQUEST_TEMPLATE.md", "PULL_REQUEST_TEMPLATE.md"):
        p = os.path.join(folder, f)
        if os.path.isfile(p) and not os.path.islink(p):
            with open(p, encoding="utf-8", errors="replace") as h:
                out.append(f"The text of a pull request here should look like this:\n{h.read(2000)}")
            break
    return "\n\n".join(out)


def origin(folder):
    """Which repository a folder is a copy of."""
    try:
        if osdep.WINDOWS and not isinstance(folder, Safe):      # (only this one file is read, nothing in it is used)
            return name(_git("config", "--file", os.path.join(folder, ".git", "config"), "--get", "remote.origin.url").strip())
        return name(_theirs(folder, "config", "--get", "remote.origin.url").strip())
    except ValueError as e:
        raise ValueError(f"{folder} isn't a copy of a GitHub project. Make one with github_clone, and change the files in "
                         "there") from e


BUILT = re.compile(r"(^|/)(build|dist|out|target|made|node_modules|__pycache__|\.gradle|\.venv|venv|\.mcos-pack|released?-\w+|CMakeFiles)/|"
                   r"\.(class|o|obj|pyc|so|dll|dylib|exe|msi|deb|rpm|dmg|apk|aab|zip|gz|xz|zst|jar|log|bak|AppImage)$", re.I)


def adopt(folder, repo, status=lambda t: None, cancelled=lambda: False):
    """Makes a folder in the safe computer a copy of this repository, with everything that's in it as new changes. Small
    AIs start a project of their own instead of copying the person's. The folder as it was is kept."""
    new = Safe(f"{vm.WORK}/{os.path.basename(folder)}.from-github")
    _run([*vm.ssh_cmd(), "rm -rf -- " + vm._q(new)], None, cancelled)
    clone(repo, new, status, cancelled)
    old = f"{os.path.dirname(vm.WORK)}/.before"
    _run([*vm.ssh_cmd(), "bash -c " + vm._q(
        f"set -eo pipefail; tar -C {vm._q(folder)} --exclude=./.git -cf - . | tar -C {vm._q(new)} -xf -; mkdir -p {old}; "
        f"mv {vm._q(folder)} {old}/$(date +%s%N); mv {vm._q(new)} {vm._q(folder)}")], None, cancelled)


def commit_all(folder, message, new=False):
    """Commits what's changed in files the project has already: small AIs forget to. new: also new files, except those that
    look like a build made them. Returns the new files that aren't in it yet."""
    if new:
        there = [f for f in _theirs(folder, "-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard").split("\n") if f]
        # (a program with its own Java in it has thousands of files)
        made = {f.split("/lib/runtime/")[0] + "/" for f in there if "/lib/runtime/" in f}
        good = [f for f in there if (not BUILT.search(f) or f.endswith("gradle/wrapper/gradle-wrapper.jar")) and not any(f.startswith(m) for m in made)]
        for i in range(0, min(len(good), 2000), 100):
            _theirs(folder, "add", "--", *good[i:i + 100])
    if _theirs(folder, "diff", "--name-only", "HEAD").strip():
        _theirs(folder, "commit", "-q", "-a", "-m", message)
    return [f for f in _theirs(folder, "ls-files", "--others", "--exclude-standard").split("\n") if f][:20]


def prepare(folder, branch="", status=lambda t: None, cancelled=lambda: False, number=None):
    """Takes over the folder's new commits. Nothing is sent yet. number: they're for this open pull request."""
    slug = re.sub(r"[^a-z0-9]+", "-", branch.lower().removeprefix(BRANCH)).strip("-")[:60]
    if not slug and not number:
        raise ValueError("the branch needs a name")
    repo = origin(folder)
    commit = _theirs(folder, "rev-parse", "HEAD").strip()
    if _theirs(folder, "status", "--porcelain", "--untracked-files=no").strip():
        raise ValueError("there are changes that aren't committed yet. Commit them first")
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("that isn't a git repository with commits")
    main = github.api(f"/repos/{repo}")["default_branch"]
    to = BRANCH + slug
    if number:
        p = pull(repo, number)
        to, main = _own_branch(repo, p), p["base"]["ref"]
        if to is None:
            raise ValueError("nothing can be added to this pull request, because it comes from someone else's copy of "
                             "the project. Send it as a new one: with a branch name and without the number")
    ref = f"refs/mcos/{slug or f'pull-{int(number)}'}"
    with _lock:
        mirror = _mirror(repo, status, cancelled, number)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = os.path.join(tmp, "new.bundle")
            try:
                with open(bundle, "wb") as f:
                    _theirs(folder, "bundle", "create", "-q", "-", "HEAD", "--not", "--remotes=origin",
                            cancelled=cancelled, out=f)
            except ValueError as e:
                if "empty bundle" in str(e):
                    raise ValueError("there are no new commits in that folder") from e
                raise
            if os.path.getsize(bundle) > MOST:
                raise ValueError("these commits are too big for GitHub")
            _git("-C", mirror, "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", bundle,
                 f"+HEAD:{ref}", cancelled=cancelled)
        if _git("-C", mirror, "rev-parse", ref).strip() != commit:
            raise ValueError("the commits changed meanwhile. Try again")
        old = f"refs/heads/{to}" if number else f"refs/heads/{main}"
        base = _git("-C", mirror, "merge-base", old, ref).strip()
        if number and base != _git("-C", mirror, "rev-parse", old).strip():
            raise ValueError("someone added commits to this pull request meanwhile. Copy it again with github_clone and "
                             "make your change there")
        if number and base == commit:
            raise ValueError("there are no new commits in that folder")
        files = _git("-C", mirror, "diff", "--no-ext-diff", "--stat=100", "--stat-count=60", base, ref)
        # Every commit on its own: what a later one takes out again would still be public. Not what
        # GitHub has already, and of a merge only what neither side had
        changes = _git("-C", mirror, "log", "-p", "--cc", "--no-ext-diff", "--no-textconv", "--format=%B",
                       ref, "--not", "--branches")
    return Work(repo, mirror, to, commit, main, files.strip(), changes, int(number) if number else None)


def push(work, status=lambda t: None, cancelled=lambda: False):
    """Sends the commits to their branch, without a pull request."""
    status("Sending it to GitHub…")
    try:
        with _lock:
            _git("-C", work.mirror, "push", "-q", SITE + work.repo + ".git",
                 f"{work.commit}:refs/heads/{work.branch}", cancelled=cancelled, signed_in=True)
    except ValueError as e:
        if "non-fast-forward" in str(e) or "fetch first" in str(e):
            raise ValueError("someone added commits to this pull request meanwhile. Copy it again with github_clone"
                             if work.number else
                             "a branch with this name has other commits already. Pick another name") from e
        if "workflow" in str(e) and "scope" in str(e):
            raise ValueError("the person's GitHub sign-in may not change files in .github/workflows. They can sign in "
                             "again in Settings with a token that has \"workflow\" ticked") from e
        if "403" in str(e) or "denied" in str(e).lower():
            raise ValueError(f"the person's GitHub account may not write to {work.repo}") from e
        raise


def publish(work, title, text, status=lambda t: None, cancelled=lambda: False, draft=False):
    """Sends it and opens the pull request, or adds to the one that's open. Returns its link."""
    push(work, status, cancelled)
    if work.number:
        return f"{SITE}{work.repo}/pull/{work.number}"
    owner = work.repo.split("/")[0]
    there = github.api(f"/repos/{work.repo}/pulls?state=open&head="
                       + urllib.parse.quote(f"{owner}:{work.branch}"))
    if there:
        return there[0]["html_url"]
    return github.api(f"/repos/{work.repo}/pulls", method="POST", body={
        "title": title, "body": f"{text}\n\n{github_view.MARK}", "head": work.branch, "base": work.base,
        **({"draft": True} if draft else {})})["html_url"]
