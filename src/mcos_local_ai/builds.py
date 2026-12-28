# SPDX-License-Identifier: GPL-3.0-or-later
"""Compiling on the computers of the person's network that chipped in, for any system: Server Link's
"Heavy work" does it in virtual machines there (its node/work.py), many builds at once, and keeps a copy of
every project so that the next build only compiles what changed.

Apps for Mac and iPhone are only built when the person wants them: on a Mac that chips in, otherwise on
GitHub's Macs, with the person's own GitHub. The project's commits go to a branch of their own there, with one
workflow and none of the project's, and the branch is deleted again afterwards."""

import hashlib
import os
import re
import shlex
import shutil
import tempfile
import textwrap
import threading
import time

from . import github, github_view, machines, pull_requests, vm

BY = "MCOS AI"
TARGETS = ("linux", "windows", "android", "web", "linux-arm64", "device", "mac", "ios")
APPLE = ("mac", "ios")
PUTTING = threading.Lock()     # agents of a team may build the same project at the same time
OLD = ("Server Link on this computer is too old for this. The person can update it in the MCOS Store. Until then build in "
       "the safe computer.")
RULE = """
- Compile with build_project: the computers that chipped in do it, fast and with the right compilers for Minecraft mods, \
Android, Windows, Linux packages, web and more. The safe computer is for running things, tests and quick tries. Build only for \
the systems the person wants. Never for mac or ios unless they asked for that."""


def tool(make):
    return make("build_project", "Compile a project on the computers in the person's network that chipped in. Knows how to build "
                "Minecraft mods, Android apps, C, C++, Rust, Go, Zig, .NET, Java, Node.js, Electron, Tauri, Flutter, Godot, Python, "
                "deb, rpm and Arch packages, Arduino and more. Gives back the errors, or the finished files. The project isn't changed.",
                ["path"], path=("string", "The project's folder, in the safe computer or on the person's computer"),
                target=("string", "What for: " + ", ".join(TARGETS) + ". Leave it out for the usual one. mac and ios only when the person "
                        "asked for them (the project's work has to be committed with git)"),
                command=("string", "Only when it isn't built the usual way: the bash commands, run in the project's folder"),
                packages=("string", "Only when it needs more: Debian packages, e.g. libsdl2-dev"))


def link(need=("build", "mac")):
    """Server Link's service in a network where a computer chips in for such work, or None."""
    for one in machines.links():
        try:
            if any(set(need) & set(p.get("work") or []) for p in one.call("GET", "/places", timeout=3)["places"]):
                return one
        except (machines.MachineError, KeyError):
            pass
    return None


def ready():
    return link() is not None


def key(where, path):
    """The project's name for the machines, which keep a copy of it."""
    return hashlib.sha256(f"{where}:{path}".encode()).hexdigest()[:24]


# --- on the network's computers --------------------------------------------------------------------------

def look(one, folder, target):
    info = one.call("POST", "/work/look", {"path": folder, "target": target})
    if "targets" not in info:
        raise ValueError(OLD)
    return info


def start(one, folder, target, command, packages, name, finished):
    return one.call("POST", "/work", {"path": folder, "by": BY, "keep": name, "finished": finished, **({"target": target} if target else {}),
                                      **({"command": command} if command else {}), **({"packages": packages} if packages else {})}, timeout=1800)


def wait(one, job, status, cancelled, pause=1.0):
    """The job when it's over. Stops it when the person stopped the answer."""
    said, lost = "", 0
    while job["state"] in ("waiting", "working"):
        time.sleep(pause)
        if cancelled():
            one.call("POST", f"/work/{job['id']}/stop", {})
            return dict(job, state="stopped")
        try:
            job, lost = one.call("GET", f"/work/{job['id']}", timeout=30), 0
        except machines.MachineError:
            lost += 1                 # (it restarts for an update: the job goes on)
            if lost > 60:
                raise
            continue
        on = ", ".join(f"{h['name']}: {h['note']}" for h in job.get("helpers") or [] if not h.get("gone") and h.get("note") != "Waiting")
        line = job.get("note") or on or "Building…"
        if line != said:
            said = line
            status(f"Building {job['name']} · {line}")
    return job


