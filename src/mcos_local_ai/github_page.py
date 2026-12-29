# SPDX-License-Identifier: GPL-3.0-or-later
"""The GitHub page: the person's open pull requests, issues and repositories, each with a button that puts an
AI on it. And the card under an answer that shows how a pull request is doing."""

import datetime

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from . import github, github_tools, github_view, github_watch
from .cards import GitHubCard
from .pages import ago, sure
from .widgets import Page, background, btn, clear, lab, later, open_link, row

STATE = {"ok": "✓ checks passed", "failed": "✕ checks failed", "running": "… checks running", "none": "no checks",
         "conflicts": "✕ merge conflicts"}
SHOWN = 40
TABS = (("pulls", "Pull requests"), ("issues", "Issues"), ("repos", "Repositories"))


def when(text):
    try:
        return ago(datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return ""


def link(x):
    return f"https://github.com/{x['repo']}/{'pull' if x['pull'] else 'issues'}/{x['number']}"


def ask(x, state=""):
    """What a row's buttons say to the AI: [(name, message)]."""
    if not x["pull"]:
        return [("Have the AI do it", f"Work on this issue and open a pull request that fixes it: {link(x)}")]
    fix = {"failed": ("Fix the checks", "The checks of this pull request fail. Find out why, fix it, and wait until they "
                                        f"pass: {link(x)}"),
           "conflicts": ("Solve the conflicts", f"Solve the merge conflicts of this pull request: {link(x)}")}.get(state)
    return ([fix] if fix else []) + [("Review it", "Review this pull request: look for bugs and things that are missing, and "
                                                   f"tell me what you found. Don't write on GitHub yet. {link(x)}")]


class GitHubPage(Page):
    kept = {}                     # what was there last time, so that the page isn't empty while it loads

    def __init__(self, win, tab="pulls"):
        super().__init__()
        self.win, self.tab, self.states, self.problem = win, tab, {}, ""
        self.lay.addWidget(lab("GitHub", "head"))
        if not github.token():
            self.lay.addWidget(lab("Sign in, and the AIs can read your projects, fix issues, review, and open pull "
                                   "requests.", "soft"))
            self.lay.addWidget(GitHubCard(self))
            self.note = lab("", "soft")
            self.lay.addWidget(self.note)
            self.lay.addStretch(1)
            return
        top = QFrame()
        top.setObjectName("switch")
        lay = QHBoxLayout(top)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)
        self.tabs = {}
        for key, name in TABS:
            b = self.tabs[key] = btn(name, lambda key=key: self.show_tab(key))
            b.setCheckable(True)
            lay.addWidget(b, 1)
        self.lay.addWidget(top)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self.fill)
        self.lay.addWidget(self.find)
        self.note = lab("", "soft")
        self.lay.addWidget(self.note)
        inside = QWidget()
        self.rows = QVBoxLayout(inside)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(10)
        self.lay.addWidget(inside)
        self.lay.addStretch(1)
        self.show_tab(tab)

    def say(self, text, bad=False):
        """(for the sign-in card)"""
        if github.token():            # they're in: show the page
            return later(0, self, self.win.open_github)
        self.note.setObjectName("bad" if bad else "soft")
        self.note.style().polish(self.note)
        self.note.setText(text)

    def show_tab(self, key):
        self.tab, self.problem = key, ""
        for k, b in self.tabs.items():
            b.setChecked(k == key)
        self.fill()
        what = "repos" if key == "repos" else "work"

        def done(got):
            self.kept[what] = got
            self.fill()
            self.load_states()

        def failed(why):
            self.problem = why
            self.fill()
        background(lambda w: github_view.repositories() if what == "repos" else github_view.everything(),
                   self.safely(done), self.safely(failed))

    @staticmethod
    def safely(fn):
        def go(*a):
            try:
                fn(*a)
            except RuntimeError:
                pass                      # the page was closed meanwhile
        return go

    def load_states(self):
        nodes = [x["node"] for x in self.kept.get("work") or [] if x["pull"] and x["node"]][:SHOWN]
        if self.tab == "pulls" and nodes:
            background(lambda w: github_view.states(nodes), self.safely(lambda got: (self.states.update(got), self.fill())),
                       lambda why: None)

    def fill(self):
        clear(self.rows)
        rows = self.kept.get("repos" if self.tab == "repos" else "work")
        find = self.find.text().lower().split()
        if self.tab == "repos":
            have = [x for x in rows or [] if all(f in f"{x['name']} {x['about']}".lower() for f in find)]
        else:
            have = [x for x in rows or [] if x["pull"] == (self.tab == "pulls") and all(
                f in f"{x['repo']}#{x['number']} {x['title']} {' '.join(x['labels'])} {x['by']}".lower() for f in find)]
        for x in have[:SHOWN]:
            self.rows.addWidget(self.repo(x) if self.tab == "repos" else self.item(x))
        nothing = "Nothing fits that." if find and rows else {
            "pulls": "There are no open pull requests.", "repos": "There are no repositories yet.",
            "issues": "There are no open issues."}[self.tab]
        hint = (f"Give an issue the label \"{github_watch.LABEL}\" on GitHub, also from your phone, and an AI starts on it by "
                "itself while this computer is on.") if self.tab == "issues" and github_watch.on() else ""
        self.note.setText(self.problem or ("Loading…" if rows is None else nothing if not have else
                                           f"The newest {SHOWN} of {len(have)}. {hint}" if len(have) > SHOWN else hint))
        self.note.setVisible(bool(self.note.text()))

    @staticmethod
    def card(title, about, buttons):
        f = QFrame()
        f.setObjectName("card")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(lab(title))
        lay.addWidget(lab(about, "soft"))
        lay.addLayout(row(*buttons))
        return f

    def item(self, x):
        state = self.states.get(x["node"], "")
        about = [f"{x['repo']}#{x['number']}", f"by {x['by']}", when(x["updated"])] + (["draft"] if x["draft"] else []) + \
            ([STATE[state]] if state else []) + x["labels"][:4]
        return self.card(x["title"], "  ·  ".join(a for a in about if a),
                         [btn(name, lambda t=text: self.start(t), "line") for name, text in ask(x, state)]
                         + [btn("Open on GitHub", lambda: open_link(link(x)), "line")])

    def repo(self, x):
        about = "  ·  ".join(a for a in (x["about"], "private" if x["private"] else "", when(x["pushed"])) if a)
        return self.card(x["name"], about, [
            btn("Work on it", lambda: self.begin(f"In my GitHub project {x['name']}: "), "line"),
            btn("Look for bugs", lambda: self.start(
                f"Copy my GitHub project {x['name']}, look through it for real bugs, and tell me the most important ones "
                "with their files. Don't change anything yet."), "line"),
            btn("Open on GitHub", lambda: open_link(x["url"]), "line")])

    def start(self, text):
        """A new chat that gets going right away."""
        if self.win.new_chat() is not False:
            self.win.send(text, [])

    def begin(self, text):
        """A new chat where they still say what they want."""
        if self.win.new_chat() is not False:
            self.win.composer.begin(text)


