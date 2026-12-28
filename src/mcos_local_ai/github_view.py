# SPDX-License-Identifier: GPL-3.0-or-later
"""What's behind a GitHub link, as text an AI can work with. A pull request comes with everything
that decides whether it's done: its checks with the end of the logs of the failed ones, the review
comments that aren't settled yet, and the changes with their line numbers. GitHub's own API spreads
that over a dozen addresses, and small AIs don't find them."""

import base64
import collections
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import zipfile

from . import github

NAME = r"[\w.-]+/[\w.-]+"
Link = collections.namedtuple("Link", "kind repo what more")
IN_TEXT = re.compile(rf"https?://(?:www\.)?github\.com/{NAME}[^\s<>()\[\]\"'`]*|(?<![\w/.-]){NAME}#\d+\b")
# (a job that ran out of time is "cancelled", and GitHub counts it as failed too)
BAD = ("failure", "cancelled", "timed_out", "startup_failure", "action_required", "error")
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
MARK = "<!-- mcos-ai -->"           # at the end of everything MCOS AI writes on GitHub
LOG_LINES = 70
LOGS = 4                      # so many failed checks are shown with their log


def _repo(text):
    if not re.fullmatch(NAME, text) or ".." in text or text.split("/")[0] in (".", "-"):
        raise ValueError("a repository is written like owner/name")
    return text


def link(text):
    """What a link (or owner/name, or owner/name#12, or a path of the API) means."""
    text = str(text).strip().strip("<>")
    if m := re.fullmatch(rf"({NAME})#(\d+)", text):
        return Link("issue", _repo(m[1]), m[2], "")
    if re.match(r"https://api\.github\.com/|/", text):
        return Link("api", "", api_path(text), "")
    m = re.match(r"(?:https?://)?(?:www\.)?github\.com/(.+)", text)
    path = m[1] if m else text
    path, _, anchor = path.partition("#")
    path = urllib.parse.unquote(path.partition("?")[0]).strip("/")
    bits = path.split("/")
    if len(bits) < 2:
        raise ValueError("write a GitHub link, or owner/name, or owner/name#12")
    repo, bits = _repo("/".join(bits[:2]).removesuffix(".git")), bits[2:]
    if not bits:
        return Link("repo", repo, "", "")
    kind, rest = bits[0], bits[1:]
    if kind in ("issues", "pull", "pulls") and rest and rest[0].isdigit():
        return Link("issue", repo, rest[0], anchor)
    if kind in ("issues", "pulls") and not rest:
        return Link("list", repo, kind, "")
    if kind == "actions" and len(rest) >= 2 and rest[0] == "runs" and rest[1].isdigit():
        if "job" in rest[2:-1] and rest[-1].isdigit():
            return Link("job", repo, rest[-1], "")
        return Link("run", repo, rest[1], "")
    if kind in ("blob", "tree", "raw") and rest:
        return Link("file", repo, "/".join(rest[1:]), rest[0])
    if kind in ("commit", "commits") and rest and re.fullmatch(r"[0-9a-f]{7,64}", rest[-1]):
        return Link("commit", repo, rest[-1], "")
    if kind == "releases":
        return Link("releases", repo, "/".join(rest[1:]) if rest[:1] == ["tag"] else "", "")
    if not m:                              # owner/name/some/file
        return Link("file", repo, "/".join(bits), "")
    raise ValueError("this kind of GitHub link can't be read here. Use its path in GitHub's API, like "
                     f"/repos/{repo}/...")


def api_path(path):
    """An address of GitHub's API that's only about projects, or ValueError."""
    path = path.strip().removeprefix(github.API)
    path = path if path.startswith("/") else "/" + path
    if not re.match(r"/(repos/[\w.-]+/[\w.-]+(/|\?|$)|search/|user/repos(\?|$))", path) or \
            ".." in path or re.search(r"[\s#]", path):
        raise ValueError("only paths like /repos/owner/name/issues can be read")
    return path


def read(text):
    """Everything about it as one text. What matters most comes first."""
    at = link(text)
    return {"issue": issue, "repo": repo, "api": plain, "list": listing, "run": run, "job": job, "file": file,
            "commit": commit, "releases": releases}[at.kind](at)


