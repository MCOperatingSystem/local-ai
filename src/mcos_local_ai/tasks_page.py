# SPDX-License-Identifier: GPL-3.0-or-later
"""The task list window: add tasks (or GitHub issues), set how important each one is, and
watch what the AI is doing on each."""

import webbrowser

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QVBoxLayout,
                             QWidget)

from . import github, tasks

STATE_TEXT = {"queued": "⏳ waiting", "working": "🟢 working", "paused": "⏸ paused",
              "done": "✅ done", "failed": "✖ failed"}


class _Signals(QObject):
    changed = pyqtSignal()


class TaskEditor(QDialog):
    def __init__(self, parent, task=None):
        super().__init__(parent)
        self.setWindowTitle("Task")
        self.resize(560, 420)
        form = QFormLayout(self)
        self.title = QLineEdit((task or {}).get("title", ""))
        self.title.setPlaceholderText("e.g. Add a dark mode")
        form.addRow("Name", self.title)
        self.prompt = QPlainTextEdit((task or {}).get("prompt", ""))
        self.prompt.setPlaceholderText("What should the AI do? The more detail, the better.")
        form.addRow("What to do", self.prompt)
        self.importance = QSpinBox()
        self.importance.setRange(1, 10)
        self.importance.setValue(int((task or {}).get("importance", 5)))
        form.addRow("How important (10 = most)", self.importance)
        self.repo = QLineEdit((task or {}).get("repo", ""))
        self.repo.setPlaceholderText("optional: owner/repo or a GitHub link")
        form.addRow("GitHub repository", self.repo)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.check)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def check(self):
        if not self.prompt.toPlainText().strip() and not self.title.text().strip():
            QMessageBox.information(self, "Task", "Write what the AI should do.")
            return
        if self.repo.text().strip() and not github.parse_repo(self.repo.text()):
            QMessageBox.information(self, "Task", "The repository should look like "
                                                  "owner/repo, or be a GitHub link.")
            return
        self.accept()

    def values(self):
        return {"title": self.title.text().strip() or self.prompt.toPlainText().strip()[:60],
                "prompt": self.prompt.toPlainText().strip() or self.title.text().strip(),
                "importance": self.importance.value(),
                "repo": github.parse_repo(self.repo.text()) or ""}