class PullCard(QFrame):
    """How a pull request is doing, under the answer that made it. It looks again while it can be seen."""

    def __init__(self, win, ref):
        super().__init__()
        self.setObjectName("card")
        self.win, self.ref, self.at, self.now, self.job = win, ref, github_view.link(ref), None, None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 12, 14, 12)
        self.lay.setSpacing(6)
        self.said, self.again = "", False
        self.fill()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.look)
        self.timer.start(45_000)
        later(0, self, self.look)

    def look(self):
        if self.job is not None and self.job.isRunning():
            self.again = True             # (it may have missed what's asked about now)
            return
        if not self.isVisible() or not github.token() or \
                self.now and self.now["state"] in ("merged", "closed"):
            return

        def work(w):
            x = github.api(f"/repos/{self.at.repo}/pulls/{self.at.what}")
            over = "merged" if x.get("merged") else "closed" if x["state"] != "open" else ""
            state = over or ("conflicts" if x.get("mergeable_state") == "dirty" else github_view.summary(
                github_view.checks(self.at.repo, x["head"]["sha"])))
            return {"title": x["title"], "state": state, "sha": x["head"]["sha"], "draft": bool(x.get("draft")),
                    "size": f"+{x['additions']} −{x['deletions']}", "into": x["base"]["ref"]}

        def done(now):
            self.now, self.said = now, ""
            self.fill()
        self.job = background(work, GitHubPage.safely(done), GitHubPage.safely(lambda why: self.tell(why)))
        self.job.finished.connect(self.once_more)

    def once_more(self):
        if self.again:
            self.again = False
            self.look()

    def tell(self, text):
        self.said = text
        self.fill()

    def fill(self):
        clear(self.lay)
        now = self.now or {}
        state = now.get("state", "")
        self.lay.addWidget(lab(now.get("title") or f"Pull request {self.ref}"))
        about = [self.ref, {"merged": "merged", "closed": "closed"}.get(state) or STATE.get(state, ""), now.get("size", ""),
                 "draft" if now.get("draft") else ""]
        self.lay.addWidget(lab("  ·  ".join(a for a in about if a), "soft"))
        if self.said:
            self.lay.addWidget(lab(self.said, "bad"))
        over = state in ("merged", "closed")
        if not over:
            care = QCheckBox("Look after it: fix failed checks and answer comments")
            care.setChecked(github_watch.watched(self.ref))
            care.setToolTip(f"An AI does that by itself in a new chat while this computer is on, at most {github_watch.ROUNDS} "
                            "times in a row. It never merges.")
            care.toggled.connect(self.care)
            self.lay.addWidget(care)
        buttons = [btn("Open on GitHub", lambda: open_link(f"https://github.com/{self.at.repo}/pull/{self.at.what}"), "line")]
        if self.now and not over and state != "conflicts" and not now["draft"]:
            buttons.append(btn("Merge", self.merge, "main" if state == "ok" else "line"))
        self.lay.addLayout(row(*buttons))

    def care(self, yes):
        if yes:
            github_watch.add(self.at.repo, self.at.what, self.win.choice, asked=True, chat=(self.win.chat or {}).get("id"))
        else:
            github_watch.remove(self.at.repo, self.at.what)

    def merge(self):
        now = self.now
        warn = {"failed": " Its checks failed!", "running": " Its checks are still running.", "none": " It has no checks."}.get(
            now["state"], "")
        if not sure(self, f"Merge \"{now['title']}\" into {now['into']}?{warn} This can't be undone."):
            return
        self.setEnabled(False)

        def done(text):
            self.setEnabled(True)
            if text:
                self.said = text
            self.look()
            self.fill()

        def failed(why):
            self.setEnabled(True)
            self.tell(why)
        background(lambda w: github_tools.merge(self.at.repo, self.at.what, now["sha"])[1], GitHubPage.safely(done),
                   GitHubPage.safely(failed))
