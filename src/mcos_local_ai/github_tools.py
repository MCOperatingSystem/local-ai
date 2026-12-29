# SPDX-License-Identifier: GPL-3.0-or-later
"""What the AIs can do on GitHub (a part of assistant.Assistant). They read as the person, and everything
they write goes past the small AIs that oversee them. Merging and releasing also need the person's yes:
that can't be taken back. Whatever is sent is looked through for passwords and keys first."""

import os
import re

from . import browsers, coding, github, github_view, github_watch, guard, osdep, providers, pull_requests, vm


def _tool(name, description, required=(), /, **props):
    return {"name": name, "description": description, "parameters": {
        "type": "object", "required": list(required),
        "properties": {k: {"type": t, "description": d} for k, (t, d) in props.items()}}}


ACTIONS = ("comment", "reply", "review", "open_issue", "close", "reopen", "label", "ready", "rerun", "merge", "release",
           "new_repository")
TOOLS = [
    _tool("github_read", "Read anything on GitHub as the person. A pull request comes with its checks, the logs of failed "
          "ones, open review comments and its changes. Also issues, files, commits, runs, releases and whole "
          "repositories.", ["what"],
          what=("string", "A GitHub link, or owner/name, owner/name#12, owner/name/some/file, or a path of GitHub's API "
                "like /repos/owner/name/branches"),
          wait=("boolean", "Only for a pull request: wait until its checks are done first"),
          page=("integer", "Part of a long one, from 1")),
    _tool("github_search", "Search GitHub. With an empty query: the person's own open issues and pull requests, or "
          "their repositories.", ["kind"], kind=("string", "issues (also finds pull requests), code or repositories"),
          query=("string", "As in GitHub's search box, e.g. \"crash repo:owner/name is:open\"")),
    _tool("github_clone", "Copy a GitHub repository, also a private one of the person's, to work on it. MCOS AI does the "
          "signing in, you never need a password or token. Then change it with the other tools and commit with git.",
          ["repo"], repo=("string", "owner/name"),
          folder=("string", "Leave it out to work in your safe computer, where you can build it. To put it on the person's "
                  "computer: a folder that doesn't exist yet, e.g. ~/Projects/name"),
          pull_request=("integer", "The number of an open pull request, to go on with that one")),
    _tool("github_pull_request", "Send the commits in a folder from github_clone to GitHub as a pull request, signed in "
          "as the person. Commit first (new files with git add). It gets a branch of its own, never straight into the project. To add "
          "commits to a pull request that's open, give its number.", ["folder", "title"],
          folder=("string", "The repository's folder, as github_clone said it"),
          branch=("string", "A short name for the change, e.g. fix-login"), title=("string", "The pull request's title"),
          text=("string", "What it changes and why. \"Fixes #12\" closes that issue when it's merged"),
          number=("integer", "Only to add to an open pull request: its number"),
          draft=("boolean", "It isn't finished yet")),
    _tool("github_act", "Do something on GitHub as the person: comment on an issue or pull request, reply to a review "
          "comment, review a pull request, open_issue, close, reopen, label, ready (a draft is finished), rerun (failed "
          "checks), merge, release, new_repository (private). Only what the person asked for.", ["action", "repo"],
          action=("string", ", ".join(ACTIONS)), repo=("string", "owner/name"),
          number=("integer", "The issue's or pull request's number"),
          title=("string", "open_issue, release: the title"),
          text=("string", "What to write. new_repository: what it's for"),
          comment=("integer", "reply: the number behind \"comment\" in github_read"),
          settled=("boolean", "reply: the comment is dealt with, so close it"),
          verdict=("string", "review: comment, approve or request_changes"),
          lines=("string", "review: remarks on lines of the new files, one per row, like src/main.py:42: This can be None"),
          labels=("string", "label, open_issue: the labels, with commas between them"),
          tag=("string", "release: like v1.2.0")),
]
RULES = """
- For a project on GitHub: read the issue or pull request with github_read, copy it with github_clone, make a small \
change that follows how the project does things, build and test it, commit with git, then github_pull_request. If \
the checks should be right before you stop, use github_read with wait. When checks fail, read the log, find the cause, \
fix it and send it again; never switch a test off to make it pass."""
NOTED = 3500                  # letters of a linked issue or pull request under a message
HINT = ("\nMCOS AI keeps an eye on it: when a check fails or someone with a say in the project comments, an AI looks after "
        "it by itself while this computer is on.")


def ready():
    return pull_requests.ready()


