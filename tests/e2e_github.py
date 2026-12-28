# SPDX-License-Identifier: GPL-3.0-or-later
"""GitHub in the real MCOS AI window, with a made-up GitHub (its projects are real git) and a made-up AI:
signs in, picks an issue on the GitHub page, lets the AI open a pull request for it, watches its checks and
merges it. Needs a display (or QT_QPA_PLATFORM=offscreen). Give a folder to keep pictures of each screen."""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None

import PyQt6.QtWebEngineWidgets  # noqa: E402,F401
from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton  # noqa: E402

from mcos_local_ai import (cards, config, github, github_page, github_view, github_watch, ollama, pull_requests,  # noqa: E402
                           schedule, ui, vm)

vm.possible = lambda: False           # (this one is about GitHub)
WORK, SITE = os.path.join(HOME, "work"), os.path.join(HOME, "site")
TOKEN = "ghp_" + "a1" * 18
state = {"checks": "in_progress", "merged": False, "made": None}
seen, answers = [], []


def git(*args):
    return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *args], check=True, capture_output=True,
                          text=True).stdout


first = os.path.join(HOME, "first")
git("init", "-q", "-b", "main", first)
with open(os.path.join(first, "clock.py"), "w") as f:
    f.write("print('12:61')\n")
git("-C", first, "add", "-A")
git("-C", first, "commit", "-qm", "First")
os.makedirs(os.path.join(SITE, "anna"))
git("clone", "-q", "--bare", first, os.path.join(SITE, "anna/clock.git"))