def log(job):
    try:
        with open(job.get("log") or "", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def files(folder, most=40):
    """What's in there for the AI to read, and how many."""
    found = []
    for top, _, names in os.walk(folder):
        found += [(os.path.relpath(os.path.join(top, n), folder), os.path.getsize(os.path.join(top, n))) for n in names
                  if n != "build log.txt" and not os.path.islink(os.path.join(top, n))]
    found.sort()
    lines = [f"{n} ({size / 1e6:.1f} MB)" if size > 100_000 else f"{n} ({size} bytes)" for n, size in found]
    return "\n".join(lines[:most] + ([f"… and {len(lines) - most} more"] if len(lines) > most else [])), len(found)


# --- on GitHub's Macs ------------------------------------------------------------------------------------

COLLECT = r"""
import os, shutil, subprocess
start = os.stat("/tmp/before-build").st_mtime
skip = {".git", "node_modules", "CMakeFiles", "deps", "Intermediates.noindex", ".gradle", "incremental", "SourcePackages", "ModuleCache.noindex"}
os.makedirs("/tmp/made", exist_ok=True)
def put(p):
    to = os.path.join("/tmp/made", os.path.relpath(p, "."))
    os.makedirs(os.path.dirname(to), exist_ok=True)
    return to
for top, dirs, names in os.walk("."):
    dirs[:] = [d for d in dirs if d not in skip]
    for d in [d for d in dirs if d.endswith((".app", ".framework", ".xcframework"))]:
        dirs.remove(d)
        p = os.path.join(top, d)
        if os.stat(p).st_mtime >= start:
            subprocess.run(["ditto", "-c", "-k", "--keepParent", p, put(p) + ".zip"], check=True)
    for n in names:
        p = os.path.join(top, n)
        if os.path.islink(p) or os.stat(p).st_mtime < start:
            continue
        with open(p, "rb") as f:
            head = f.read(4)
        if n.endswith((".ipa", ".dmg", ".pkg", ".zip", ".jar", ".whl", ".a", ".dylib")) or head == b"\xcf\xfa\xed\xfe" and not n.endswith((".o", ".rmeta")) \
                or head == b"\xca\xfe\xba\xbe" and not n.endswith(".class"):
            shutil.copy2(p, put(p))
"""


def workflow(branch, command):
    def block(text, indent):
        return textwrap.indent(text.strip("\n"), " " * indent)
    return f"""name: Build for Mac (MCOS AI)
on:
  push:
    branches: ["{branch}"]
permissions:
  contents: read
jobs:
  build:
    runs-on: macos-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
          submodules: recursive
      - name: Build
        shell: bash
        run: |
          touch /tmp/before-build; sleep 1; export JOBS=$(sysctl -n hw.ncpu)
{block(command, 10)}
      - name: Collect
        shell: bash
        run: |
          cat > /tmp/collect.py <<'END_OF_COLLECT'
{block(COLLECT, 10)}
          END_OF_COLLECT
          python3 /tmp/collect.py
      - uses: actions/upload-artifact@v4
        with:
          name: made
          path: /tmp/made
          if-no-files-found: error
"""


def commits(folder, status, cancelled):
    """The folder's newest commit in our own copy of its repository: (pull_requests.Work, on GitHub already?)"""
    slug = "build-" + os.urandom(4).hex()
    try:
        return pull_requests.prepare(folder, slug, status, cancelled)
    except ValueError as e:
        if "no new commits" not in str(e):
            raise
    repo = pull_requests.name(pull_requests._theirs(folder, "config", "--get", "remote.origin.url").strip())
    commit = pull_requests._theirs(folder, "rev-parse", "HEAD").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("that isn't a git repository with commits")
    with pull_requests._lock:
        mirror = pull_requests._mirror(repo, status, cancelled)
        pull_requests._git("-C", mirror, "cat-file", "-e", commit + "^{commit}")
    return pull_requests.Work(repo, mirror, pull_requests.BRANCH + slug, commit, "", "", "", None)


def with_workflow(work, command):
    """A commit on top of the work with only our workflow: the project's own ones don't run for this."""
    env = pull_requests._env(False)
    env.update({f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", BY), ("EMAIL", "mcos-ai@localhost"))})
    with tempfile.TemporaryDirectory() as d, pull_requests._lock:
        env.update(GIT_INDEX_FILE=os.path.join(d, "index"), GIT_WORK_TREE=d)

        def git(*args):
            return pull_requests._run(["git", "-C", work.mirror, *args], env, lambda: False).strip()
        git("read-tree", work.commit)
        for name in git("ls-files", "--", ".github/workflows").splitlines():
            git("update-index", "--force-remove", "--", name)
        with open(os.path.join(d, "build.yml"), "w") as f:
            f.write(workflow(work.branch, command))
        blob = git("hash-object", "-w", os.path.join(d, "build.yml"))
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},.github/workflows/mcos-ai-build.yml")
        commit = git("commit-tree", git("write-tree"), "-p", work.commit, "-m", "Build for Mac (deleted again afterwards)")
    return work._replace(commit=commit)


def on_github(work, command, folder, status, cancelled):
    """Builds on GitHub's Macs: ("ok" | "failed" | …, what it said). The files are in the folder."""
    work = with_workflow(work, command)
    pull_requests.push(work, status, cancelled)
    run = None
    try:
        run, how = github_view.wait_run(work.repo, work.commit, lambda t: status(f"Building on GitHub's Macs · {t}"), cancelled, 75)
        if how == "ok":
            status("Getting the files from GitHub…")
            github_view.download(work.repo, run, folder)
            return how, ""
        if how == "failed":
            return how, github_view.read(f"{pull_requests.SITE}{work.repo}/actions/runs/{run}")
        if run and how == "running":
            github.api(f"/repos/{work.repo}/actions/runs/{run}/cancel", method="POST")
        return how, ""
    finally:
        try:
            github.api(f"/repos/{work.repo}/git/refs/heads/{work.branch}", method="DELETE")
        except Exception:  # noqa: BLE001 - (only a branch that stays)
            pass


# --- the tool --------------------------------------------------------------------------------------------

class BuildTools:
    """For assistant.Assistant."""

    def do_build_project(self, a):
        target = str(a.get("target") or "").strip().lower()
        if target and target not in TARGETS:
            return f"target is one of: {', '.join(TARGETS)}.", True
        command, packages = str(a.get("command") or "").strip(), str(a.get("packages") or "").strip()
        folder = self.github_folder(a["path"])
        safe = isinstance(folder, pull_requests.Safe)
        if not safe:
            if not os.path.exists(folder):
                return "There's no such folder.", True
            if folder in (os.path.expanduser("~"), "/"):
                return "That's not one project. Say its own folder.", True
            if no := self.may_read(folder, is_folder=os.path.isdir(folder)):
                return no, True
        with tempfile.TemporaryDirectory(prefix="mcos-build-") as tmp:
            here = str(folder)
            if safe:
                self.status("Copying the project out of the safe computer…")
                here = os.path.join(tmp, os.path.basename(folder.rstrip("/")) or "project")
                copy_out(folder, here)
            one = link()
            info = look(one, here, target) if one else {}
            target = target or info.get("target") or ""
            if target in APPLE and not (one := link(("mac",))):
                return self.build_on_github(folder, here, target, command or ("" if info.get("cannot") else info.get("command") or ""), safe)
            if one is None:
                return ("No computer chips in for compiling right now. The person can turn on \"Chip in with compute\" in Server Link, on the "
                        "Network tab. Until then build in the safe computer."), True
            if not command and not info.get("command"):
                return (info.get("cannot") or "It isn't clear how this project is built. Say the command.") + \
                    (f" It can be built for: {', '.join(info['targets'])}." if info.get("targets") else ""), True
            job = start(one, here, target, command, packages, key("safe" if safe else "pc", folder), not safe)
        job = wait(one, job, self.status, self.cancelled)
        if job["state"] == "stopped":
            return "The build was stopped.", True
        said = log(job)
        if job["state"] != "done":
            return f"The build failed: {job.get('error')}\n\n{self.clip(said)}", True
        took = round((job.get("ended") or 0) - (job.get("started") or 0))
        who = ", ".join(h["name"] for h in job.get("helpers") or [] if h.get("count"))
        return self.built(job["out"], folder, target, safe, f"Built in {took} s on {who or 'the network'}." + "".join(f"\n{w}" for w in job.get("warnings") or []))

    def built(self, out, folder, target, safe, text):
        """Puts what a build made where the AI can use it."""
        listed, n = files(out)
        if not n:
            return f"{text} But it made no files. Is that the right command?", True
        if not safe:
            return f"{text} The files are in {out}:\n{listed}"
        name = f"{os.path.basename(folder.rstrip('/'))}-{target or 'build'}"
        with tempfile.TemporaryDirectory() as tmp:
            to = os.path.join(tmp, name)
            shutil.copytree(out, to, symlinks=True)
            with PUTTING:
                vm.run(f"mkdir -p {vm.WORK}/built && rm -rf -- {vm.WORK}/built/{shlex.quote(name)}", 60)
                vm.copy_in(to, skip=(), into="built")
        return f"{text} The files are in {vm.WORK}/built/{name} in the safe computer:\n{listed}"

    def build_on_github(self, folder, here, target, command, safe):
        from .assistant import NO, Request
        if not pull_requests.ready():
            return ("Only a Mac can build this. No Mac chips in, and the person isn't signed in to GitHub, whose Macs could do it. They can turn "
                    "on \"Chip in with compute\" in Server Link on a Mac with Apple silicon, or sign in to GitHub in Settings."), True
        if not command:
            return "Say the bash commands that build it on a Mac with Xcode and Homebrew.", True
        if not os.path.isdir(os.path.join(here, ".git")):
            return ("No Mac chips in, so GitHub's Macs have to do this, and for that the project has to be in a GitHub repository of the person: "
                    "ask them, then make one with github_act new_repository, push it, and try again."), True
        try:
            work = commits(folder, self.status, self.cancelled)
        except ValueError as e:
            return f"It can't be sent to GitHub's Macs: {e}.", True
        if self.has_secret(work.changes) or self.has_secret(command):
            return "There's something in these commits that looks like a password or key, so nothing was sent. Take it out, also of the earlier commits.", True
        private = github.api(f"/repos/{work.repo}").get("private")
        price = ("GitHub counts this against the minutes your account has: a Mac costs about ten times as much as its Linux computers."
                 if private else "This is free for public repositories.")
        if not self.allow(Request(f"Build {work.repo} on GitHub's Macs?", f"No Mac chips in. The commits go to a branch that's deleted again afterwards. {price}\n\n{command}\n\n{work.files}".strip()),
                          action=f"build_project on GitHub's Macs\nrepository: {work.repo}\nruns: {command}\nchanged files:\n{work.files}"):
            return NO, True
        with tempfile.TemporaryDirectory(prefix="mcos-build-") as tmp:
            out = os.path.join(tmp, "out")
            how, said = on_github(work, command, out, self.status, self.cancelled)
            if self.cancelled():
                return "The build was stopped.", True
            if how != "ok":
                return {"failed": f"The build failed on GitHub's Macs:\n{self.clip(said)}",
                        "none": "GitHub didn't start the build. Are Actions switched on for this repository?"}.get(how, "GitHub's Macs took too long."), True
            made = os.path.join(out, "made") if os.path.isdir(os.path.join(out, "made")) else out
            if not safe:
                keep = os.path.join(os.path.expanduser("~"), "Server Link", "Finished", f"{os.path.basename(str(folder))}-{target}")
                base, n = keep, 2
                while os.path.exists(keep):
                    keep, n = f"{base} ({n})", n + 1
                shutil.copytree(made, keep)
                made = keep
            note = " iPhone apps come out unsigned: an iPhone only takes them signed with the person's Apple account." if target == "ios" else ""
            return self.built(made, folder, target, safe, f"Built on GitHub's Macs. Nobody has tried it on a Mac yet.{note}")


def copy_out(folder, dest):
    """A project out of the safe computer, without what a build makes again."""
    vm.copy_out(dest, str(folder), skip=(*vm.MADE, "target", *(["./built"] if str(folder).rstrip("/") == vm.WORK else [])))