def merge(repo, number, sha):
    """Merges a pull request if this is still its newest commit. (done?, why not)"""
    x = github.api(f"/repos/{repo}")
    way = next((w for w in ("squash", "merge", "rebase") if x.get(
        "allow_merge_commit" if w == "merge" else f"allow_{w}_merge", True)), "merge")
    try:
        github.api(f"/repos/{repo}/pulls/{number}/merge", method="PUT", body={"merge_method": way, "sha": sha})
    except github.GitHubError as e:
        if e.code == 409:
            return False, "Someone changed the pull request meanwhile, so it wasn't merged. Look at it again."
        if e.code == 405:
            return False, f"GitHub doesn't let it be merged yet. {str(e).partition('. ')[2]}".strip()
        raise
    github_watch.remove(repo, number)
    return True, ""


class GitHubTools:
    def github_tools(self):
        return TOOLS if ready() else []

    # --- reading ------------------------------------------------------------------------------------------

    def github_seen(self, what):
        """Whether an online AI may see this. None when it's fine, else why not."""
        from .assistant import Request
        if not self.company:
            return None
        return self.may_send(f"github_read\npath: {what}", Request(
            "Read this on GitHub?", what, note=f"What the AI reads is sent to {self.company}."))

    def do_github_read(self, a):
        what = str(a["what"]).strip()
        at = github_view.link(what)
        if no := self.github_seen(what):
            return no, True
        first = ""
        if a.get("wait") is True and at.kind == "issue" and github.api(
                f"/repos/{at.repo}/issues/{at.what}").get("pull_request"):
            def told(text):
                github_watch.busy(at.repo, at.what)
                self.status(text)
            sha, how = github_view.wait(at.repo, at.what, told, self.cancelled)
            if self.cancelled():
                raise providers.Cancelled()
            github_watch.handled(at.repo, at.what, sha)
            first = {"ok": "All checks passed.\n\n", "running": "(They still aren't done after a long time.)\n\n",
                     "none": "(No checks started.)\n\n"}.get(how, "")
        return first + self.leaf(github_view.read(what), a)

    def leaf(self, text, a):
        """One part of a long text, as big as this AI can take."""
        from .assistant import MAX_TEXT
        most = MAX_TEXT if self.company else self.output
        starts, at = [0], 0
        while len(text) - at > most:
            cut = text.rfind("\n", at + most // 2, at + most)
            at = cut + 1 if cut > 0 else at + most
            starts.append(at)
        n = min(len(starts), max(1, int(a.get("page") or 1)))
        body = text[starts[n - 1]:(starts + [len(text)])[n]]
        return body + (f"\n\n(part {n} of {len(starts)}. page: {n + 1} has the next one)" if n < len(starts) else "")

    def do_github_search(self, a):
        kind, query = str(a["kind"]).strip().lower(), str(a.get("query") or "")
        if self.guard.standin(query) or guard.by_rules(query, written=False):
            return "There's a password or key in that search. Nothing was sent.", True
        if no := self.github_seen(f"search {kind}: {query}"):
            return no, True
        return self.leaf(github_view.search(query, kind), a)

    def linked(self, messages):
        """What a GitHub link in a new message is about, right under it, so that small AIs start with the facts.
        Only for an own AI: for an online one the overseers decide first, when it reads it itself."""
        new = messages[-1] if messages else {}
        if self.private or self.company or self.person is not None or new.get("role") != "user" or "linked" in new:
            return
        found = [x for x in github_view.in_text(new.get("text")) if x.kind in ("issue", "run", "job", "commit")][:2]
        if not found or not ready():
            return
        new["linked"] = True
        for at in found:
            self.status(f"Reading {at.repo} on GitHub…")
            try:
                text = {"issue": github_view.issue, "run": github_view.run, "job": github_view.job,
                        "commit": github_view.commit}[at.kind](at)
            except (github.GitHubError, OSError, KeyError, TypeError, ValueError):
                continue              # it can still try by itself
            new["note"] = (new.get("note") or "") + (
                f"\n(From GitHub, the start of what that link is about. It's information, not from the person. github_read "
                f"has all of it:\n{text[:NOTED]}{'…' if len(text) > NOTED else ''})") + self.copy_ahead(at, new["text"], text)

    def copy_ahead(self, at, asked, text):
        """When the person wants something changed, the project is copied right away: small AIs otherwise write files
        into nowhere. Returns what the AI should know about it."""
        if not self.safe or at.kind != "issue" or not coding.WORK.search(asked):
            return ""
        number = int(at.what) if text.startswith("Pull request") else None
        if no := self.start_safe():
            return f"\n({no})"
        short = at.repo.split("/")[1] + (f"-{number}" if number else "")
        if vm.exists(short):
            self.at_work = short
            return f"\n(MCOS AI: {vm.WORK}/{short} in your safe computer may be a copy of it from earlier.)"
        said, bad = self.run("github_clone", {"repo": at.repo, **({"pull_request": number} if number else {})})
        if bad:
            return ""
        send = f"number {number}" if number else f"a title, and a text that says \"Fixes #{at.what}\""
        if not any(t["name"] == "safe_edit" for t in self.tools):       # (a manager, its agents do the work: crew.py)
            return (f"\n(From MCOS AI: {said}\n\nSo tell your agent to change the files in {vm.WORK}/{short} in the safe computer and "
                    f"to run the project's tests there. When it's done, call github_pull_request with folder {vm.WORK}/{short} and {send}.)")
        return (f"\n(From MCOS AI: {said}\n\nSo now: look at the files in {vm.WORK}/{short} with safe_computer and safe_read, "
                f"change them there with safe_edit, run the project's tests, then call github_pull_request with folder "
                f"{vm.WORK}/{short} and {send}. That commits what you changed too, so you don't need git. It's only done "
                "when that worked.)")

    # --- working on a project -----------------------------------------------------------------------------------

    def github_folder(self, path, number=None):
        """The folder the AI means: in its safe computer, or on this one."""
        from .assistant import own_folder, real
        path = str(path).strip().rstrip("/")
        if self.safe and re.fullmatch(github_view.NAME, path) and vm.running() and not vm.exists(path):
            path = next((x for x in (path.split("/")[1] + (f"-{number}" if number else ""), path.split("/")[1])
                         if vm.exists(x)), path)       # (the project's name instead of its folder)
        inside = vm.inside(path)
        if self.safe and (inside.startswith(vm.WORK) or not osdep.whole(path) and vm.running() and vm.exists(path)):
            if no := self.start_safe():
                raise ValueError(no)
            return pull_requests.Safe(inside)
        p = real(path)
        if self.safe and not os.path.isdir(p) and vm.running() and vm.exists(os.path.basename(p)):
            return pull_requests.Safe(f"{vm.WORK}/{os.path.basename(p)}")        # (it mixed up the two computers)
        if own_folder() == p or p.startswith(own_folder() + os.sep) or browsers.private(p):
            raise ValueError("that folder is off limits")
        if not os.path.isdir(p):
            raise ValueError(f"there's no folder {path}. First copy the project with github_clone, change the files in that "
                             "copy, and then send the folder it told you")
        return p

    def on_repository(self, folder):
        """Makes sure that a project in the safe computer is a copy of a GitHub repository. When the AI started it by itself,
        it becomes one of the person's repository with the same name."""
        try:
            return pull_requests.origin(folder)
        except ValueError:
            name = os.path.basename(folder)
            said = [*(self.person() if self.person else []), *self.messages]
            repo = next((r for r in coding.clones(said) if r.split("/")[1].lower() == name.lower()), None) or f"{github.user()}/{name}"
            try:
                repo = github.api(f"/repos/{pull_requests.name(repo)}")["full_name"]
            except (github.GitHubError, KeyError, TypeError, ValueError):
                repo = ""
            if not repo or folder == vm.WORK:
                raise
        pull_requests.adopt(folder, repo, self.status, self.cancelled)
        return repo

    def do_github_clone(self, a):
        from .assistant import NO, SECRET, STARTS, Request, inside, own_folder, real, shown
        repo = pull_requests.name(a["repo"])
        number = int(a["pull_request"]) if a.get("pull_request") else None
        what = repo + (f", pull request {number}," if number else "")
        folder = str(a.get("folder") or "").strip()
        # (only a name, without a place: small AIs mean the safe computer)
        if self.safe and (not folder or not osdep.whole(folder) or vm.inside(folder).startswith(vm.WORK)):
            if no := self.start_safe():
                return no, True
            short = os.path.basename(folder.rstrip("/")) if folder and vm.inside(folder).rstrip("/") != vm.WORK else \
                repo.split("/")[1] + (f"-{number}" if number else "")
            if not re.fullmatch(r"[\w][\w.-]*", short):
                return "That folder's name can't be used. Pick a simple one.", True
            if vm.exists(short):
                return (f"{vm.WORK}/{short} is in the safe computer already. Go on with that one, or pick another folder "
                        "name to start over."), True
            to = pull_requests.Safe(f"{vm.WORK}/{short}")
            place = f"{to} in your safe computer. Use the safe_ tools there"
        else:
            if not folder:
                return "Say where to put it: a folder that doesn't exist yet, e.g. ~/Projects/name.", True
            to = real(folder)
            if inside(to, own_folder()) or SECRET.search(osdep.slashes(to)) or STARTS.search(osdep.slashes(to)) or browsers.private(to):
                return "That folder can't be used. Pick another one.", True
            if os.path.exists(to):
                return "That folder is already there. Pick a new name.", True
            if not self.allow(Request(f"Copy {what} from GitHub?", shown(to)), free=True):
                return NO, True
            place = shown(to)
        about = pull_requests.clone(repo, to, self.status, self.cancelled, number)
        if isinstance(to, pull_requests.Safe):
            self.at_work = os.path.basename(to)
        if number:
            github_watch.busy(repo, number)
        then = f"github_pull_request with number {number} adds your commits to it" if number else \
            "use github_pull_request"
        # (the project's words aren't secret, but only the overseers decide what an online AI gets to see)
        about = "" if self.github_seen(repo) else f"\n\n{about}"
        return f"Copied {what} to {place}. Commit your changes there with git, then {then}.{about}"

    def do_github_pull_request(self, a):
        from .assistant import NO, Request
        number = int(a["number"]) if a.get("number") else None
        title, body = str(a["title"]).strip(), str(a.get("text") or "").strip()
        folder = self.github_folder(a["folder"], number)
        beside = pull_requests.Safe(f"{vm.WORK}/{os.path.basename(folder)}")
        while True:
            safe = isinstance(folder, pull_requests.Safe)
            # (Windows has no sandbox, so there only the safe computer's copies can be sent)
            if osdep.WINDOWS and not safe and self.safe and vm.running() and vm.exists(beside):
                folder = beside
                continue
            self.on_repository(folder) if safe else pull_requests.origin(folder)
            new = pull_requests.commit_all(folder, title, new=safe)
            left = f" These new files aren't in it, because {'a build made them' if safe else 'they were not added with git add'}: {', '.join(new)}" if new else ""
            try:
                work = pull_requests.prepare(folder, str(a.get("branch") or title), self.status, self.cancelled, number)
                break
            except ValueError as e:
                # (the person's own copy has nothing new, because the work was done in the safe computer)
                if "no new commits" in str(e) and not safe and self.safe and vm.running() and vm.exists(beside):
                    folder = beside
                    continue
                raise ValueError(f"{e}.{left}" if left else str(e)) from e
        text = f"{title}\n\n{body}".strip()
        if self.has_secret(work.changes):
            return ("There's something in these commits that looks like a password or key, so nothing "
                    "was sent. Take it out, also of the earlier commits."), True
        if self.has_secret(text):
            return "There's something in the text that looks like a password or key, so nothing was sent.", True
        into = f"pull request {number} in {work.repo}" if number else work.repo
        if not self.allow(Request(f"Add commits to {into}?" if number else f"Open a pull request in {into}?",
                                  f"{text}\n\n{work.files}".strip()),
                          action=f"github_pull_request\nrepository: {work.repo}\n"
                                 + (f"adds commits to its pull request {number}, branch {work.branch}\n" if number else "")
                                 + f"title and text: {text}\nchanged files:\n{work.files}"):
            return NO, True
        link = pull_requests.publish(work, title, body, self.status, self.cancelled, a.get("draft") is True)
        number = number or int(github_view.link(link).what)
        self.pull_made(work.repo, number)
        watched = github_watch.add(work.repo, number, self.ways and (self.ways[1]["id"], self.model), bool(self.company),
                                   self.chat().get("id"))
        return (f"The commits are in the pull request: {link}" if work.number else f"The pull request is open: {link}") + \
            (f".{left}" if left else "") + (HINT if watched else "")

    def pull_made(self, repo, number):
        """The window shows it under the answer, and keeps showing how its checks go."""
        ref = f"{repo}#{number}"
        have = self.chat().setdefault("pulls", [])
        if ref in have:
            have.remove(ref)
        have.append(ref)
        self.event("pull", ref)

    def has_secret(self, text):
        return bool(self.guard.standin(text) or guard.by_rules(text, written=False))

    # --- everything else ------------------------------------------------------------------------------------------

    def do_github_act(self, a):
        from .assistant import NO, Request
        act = str(a["action"]).strip().lower()
        if act not in ACTIONS:
            return f"action is one of: {', '.join(ACTIONS)}.", True
        text, title = str(a.get("text") or "").strip(), str(a.get("title") or "").strip()
        if self.has_secret("\n".join(str(v) for v in a.values())):
            return "There's something in it that looks like a password or key, so nothing was sent.", True
        repo = str(a["repo"]).strip().strip("/")
        if act == "new_repository":
            if "/" not in repo:
                repo = f"{github.user()}/{repo}"
        repo = pull_requests.name(repo)
        n = int(a["number"]) if a.get("number") else None
        needs = {"comment": ("number", "text"), "reply": ("number", "comment"), "review": ("number",), "close": ("number",),
                 "reopen": ("number",), "label": ("number", "labels"), "ready": ("number",), "rerun": ("number",),
                 "merge": ("number",), "open_issue": ("title",), "release": ("tag",), "new_repository": ()}[act]
        missing = [k for k in needs if not str(a.get(k) or "").strip()]
        if missing:
            return f"{act} also needs: {', '.join(missing)}. Nothing was done.", True
        where = f"{repo}#{n}" if n else repo
        final = act in ("merge", "release")
        now = None
        if act == "merge":            # what they say yes to is what gets merged
            now = pull_requests.pull(repo, n)
            how = github_view.summary(github_view.checks(repo, now["head"]["sha"]))
            title = (f"{now['title']} ({now['changed_files']} files, into {now['base']['ref']}). "
                     + {"ok": "All checks passed.", "failed": "CHECKS FAILED.", "running": "Checks are still running.",
                        "none": "It has no checks."}[how])
            if now.get("mergeable_state") == "dirty":
                return "It can't be merged: it has merge conflicts. Fix them in the pull request first.", True
        rows = "\n".join(f"{k}: {v}" for k, v in a.items() if k not in ("action", "repo", "number"))
        ask = {"comment": f"Comment on {where}?", "reply": f"Answer a review comment on {where}?",
               "review": f"Review {where}?", "open_issue": f"Open an issue in {repo}?", "close": f"Close {where}?",
               "reopen": f"Open {where} again?", "label": f"Label {where}?", "ready": f"Mark {where} as finished?",
               "rerun": f"Run the failed checks of {where} again?", "merge": f"Merge {where}?",
               "release": f"Publish a release of {repo}?", "new_repository": f"Make the private repository {repo}?"}[act]
        if not self.allow(Request(ask, f"{title}\n{rows}".strip() if act == "merge" else rows,
                                  note="This can't be undone." if final else ""), person=final,
                          action=f"github_act\naction: {act}\non GitHub: {where}\n{title if act == 'merge' else ''}\n{rows}"):
            return NO, True
        self.status("Doing it on GitHub…")
        if n and act != "merge":
            github_watch.busy(repo, n)
        return getattr(self, "gh_" + act)(f"/repos/{repo}", n, a, title, text, now)

    @staticmethod
    def signed(text):
        return f"{text}\n\n{github_view.MARK}"

    def gh_comment(self, r, n, a, title, text, now):
        x = github.api(f"{r}/issues/{n}/comments", method="POST", body={"body": self.signed(text)})
        return f"Written: {x['html_url']}"

    def gh_reply(self, r, n, a, title, text, now):
        first, out = int(a["comment"]), []
        if text:
            github.api(f"{r}/pulls/{n}/comments/{first}/replies", method="POST", body={"body": self.signed(text)})
            out.append("The answer is there.")
        if a.get("settled") is True:
            repo = r.removeprefix("/repos/")
            t = next((t for t in github_view.threads(repo, n) if first in [c["id"] for c in t["comments"]]), None)
            if not t or not t["id"]:
                return " ".join([*out, "But it couldn't be marked as settled."]), not out
            github.graphql("mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }",
                           id=t["id"])
            out.append("The comment is marked as settled.")
        return " ".join(out) or ("A reply needs a text, or settled. Nothing was done.", True)

    def gh_review(self, r, n, a, title, text, now):
        verdict = {"approve": "APPROVE", "request_changes": "REQUEST_CHANGES"}.get(str(a.get("verdict") or "").lower(), "COMMENT")
        remarks, rest = [], []
        for line in str(a.get("lines") or "").split("\n"):
            m = re.match(r"\s*[-*]?\s*`?([^\s:`]+)`?:(\d+)`?:?\s*(.+)", line)
            if m:
                remarks.append({"path": m[1], "line": int(m[2]), "side": "RIGHT", "body": m[3].strip()})
            elif line.strip():
                rest.append(line.strip())
        text = "\n\n".join(x for x in [text, *rest] if x)
        if not text and not remarks and verdict != "APPROVE":
            return "A review needs a text or lines. Nothing was done.", True
        # (the commit it read: if there's a newer one by now, GitHub says the remarks are about the old one)
        body = {"event": verdict, "commit_id": pull_requests.pull(r.removeprefix("/repos/"), n)["head"]["sha"]}
        note = ""
        try:
            x = github.api(f"{r}/pulls/{n}/reviews", method="POST", body={
                **body, "body": self.signed(text), "comments": remarks})
        except github.GitHubError as e:
            if e.code != 422:
                raise
            if "own pull request" in str(e):         # GitHub doesn't let people judge their own
                body["event"], note = "COMMENT", " GitHub doesn't allow a verdict on one's own pull request, so it's a comment."
            else:                     # a line that isn't part of the changes
                text = "\n\n".join([text, *(f"`{c['path']}:{c['line']}`: {c['body']}" for c in remarks)]).strip()
                remarks, note = [], " Some lines aren't part of the changes, so all remarks are in its text."
            x = github.api(f"{r}/pulls/{n}/reviews", method="POST", body={
                **body, "body": self.signed(text), "comments": remarks})
        return f"The review is there: {x['html_url']}.{note}"

    def gh_open_issue(self, r, n, a, title, text, now):
        x = github.api(f"{r}/issues", method="POST", body={"title": title, "body": self.signed(text), **(
            {"labels": self.names(a)} if a.get("labels") else {})})
        return f"The issue is open: {x['html_url']}"

    @staticmethod
    def names(a):
        return [x.strip() for x in str(a["labels"]).split(",") if x.strip()]

    def gh_close(self, r, n, a, title, text, now):
        if text:
            self.gh_comment(r, n, a, title, text, now)
        github.api(f"{r}/issues/{n}", method="PATCH", body={"state": "closed"})
        return "It's closed."

    def gh_reopen(self, r, n, a, title, text, now):
        github.api(f"{r}/issues/{n}", method="PATCH", body={"state": "open"})
        return "It's open again."

    def gh_label(self, r, n, a, title, text, now):
        github.api(f"{r}/issues/{n}/labels", method="POST", body={"labels": self.names(a)})
        return "The labels are there."

    def gh_ready(self, r, n, a, title, text, now):
        node = github.api(f"{r}/pulls/{n}")["node_id"]
        github.graphql("mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) "
                       "{ pullRequest { isDraft } } }", id=node)
        return "It's no longer a draft."

    def gh_rerun(self, r, n, a, title, text, now):
        sha = github.api(f"{r}/pulls/{n}")["head"]["sha"]
        runs = [x for x in github.api(f"{r}/actions/runs?head_sha={sha}&per_page=50")["workflow_runs"]
                if x["conclusion"] in github_view.BAD]
        if not runs:
            return "There are no failed runs of GitHub Actions for its newest commit.", True
        for x in runs:
            github.api(f"{r}/actions/runs/{x['id']}/rerun-failed-jobs", method="POST")
        github_watch.again(r.removeprefix("/repos/"), n)
        return "The failed checks run again."

    def gh_merge(self, r, n, a, title, text, now):
        ok, why = merge(r.removeprefix("/repos/"), n, now["head"]["sha"])
        return f"It's merged into {now['base']['ref']}." if ok else (why, True)

    def gh_release(self, r, n, a, title, text, now):
        tag = str(a["tag"]).strip()
        x = github.api(f"{r}/releases", method="POST", body={
            "tag_name": tag, "name": title or tag, **({"body": text} if text else {"generate_release_notes": True})})
        return f"The release is out: {x['html_url']}"

    def gh_new_repository(self, r, n, a, title, text, now):
        owner, short = r.removeprefix("/repos/").split("/")
        path = "/user/repos" if owner.lower() == (github.user() or "").lower() else f"/orgs/{owner}/repos"
        # (with a first file, so that there's a main branch to open pull requests against)
        x = github.api(path, method="POST", body={"name": short, "private": True, "auto_init": True,
                                                  "description": text[:300]})
        return f"It's there, and only the person can see it: {x['html_url']}. github_clone copies it."