def in_text(text):
    """The GitHub links in what a person wrote."""
    out = []
    for m in IN_TEXT.finditer(text or ""):
        try:
            at = link(m.group().rstrip(".,;:!?"))
        except ValueError:
            continue
        if at not in out:
            out.append(at)
    return out


# --- issues and pull requests ----------------------------------------------------------------------------

def who(x):
    return ((x or {}).get("user") or {}).get("login") or "someone"


def day(when):
    return str(when or "")[:16].replace("T", " ")


def words(text):
    return re.sub(r"<!--.*?-->", "", text or "", flags=re.S).replace("\r\n", "\n").strip()


def _said(x):
    return f"{who(x)}, {day(x.get('created_at') or x.get('submitted_at'))}:\n{words(x.get('body')) or '(no text)'}"


def issue(at):
    r = f"/repos/{at.repo}"
    i = github.api(f"{r}/issues/{at.what}")
    if i.get("pull_request"):
        return pull(at)
    labels = ", ".join(x["name"] for x in i.get("labels") or [])
    out = [f"Issue {at.repo}#{at.what}: {i['title']}\n{i['state']}, by {who(i)}, {day(i['created_at'])}"
           + (f"\nLabels: {labels}" if labels else ""), words(i.get("body")) or "(no text)"]
    if i.get("comments"):
        out += ["Comment by " + _said(c) for c in github.pages(f"{r}/issues/{at.what}/comments")]
    return "\n\n".join(out)


def pull(at):
    r = f"/repos/{at.repo}"
    p = github.api(f"{r}/pulls/{at.what}")
    head = p["head"]
    state = "merged" if p.get("merged") else p["state"] + (", a draft" if p.get("draft") else "")
    out = [f"Pull request {at.repo}#{at.what}: {p['title']}\n{state}, by {who(p)}, from "
           f"{(head.get('repo') or {}).get('full_name') or 'a deleted copy'}, branch {head['ref']}, into {p['base']['ref']}\n"
           f"{p['commits']} commits, {p['changed_files']} files, +{p['additions']} -{p['deletions']}, "
           f"newest commit {head['sha'][:10]}"]
    if p["state"] == "open" and p.get("mergeable_state") == "dirty":
        out.append(f"IT HAS MERGE CONFLICTS with {p['base']['ref']}.")
    out.append(words(p.get("body")) or "(no description)")
    out.append(checks_text(at.repo, head["sha"], p["state"] == "open"))
    threads = review_comments(at.repo, at.what)
    if threads:
        out.append("REVIEW COMMENTS that aren't settled:\n\n" + "\n\n".join(threads))
    for x in github.pages(f"{r}/pulls/{at.what}/reviews"):
        if words(x.get("body")) or x["state"] in ("APPROVED", "CHANGES_REQUESTED"):
            out.append(f"Review ({x['state'].lower().replace('_', ' ')}) by {_said(x)}")
    out += ["Comment by " + _said(c) for c in github.pages(f"{r}/issues/{at.what}/comments")]
    out.append("CHANGES (with the line numbers of the new files):\n\n" + changes(github.pages(f"{r}/pulls/{at.what}/files")))
    return "\n\n".join(out)


THREADS = """query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $number) { reviewThreads(last: 100) { nodes { id isResolved isOutdated path line
    comments(first: 50) { nodes { databaseId } } } } } } }"""


def threads(repo_, number):
    """[{id, settled, outdated, comments: [as GitHub's API has them]}], the oldest first."""
    rows, by = github.pages(f"/repos/{repo_}/pulls/{number}/comments"), {}
    for c in rows:
        by.setdefault(c.get("in_reply_to_id") or c["id"], []).append(c)
    known = {}
    if rows:
        owner, name = repo_.split("/")
        try:
            got = github.graphql(THREADS, owner=owner, name=name, number=int(number))
            for t in got["repository"]["pullRequest"]["reviewThreads"]["nodes"]:
                for c in t["comments"]["nodes"][:1]:
                    known[c["databaseId"]] = t
        except (github.GitHubError, KeyError, TypeError):
            pass                      # (then all of them count as open)
    return [{"id": (known.get(first) or {}).get("id"), "first": first, "comments": cs,
             "settled": bool((known.get(first) or {}).get("isResolved")),
             "outdated": cs[0].get("line") is None} for first, cs in by.items()]