class TokenDialog(QDialog):
    """Two steps: open GitHub's page (boxes already ticked), press Generate, paste here."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Sign in to GitHub")
        self.resize(520, 220)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>1.</b> Open GitHub's page. Everything is already filled in: "
                             "scroll down and press <b>Generate token</b>."))
        open_btn = QPushButton("Open GitHub's token page")
        open_btn.setProperty("primary", True)
        open_btn.clicked.connect(lambda: webbrowser.open(github.NEW_TOKEN_URL))
        lay.addWidget(open_btn)
        lay.addWidget(QLabel("<b>2.</b> Copy the token GitHub shows and paste it here:"))
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("ghp_…")
        lay.addWidget(self.token)
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.check)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def check(self):
        tok = self.token.text().strip()
        if not tok:
            self.msg.setText("Paste the token first.")
            return
        try:
            github.save(tok)
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"{e} Check that you copied the whole token.")
            return
        self.accept()


class TasksDialog(QDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Local AI tasks")
        self.resize(1000, 640)
        self.sig = _Signals()
        self.runner = tasks.Runner(cfg["ollama_name"], int(cfg.get("ctx") or 16384),
                                   cfg.get("helper_ollama_name"),
                                   on_change=self.sig.changed.emit)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self.gh_label = QLabel()
        top.addWidget(self.gh_label, 1)
        self.gh_btn = QPushButton()
        self.gh_btn.clicked.connect(self.github_button)
        top.addWidget(self.gh_btn)
        lay.addLayout(top)

        row = QHBoxLayout()
        for text, slot in (("New task", self.new_task), ("From a GitHub issue…", self.from_issue),
                           ("Edit", self.edit), ("More important", lambda: self.bump(1)),
                           ("Less important", lambda: self.bump(-1)),
                           ("Pause / Resume", self.pause), ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        self.run_btn = QPushButton("Start working")
        self.run_btn.setProperty("primary", True)
        self.run_btn.clicked.connect(self.toggle_run)
        row.addWidget(self.run_btn)
        lay.addLayout(row)

        split = QSplitter()
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self.show_log())
        split.addWidget(self.list)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(self.detail)
        self.log = QListWidget()
        self.log.setWordWrap(True)
        rl.addWidget(self.log, 1)
        split.addWidget(right)
        split.setSizes([380, 620])
        lay.addWidget(split, 1)
        lay.addWidget(QLabel("The AI thinks about the most important task. While that one waits "
                             "for something slow (building, testing, downloading), the next one "
                             "gets a turn. Up to %d tasks are open at once." % tasks.MAX_ACTIVE))

        self.sig.changed.connect(self.refresh_soon)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self.show_github()
        self.refresh()

    # ----- GitHub -----
    def show_github(self):
        who = github.user()
        self.gh_label.setText(f"GitHub: signed in as {who}" if who else
                              "GitHub: not signed in (needed for tasks with a repository)")
        self.gh_btn.setText("Sign out of GitHub" if who else "Sign in to GitHub")

    def github_button(self):
        if github.user():
            github.sign_out()
            self.show_github()
            return
        tok = github.from_gh_cli()
        if tok and QMessageBox.question(
                self, "Sign in to GitHub", "The GitHub command line (gh) on this computer is "
                "signed in. Use that account?") == QMessageBox.StandardButton.Yes:
            try:
                github.save(tok)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "GitHub", str(e))
            self.show_github()
            return
        TokenDialog(self).exec()
        self.show_github()

    # ----- the list -----
    def refresh_soon(self):
        self._timer.start(200)

    def refresh(self):
        cur = self.current_id()
        self.list.clear()
        for t in tasks.order(tasks.load()):
            text = f"[{t['importance']}] {t['title']}\n{STATE_TEXT.get(t['state'], t['state'])}"
            if t.get("repo"):
                text += f" · {t['repo']}"
            it = QListWidgetItem(text)
            it.setData(Qt.ItemDataRole.UserRole, t["id"])
            self.list.addItem(it)
            if t["id"] == cur:
                self.list.setCurrentItem(it)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self.run_btn.setText("Stop working" if self.runner.running() else "Start working")
        self.show_log()

    def current_id(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def show_log(self):
        t = tasks.get(self.current_id()) if self.current_id() else None
        self.log.clear()
        if not t:
            self.detail.setText("No task picked.")
            return
        info = f"<b>{_esc(t['title'])}</b> · importance {t['importance']} · " \
               f"{STATE_TEXT.get(t['state'], t['state'])}"
        if t.get("repo"):
            info += f" · {_esc(t['repo'])} (branch {_esc(tasks.branch(t))})"
        if t.get("result"):
            info += "<br>" + _esc(t["result"][:1500]).replace("\n", "<br>")
        self.detail.setText(info)
        for line in t.get("log") or []:
            self.log.addItem(line)
        self.log.scrollToBottom()

    def new_task(self):
        ed = TaskEditor(self)
        if ed.exec():
            v = ed.values()
            if v["repo"] and not github.user():
                QMessageBox.information(self, "GitHub", "Sign in to GitHub so the AI can "
                                                        "work on that repository.")
            tasks.add(v["title"], v["prompt"], v["importance"], v["repo"])
            self.refresh()

    def from_issue(self):
        text, ok = QInputDialog.getText(self, "From a GitHub issue",
                                        "Issue link, or owner/repo#number:")
        if not ok or not text.strip():
            return
        ref = github.parse_issue(text)
        if not ref:
            QMessageBox.information(self, "GitHub", "That doesn't look like an issue link.")
            return
        try:
            title, body = github.issue(*ref)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "GitHub", str(e))
            return
        imp, ok = QInputDialog.getInt(self, "How important?", f"#{ref[1]} {title}\n\n"
                                      "How important is it? (10 = most)", 5, 1, 10)
        if ok:
            tasks.add(title, body or title, imp, ref[0], issue=ref[1])
            self.refresh()

    def edit(self):
        t = tasks.get(self.current_id() or "")
        if not t:
            return
        ed = TaskEditor(self, t)
        if ed.exec():
            tasks.update(t["id"], **ed.values())
            self.refresh()

    def bump(self, d):
        t = tasks.get(self.current_id() or "")
        if t:
            tasks.update(t["id"], importance=max(1, min(10, int(t["importance"]) + d)))
            self.refresh()

    def pause(self):
        t = tasks.get(self.current_id() or "")
        if not t:
            return
        if t["state"] in ("queued", "working"):
            tasks.update(t["id"], state="paused")
        else:            # paused, done (to go on with it) or failed (to try again)
            tasks.update(t["id"], state="queued", result="")
        self.refresh()

    def delete(self):
        t = tasks.get(self.current_id() or "")
        if t and QMessageBox.question(self, "Delete", f"Delete the task \"{t['title']}\"?") \
                == QMessageBox.StandardButton.Yes:
            tasks.remove(t["id"])
            self.refresh()

    def toggle_run(self):
        if self.runner.running():
            self.runner.stop()
        else:
            self.runner.start()
        QTimer.singleShot(300, self.refresh)

    def closeEvent(self, e):
        # the work goes on while the window is closed; it stops with the app
        e.ignore()
        self.hide()

    def shutdown(self):
        self.runner.stop()


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
