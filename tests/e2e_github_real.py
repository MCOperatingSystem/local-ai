#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads the real GitHub, without changing anything: pull requests with their checks and settled comments,
runs with the logs of failed jobs, files, and a run's artifacts. Run by CI with its own token (GITHUB_TOKEN)."""

import os
import sys
import tempfile

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import github, github_view, pull_requests  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY", "MCOperatingSystem/local-ai")
github.token = lambda: os.environ["GITHUB_TOKEN"]
github.user = lambda: "mcos-ai-test"
github.email = lambda: "mcos-ai-test@users.noreply.github.com"


def show(what, *parts):
    text = github_view.read(what)
    print(f"===== {what}: {len(text)} letters\n{text[:1200]}\n", flush=True)
    for p in parts:
        assert p in text, p
    return text


show(REPO, "README:", "src/")
show(f"{REPO}#37", "merged", "CHECKS: ", "CHANGES", "coding.py")
show(f"https://github.com/{REPO}/blob/main/README.md", "MCOS AI")
show(f"https://github.com/{REPO}/releases", "Files: ")
print(github_view.threads(REPO, 37)[:2])

pulls = github.pages(f"/repos/{REPO}/pulls?state=all", 100)[:20]
states = github_view.states([p["node_id"] for p in pulls])
print("states:", states)
assert states and set(states.values()) & {"ok", "failed", "running"}

# (a job that never got a machine has no log)
for run in github.api(f"/repos/{REPO}/actions/runs?status=failure&per_page=10")["workflow_runs"]:
    jobs = github.pages(f"/repos/{REPO}/actions/runs/{run['id']}/jobs", key="jobs")
    if not any(j["conclusion"] == "failure" and j["runner_id"] for j in jobs):
        continue
    text = show(run["html_url"], "FAILED: ")
    print(text[-1500:])
    assert "can't be read" not in text, "the logs come from another server"
    break
done = github.api(f"/repos/{REPO}/actions/artifacts?per_page=30")["artifacts"]
small = sorted((a for a in done if not a["expired"]), key=lambda a: a["size_in_bytes"])
if small:
    got = github_view.download(REPO, small[0]["workflow_run"]["id"], tempfile.mkdtemp())
    print("artifacts:", got[:5])
    assert got and all(os.path.getsize(p) >= 0 for p in got)

folder = os.path.join(tempfile.mkdtemp(), "copy")
about = pull_requests.clone(REPO, folder, print, number=next((p["number"] for p in pulls if p["state"] == "open"), None))
print(about[:600])
assert os.path.isdir(os.path.join(folder, ".git")) and "README.md" in about
print("ok")