def review_comments(repo_, number):
    out = []
    for t in threads(repo_, number):
        if not t["settled"]:
            c = t["comments"][0]
            where = f"{c['path']}:{c.get('line') or c.get('original_line') or '?'}"
            out.append(f"[comment {t['first']}] {where}{' (the code changed since)' if t['outdated'] else ''}\n"
                       + "\n".join(_said(x) for x in t["comments"]))
    return out


def changes(files):
    out = []
    for f in files:
        name = f["filename"] + (f" (was {f['previous_filename']})" if f.get("previous_filename") else "")
        out.append(f"{name}: {f['status']}, +{f['additions']} -{f['deletions']}\n"
                   + (numbered(f["patch"]) if f.get("patch") else "(not shown: too big, or not text)"))
    return "\n\n".join(out) or "(none)"


def numbered(patch):
    """A patch where every line of the new file has its number: what a review comment needs."""
    out, n = [], 0
    for line in patch.split("\n"):
        if m := re.match(r"@@ -\S+ \+(\d+)\S* @@(.*)", line):
            n = int(m[1])
            out.append(f"…{m[2]}")
        elif line.startswith("-"):
            out.append(f"     - {line[1:]}")
        elif not line.startswith("\\"):
            out.append(f"{n:>5}{'+' if line.startswith('+') else ' '} {line[1:]}")
            n += 1
    return "\n".join(out)


# --- checks -------------------------------------------------------------------------------------------------

def checks(repo_, sha):
    """[{name, state: "running", "ok" or "failed", id, job, url, about}] of a commit. Only the newest try
    of each counts."""
    r, out = f"/repos/{repo_}/commits/{sha}", []
    # (the cancelled ones last: they often just followed the one that really failed)
    for c in sorted(github.pages(f"{r}/check-runs", key="check_runs"), key=lambda c: c["conclusion"] == "cancelled"):
        actions = (c.get("app") or {}).get("slug") == "github-actions"
        o = c.get("output") or {}
        out.append({"name": c["name"], "id": c["id"], "job": c["id"] if actions else None,
                    "state": "running" if c["status"] != "completed" else "failed" if c["conclusion"] in BAD else "ok",
                    "url": c.get("details_url") or c.get("html_url") or "",
                    "about": "\n".join(x for x in (o.get("title"), o.get("summary"), o.get("text")) if x)})
    for s in (github.api(f"{r}/status") or {}).get("statuses") or []:
        out.append({"name": s["context"], "id": None, "job": None, "url": s.get("target_url") or "",
                    "state": "running" if s["state"] == "pending" else "failed" if s["state"] in BAD else "ok",
                    "about": s.get("description") or ""})
    return out


def summary(rows):
    """"failed", "running", "ok" or "none"."""
    states = {c["state"] for c in rows}
    return next((s for s in ("failed", "running", "ok") if s in states), "none")


def checks_text(repo_, sha, logs=True):
    rows = checks(repo_, sha)
    if not rows:
        return "CHECKS: there are none for the newest commit."
    by = {s: [c for c in rows if c["state"] == s] for s in ("failed", "running", "ok")}
    out = "CHECKS: " + ", ".join(f"{len(by[s])} {t}" for s, t in (("failed", "FAILED"), ("running", "still running"),
                                                                  ("ok", "passed")) if by[s])
    if by["running"]:
        out += "\nStill running: " + ", ".join(c["name"] for c in by["running"][:20])
    for n, c in enumerate(by["failed"]):
        out += f"\n\nFAILED: {c['name']} ({c['url']})\n"
        out += "\n".join(failure(repo_, c)) if logs and n < LOGS else "(read its link for the log)"
    return out


def failure(repo_, c):
    """Why a check failed: the end of its log, or what its app says."""
    out = []
    if c["id"]:
        try:
            for a in github.api(f"/repos/{repo_}/check-runs/{c['id']}/annotations?per_page=30"):
                if a.get("annotation_level") == "failure" and a.get("path") != ".github":
                    out.append(f"{a.get('path')}:{a.get('start_line')}: {a.get('message')}")
        except github.GitHubError:
            pass
    if c["job"]:
        try:
            return out + [log_end(github.api(f"/repos/{repo_}/actions/jobs/{c['job']}/logs", raw=str))]
        except github.GitHubError as e:
            out.append(f"(Its log can't be read: {e})")
    return out + [c["about"][-3000:]]


STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.M)
COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def log_end(text, most=LOG_LINES):
    """The part of a job's log that says what went wrong: what came before the step that failed ended,
    and errors further up."""
    lines = COLOUR.sub("", STAMP.sub("", text.replace("\r\n", "\n"))).split("\n")
    ends = [n for n, line in enumerate(lines) if line.startswith("##[error]")]
    end = next((n for n in ends if "Process completed with exit code" in lines[n]), ends[-1] if ends else len(lines) - 1)
    # the step began here: what's before belongs to steps that worked
    began = max((n for n in range(end) if lines[n].startswith("##[group]Run ")), default=0)
    first = min(end, max(began + bool(began), end - most))
    early = [line for line in lines[began:first] if ERROR.search(line)][:15]
    step = lines[began].removeprefix("##[group]") if lines[began].startswith("##[group]") else ""
    return "\n".join(([f"Step: {step[:200]}"] if step else []) + (["Errors further up:", *(x[:300] for x in early), "…"] if early else [])
                     + [x.replace("##[error]", "ERROR: ")[:600] for x in lines[first:end + 1] if x != "##[endgroup]"])


ERROR = re.compile(r"\berror\b[:\[ ]|\bFAIL(?:ED)?\b|Exception\b|\bpanicked\b|undefined reference", re.I)


def run(at):
    r = f"/repos/{at.repo}/actions/runs/{at.what}"
    x = github.api(r)
    out = [f"Run of \"{x['name']}\" in {at.repo}: {x.get('conclusion') or x['status']}, branch {x['head_branch']}, commit "
           f"{x['head_sha'][:10]}"]
    jobs = github.pages(f"{r}/jobs", key="jobs")
    out.append("\n".join(f"{j['name']}: {j.get('conclusion') or j['status']}" for j in jobs))
    bad = sorted((j for j in jobs if j.get("conclusion") in BAD), key=lambda j: j["conclusion"] == "cancelled")
    for n, j in enumerate(bad):
        out.append(f"FAILED: {j['name']} ({j['html_url']})\n" + (
            "(It never started, so there's no log: GitHub had no machine for it, or it was cancelled before.)"
            if j.get("runner_id") == 0 else _job_log(at.repo, j["id"]) if n < LOGS else ""))
    return "\n\n".join(out)


def _job_log(repo_, jid):
    try:
        return log_end(github.api(f"/repos/{repo_}/actions/jobs/{jid}/logs", raw=str))
    except github.GitHubError as e:
        return f"(Its log can't be read: {e})"


def job(at):
    j = github.api(f"/repos/{at.repo}/actions/jobs/{at.what}")
    return (f"Job \"{j['name']}\" in {at.repo}: {j.get('conclusion') or j['status']}\n"
            + "\n".join(f"{s['name']}: {s.get('conclusion') or s['status']}" for s in j.get("steps") or [])
            + "\n\n" + _job_log(at.repo, at.what))


# --- the rest -----------------------------------------------------------------------------------------------

def content(repo_, path, ref=""):
    got = github.api(f"/repos/{repo_}/contents{'/' * bool(path)}{urllib.parse.quote(path)}"
                     + (f"?ref={urllib.parse.quote(ref, safe='')}" if ref else ""))
    if isinstance(got, list):
        return "\n".join(f"{x['name']}{'/' if x['type'] == 'dir' else ''}" for x in got)
    raw = base64.b64decode(got.get("content") or "")
    if not raw and got.get("size"):
        raise ValueError("this file is too big to read here. Copy the project with github_clone")
    if b"\0" in raw[:8000]:
        raise ValueError("this isn't a text file")
    return raw.decode("utf-8", "replace")


def file(at):
    return f"{at.repo}/{at.what}{f' ({at.more})' if at.more else ''}:\n\n{content(at.repo, at.what, at.more)}"