class Fake(http.server.BaseHTTPRequestHandler):
    def out(self, *rows, code=200, headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        for x in rows:
            self.wfile.write(json.dumps(x).encode() + b"\n")

    def body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

    def log_message(self, *a):
        pass


def row(n, title, pull=False, **more):
    return {"number": n, "title": title, "user": {"login": "ben"}, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "created_at": "2026-12-01T10:00:00Z", "state": "open", "node_id": f"N{n}", "repository": {"full_name": "anna/clock"},
            "labels": [{"name": "bug"}], "body": "It says 12:61.", "comments": 0, **({"pull_request": {"url": "x"}} if pull else {}),
            **more}


class Hub(Fake):
    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.out({"message": "Bad credentials"}, code=401)
        path = self.path.partition("?")[0]
        sha = state["made"] or "0" * 40
        got = {"/user": {"login": "anna", "id": 77}, "/issues": [row(3, "The clock shows 12:61"), row(4, "Dark theme", True)],
               "/user/repos": [{"full_name": "anna/clock", "description": "Shows the time", "private": True,
                                "pushed_at": "2026-12-20T10:00:00Z", "html_url": "https://github.com/anna/clock"}],
               "/repos/anna/clock": {"default_branch": "main"}, "/repos/anna/clock/issues/3": row(3, "The clock shows 12:61"),
               "/repos/anna/clock/pulls/9": {
                   "number": 9, "title": "Show real minutes", "state": "closed" if state["merged"] else "open", "merged": state["merged"],
                   "mergeable_state": "clean", "additions": 1, "deletions": 1, "changed_files": 1, "node_id": "N9",
                   "head": {"sha": sha, "ref": "mcos-ai/minutes", "repo": {"full_name": "anna/clock"}}, "base": {"ref": "main"}},
               f"/repos/anna/clock/commits/{sha}/check-runs": {"check_runs": [{
                   "id": 1, "name": "test", "status": state["checks"], "conclusion": "success", "app": {"slug": "x"}}]}}.get(path, [])
        self.out(got, headers=[("github-authentication-token-expiration", "2027-01-26 10:00:00 UTC")])

    def do_POST(self):
        body = self.body()
        seen.append((self.command, self.path, body))
        if self.path == "/graphql":
            return self.out({"data": {"nodes": [{"id": "N4", "mergeable": "MERGEABLE", "commits": {"nodes": [
                {"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}}]}})
        if self.path.endswith("/merge"):
            state["merged"] = body["sha"] == state["made"]
        if self.path.endswith("/pulls"):
            state["made"] = git("-C", os.path.join(SITE, "anna/clock.git"), "rev-parse", body["head"]).strip()
        self.out({"html_url": "https://github.com/anna/clock/pull/9"})
    do_PUT = do_POST


class Ollama(Fake):
    def do_GET(self):
        self.out({"version": "0", "models": [{"name": "owl:9b"}]})

    def do_POST(self):
        body = self.body()
        if self.path != "/api/chat" or body.get("stream") is False:
            return self.out({"details": {}, "message": {"content": "{}"}, "done": True})
        answers.append(body)
        n = len([m for m in body["messages"] if m["role"] == "tool"])
        folder = os.path.join(WORK, "clock")
        calls = [("github_read", {"what": "anna/clock#3"}), ("github_clone", {"repo": "anna/clock", "folder": folder}),
                 ("run_command", {"why": "Fix the minutes", "command": f"cd {folder} && echo \"print('12:59')\" > clock.py && "
                                  "git commit -qam 'Show real minutes'"}),
                 ("github_pull_request", {"folder": folder, "branch": "minutes", "title": "Show real minutes",
                                          "text": "Fixes #3"})]
        if n < len(calls):
            name, args = calls[n]
            return self.out({"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}},
                            {"done": True})
        self.out({"message": {"content": "The clock shows real minutes now. The pull request is open."}}, {"done": True})


def serve(handler):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{s.server_port}"


github.API, pull_requests.SITE, ollama.API = serve(Hub), f"file://{SITE}/", serve(Ollama)
real_repo = github.parse_repo
github.parse_repo = lambda t: real_repo(t.removeprefix(pull_requests.SITE))
config.save_profile({"use": "chat", "ollama_name": "owl:9b", "model_label": "Owl", "ctx": 16384, "home": False})
config.update(overseers_off=True)
schedule.watch = lambda *a: None

app = QApplication([sys.argv[0]])
ui.look(app)
asked = []
QMessageBox.question = staticmethod(lambda owner, title, text, *a, **k: asked.append(text) or QMessageBox.StandardButton.Yes)


def until(what, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if w.ask_card is not None:
            w.ask_card.answer("once")
        if what():
            return
        time.sleep(0.01)
    raise SystemExit(f"timed out waiting: line {sys._getframe(1).f_lineno}")


def shot(name, wait=0.3):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        w.grab().save(os.path.join(SHOTS, name + ".png"))


def button(where, text):
    return next((b for b in where.findChildren(QPushButton) if b.text() == text and b.isVisibleTo(where)), None)


def words(where):
    return "\n".join(x.text() for x in where.findChildren(QLabel) if x.isVisibleTo(where))


w = ui.Window()
w.show()

# signing in, right on the page
w.open_github()
page = w.stack.currentWidget()
card = page.findChild(cards.GitHubCard)
card.token.setText("ghp_wrong")
card.sign_in(card.token.text())
until(lambda: "didn't accept" in page.note.text())
card.token.setText(TOKEN)
shot("1-sign-in")
card.sign_in(TOKEN)
until(lambda: w.stack.currentWidget() is not page)
assert (github.user(), github.until(), github.email()) == ("anna", "2027-01-26", "77+anna@users.noreply.github.com")

# the lists
page = w.stack.currentWidget()
until(lambda: button(page, "Fix the checks"))
shot("2-pull-requests")
assert "checks failed" in words(page) and w.github_btn.isChecked()
page.tabs["repos"].click()
until(lambda: "Shows the time" in words(page))
shot("3-repositories")
button(page, "Work on it").click()
assert w.composer.box.toPlainText() == "In my GitHub project anna/clock: "
w.composer.box.clear()
w.open_github()
page = w.stack.currentWidget()
page.tabs["issues"].click()
until(lambda: button(page, "Have the AI do it"))
page.find.setText("nothing like this")
assert not button(page, "Have the AI do it")
page.find.setText("12:61")
shot("4-issues")

# from an issue to a pull request
button(page, "Have the AI do it").click()
until(lambda: w.worker is None and state["made"])
assert "It says 12:61." in json.dumps(answers[0]["messages"]), "the issue is read ahead"
assert git("-C", os.path.join(SITE, "anna/clock.git"), "show", "mcos-ai/minutes:clock.py") == "print('12:59')\n"
assert git("-C", os.path.join(SITE, "anna/clock.git"), "log", "-1", "--format=%ae", "mcos-ai/minutes").strip() == github.email()
body = next(b for m, p, b in seen if p.endswith("/pulls"))
assert body["body"] == f"Fixes #3\n\n{github_view.MARK}" and body["base"] == "main", body
assert TOKEN not in json.dumps(answers), "no AI ever sees the sign-in"
pull = w.findChild(github_page.PullCard)
until(lambda: "checks running" in words(pull))
assert github_watch.watched("anna/clock#9") and pull.findChild(QCheckBox).isChecked()
shot("5-pull-request")
state["checks"] = "completed"
pull.look()
until(lambda: "checks passed" in words(pull))
cid = w.chat["id"]
w.new_chat()
w.open_chat(cid)
pull = [p for p in w.findChildren(github_page.PullCard) if p.isVisible()][-1]
until(lambda: button(pull, "Merge"))
button(pull, "Merge").click()
until(lambda: "merged" in words(pull))
assert state["merged"] and "can't be undone" in asked[-1] and not github_watch.watched("anna/clock#9")
shot("6-merged")
w.open_settings()
until(lambda: "until 2027-01-26" in words(w.stack.currentWidget()))
w.close()
print("ok")
sys.stdout.flush()
os._exit(0)