def repo(at):
    r = f"/repos/{at.repo}"
    x = github.api(r)
    out = [f"{x['full_name']}: {x.get('description') or '(no description)'}\n"
           f"{'private' if x.get('private') else 'public'}, main branch {x['default_branch']}, "
           f"language {x.get('language') or 'none'}, {x.get('open_issues_count', 0)} open issues and pull requests"
           + (", archived" if x.get("archived") else "")]
    try:
        out.append("Files:\n" + content(at.repo, ""))
        readme = github.api(f"{r}/readme")
        out.append("README:\n" + base64.b64decode(readme.get("content") or "").decode("utf-8", "replace"))
    except (github.GitHubError, ValueError):
        pass                          # it's empty, or has none
    return "\n\n".join(out)


def rows(found):
    return "\n".join(f"{x['repo']}#{x['number']} ({'pull request' if x['pull'] else 'issue'}{', draft' if x['draft'] else ''}) "
                     f"{x['title']} (by {x['by']}, {x['updated'][:10]})" for x in found) or "None."


def _row(i):
    m = re.search(rf"/repos/({NAME})/issues/", i.get("url") or "")
    return {"repo": (i.get("repository") or {}).get("full_name") or (m[1] if m else ""), "number": i["number"],
            "pull": bool(i.get("pull_request")), "draft": bool(i.get("draft")), "title": i["title"], "by": who(i),
            "updated": i.get("updated_at") or "", "node": i.get("node_id"), "url": i.get("html_url"),
            "labels": [x["name"] for x in i.get("labels") or []], "comments": i.get("comments") or 0}


def listing(at):
    got = [_row(i) for i in github.pages(f"/repos/{at.repo}/issues?state=open&sort=updated", 200)]
    return rows([x for x in got if x["pull"] == (at.what == "pulls")])


def everything():
    """The person's open issues and pull requests, in all projects they work on, the newest first."""
    got = github.pages("/issues?filter=all&state=open&sort=updated", 200)
    return [x for x in map(_row, got) if x["repo"]]


def repositories(most=200):
    got = github.pages("/user/repos?sort=pushed&affiliation=owner,collaborator,organization_member", most)
    return [{"name": x["full_name"], "about": x.get("description") or "", "private": bool(x.get("private")),
             "pushed": x.get("pushed_at") or "", "url": x["html_url"], "writes": bool((x.get("permissions") or {}).get("push"))}
            for x in got if not x.get("archived")]


STATES = """query($ids: [ID!]!) { nodes(ids: $ids) { ... on PullRequest { id mergeable reviewDecision
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } } } }"""


def states(nodes):
    """{node id: "failed", "running", "ok", "none" or "conflicts"} for up to 50 pull requests at once."""
    out = {}
    for x in github.graphql(STATES, ids=nodes[:50])["nodes"] if nodes else []:
        if not x:
            continue
        roll = ((x["commits"]["nodes"] or [{}])[0].get("commit") or {}).get("statusCheckRollup") or {}
        out[x["id"]] = "conflicts" if x.get("mergeable") == "CONFLICTING" else {
            "SUCCESS": "ok", "FAILURE": "failed", "ERROR": "failed", "PENDING": "running",
            "EXPECTED": "running"}.get(roll.get("state"), "none")
    return out


def search(query, kind):
    q = urllib.parse.quote(query)
    if kind == "code":
        got = github.api(f"/search/code?per_page=20&q={q}", accept="application/vnd.github.text-match+json")
        return "\n\n".join(f"{x['repository']['full_name']}/{x['path']}\n" + "\n…\n".join(
            m["fragment"] for m in x.get("text_matches") or []) for x in got["items"]) or "Nothing was found."
    if kind == "repositories":
        if not query.strip():
            return "\n".join(f"{x['name']}{' (private)' if x['private'] else ''}: {x['about']}" for x in repositories())
        got = github.api(f"/search/repositories?per_page=20&q={q}")
        return "\n".join(f"{x['full_name']} ({x['stargazers_count']} stars): {x.get('description') or ''}"
                         for x in got["items"]) or "Nothing was found."
    if kind != "issues":
        raise ValueError("kind is one of: issues, code, repositories")
    if not query.strip():
        return rows(everything())
    return rows([_row(i) for i in github.api(f"/search/issues?per_page=40&advanced_search=true&q={q}")["items"]])


def releases(at):
    r = f"/repos/{at.repo}/releases"
    got = [github.api(f"{r}/tags/{urllib.parse.quote(at.what, safe='')}")] if at.what else github.api(f"{r}?per_page=10")
    return "\n\n".join(f"{x['tag_name']}: {x.get('name') or ''} ({day(x.get('published_at'))}{', a draft' if x.get('draft') else ''})\n"
                       f"{words(x.get('body'))}\nFiles: {', '.join(a['name'] for a in x.get('assets') or []) or 'none'}"
                       for x in got) or "There are none."


def commit(at):
    x = github.api(f"/repos/{at.repo}/commits/{at.what}")
    return (f"Commit {x['sha'][:10]} in {at.repo} by {x['commit']['author']['name']}, {day(x['commit']['author']['date'])}\n"
            f"{x['commit']['message']}\n\n{checks_text(at.repo, x['sha'])}\n\nCHANGES:\n\n{changes(x.get('files') or [])}")


def plain(at):
    got = github.api(at.what)
    return got if isinstance(got, str) else json.dumps(_short(got), ensure_ascii=False, indent=1)


def _short(x):
    """Without the dozens of links and ids that GitHub adds everywhere."""
    if isinstance(x, dict):
        return {k: _short(v) for k, v in x.items()
                if k == "html_url" or not (k.endswith("url") or k in ("node_id", "_links", "gravatar_id",
                                                                      "permissions", "reactions"))}
    return [_short(v) for v in x] if isinstance(x, list) else x


def wait(repo_, number, status, cancelled, minutes=40, pause=20, sleep=time.sleep):
    """Waits until a pull request's checks are done. (sha, summary)"""
    end, none = time.monotonic() + minutes * 60, 0
    while True:
        sha = github.api(f"/repos/{repo_}/pulls/{number}")["head"]["sha"]
        got = checks(repo_, sha)
        s = summary(got)
        left = sum(c["state"] == "running" for c in got)
        none += s == "none"           # (they need a moment to start)
        if not left and s != "none" or none > 3 or time.monotonic() > end:
            return sha, "running" if left else s
        status(f"Waiting for the checks on GitHub… {len(got) - left} of {len(got)} done")
        for _ in range(pause):
            if cancelled():
                return sha, "cancelled"
            sleep(1)


def wait_run(repo_, sha, status=lambda t: None, cancelled=lambda: False, minutes=60, pause=20, sleep=time.sleep):
    """Waits for the GitHub Actions run that a pushed commit started. (its id, "ok", "failed", "running" or
    "none")"""
    end, none = time.monotonic() + minutes * 60, 0
    while True:
        runs = github.api(f"/repos/{repo_}/actions/runs?head_sha={sha}&per_page=20")["workflow_runs"]
        none += not runs
        if runs:
            done = [x for x in runs if x["status"] == "completed"]
            bad = [x for x in done if x["conclusion"] not in ("success", "skipped", "neutral")]
            if len(done) == len(runs) or time.monotonic() > end:
                x = (bad or [x for x in runs if x["status"] != "completed"] or runs)[0]
                return x["id"], "failed" if bad else "ok" if len(done) == len(runs) else "running"
            status("Waiting for GitHub's machines…")
        elif none > 6 or time.monotonic() > end:
            return None, "none"
        for _ in range(pause):
            if cancelled():
                return None, "running"
            sleep(1)


def download(repo_, run_id, folder):
    """Saves what a run made in a folder, each artifact in a folder of its own. Returns the files' paths."""
    out, folder = [], os.path.realpath(folder)
    for a in github.pages(f"/repos/{repo_}/actions/runs/{int(run_id)}/artifacts", key="artifacts"):
        if a.get("expired"):
            continue
        to = os.path.join(folder, re.sub(r"[^\w.-]+", "-", a["name"]).strip(".") or "files")
        with tempfile.TemporaryFile() as f:
            github.api(f"/repos/{repo_}/actions/artifacts/{a['id']}/zip", raw=f)
            with zipfile.ZipFile(f) as z:
                for m in z.infolist():
                    p = os.path.realpath(os.path.join(to, m.filename))
                    if m.is_dir() or not p.startswith(to + os.sep):
                        continue
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with z.open(m) as src, open(p, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    out.append(p)
    return out
