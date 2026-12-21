# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding helper's task list: several tasks, each with an importance (1-10). The AI
thinks about the most important one; whenever that one waits on something slow (a build,
tests, a download), the model is free and the next most important task gets a turn. Tasks can
be tied to a GitHub repository: the AI clones it, works on its own branch, pushes and opens a
pull request.

There is one model, so only one task "thinks" at a time: the Gate hands the model to the
most important task that's waiting for it. Commands run outside the gate, side by side."""

import json
import os
import re
import threading
import time
import uuid

from . import agent, github, ollama, paths, vm

MAX_ACTIVE = 3          # tasks started at once (the rest wait in the queue)
ROUNDS = 4              # a task may go on this many times max_steps before it stops to ask
STATES = ("queued", "working", "paused", "done", "failed")


# ---------- the list ----------

def _file():
    return os.path.join(paths.root(), "tasks.json")


def _chat_file(tid):
    return os.path.join(paths.root(), "tasks", tid + ".json")


_lock = threading.RLock()


def load():
    try:
        with open(_file()) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save(items):
    with _lock:
        os.makedirs(paths.root(), exist_ok=True)
        tmp = _file() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(items, f, indent=1)
        os.replace(tmp, _file())


def get(tid):
    return next((t for t in load() if t["id"] == tid), None)


def update(tid, **fields):
    with _lock:
        items = load()
        for t in items:
            if t["id"] == tid:
                t.update(fields)
        save(items)


def add(title, prompt, importance=5, repo=None, issue=None):
    t = {"id": uuid.uuid4().hex[:8], "title": title.strip() or prompt.strip()[:60],
         "prompt": prompt.strip(), "importance": max(1, min(10, int(importance))),
         "repo": repo or "", "issue": issue, "state": "queued", "result": "",
         "created": int(time.time()), "log": []}
    with _lock:
        items = load()
        items.append(t)
        save(items)
    return t


def remove(tid):
    with _lock:
        save([t for t in load() if t["id"] != tid])
    try:
        os.remove(_chat_file(tid))
    except FileNotFoundError:
        pass


def log(tid, text, keep=300):
    with _lock:
        items = load()
        for t in items:
            if t["id"] == tid:
                t["log"] = (t.get("log") or [])[-keep:] + [text]
        save(items)


def order(items):
    """Most important first; same importance: older first."""
    return sorted(items, key=lambda t: (-int(t.get("importance", 5)), t.get("created", 0)))


def folder(tid):
    return f"{vm.WORK}/tasks/{tid}"


def branch(t):
    slug = re.sub(r"[^a-z0-9]+", "-", t["title"].lower()).strip("-")[:40] or "task"
    return f"local-ai/{t['id']}-{slug}"


# ---------- who gets the model ----------

class Gate:
    """One model, many tasks. Every open task counts as "ready" except while it runs a
    command; the model goes to the most important ready task. So a less important task only
    gets a turn while every more important one is busy building, testing or downloading."""

    def __init__(self):
        self.cond = threading.Condition()
        self.ready, self.busy = {}, None

    def join(self, tid, importance):
        with self.cond:
            self.ready[tid] = importance
            self.cond.notify_all()

    back = join

    def away(self, tid):
        with self.cond:
            self.ready.pop(tid, None)
            self.cond.notify_all()

    leave = away

    def acquire(self, tid, importance, cancelled=lambda: False):
        with self.cond:
            self.ready[tid] = importance
            while True:
                if cancelled():
                    return False
                top = max(self.ready.items(), key=lambda kv: kv[1])[0]
                if self.busy is None and top == tid:
                    self.busy = tid
                    return True
                self.cond.wait(0.5)

    def release(self, tid):
        with self.cond:
            if self.busy == tid:
                self.busy = None
            self.cond.notify_all()


# ---------- the AI on one task ----------

TASK_SYSTEM = agent.SYSTEM + """

You are working through a list of tasks on your own; nobody watches step by step, so don't
ask questions: make sensible choices and keep going until the task is done. Long commands
(builds, tests) are fine: other tasks use the time. Give run_command a bigger timeout (in
seconds, up to 3600) for slow builds. This task's folder is {folder}; work only there."""

GITHUB_RULES = """
This task is for the GitHub repository {repo}, cloned in {folder}. git and gh (the GitHub
command line, already signed in) work there. Rules:
- work on the branch {branch} (already checked out); commit with clear messages;
- never push to the default branch and never force-push;
- when it works: git push -u origin {branch}, then open a pull request with
  gh pr create --fill (or a short title and body saying what changed and how you tested it);
- you may use gh to read issues, pull requests and CI results (gh run list / gh run view)."""

RUN_TOOL = {"type": "function", "function": {
    "name": "run_command",
    "description": "Run a bash command in this task's folder and get its output.",
    "parameters": {"type": "object", "required": ["command"], "properties": {
        "command": {"type": "string", "description": "The bash command"},
        "timeout": {"type": "number", "description": "Seconds (default 300, max 3600)"}}}}}

GH_ENV = "[ -f ~/.mcos-github ] && . ~/.mcos-github; "


class TaskAgent(agent.Agent):
    max_steps = 60

    def __init__(self, task, model, ctx=16384, helper=None):
        self.task = task
        self.dir = folder(task["id"])
        sys = TASK_SYSTEM.format(folder=self.dir)
        if task.get("repo"):
            sys += GITHUB_RULES.format(repo=task["repo"], folder=self.dir, branch=branch(task))
        self.system = sys
        self.tools = [RUN_TOOL] + [t for t in agent.TOOLS
                                   if t["function"]["name"] != "run_command"]
        super().__init__(model, ctx, helper)

    on_away = on_back = staticmethod(lambda: None)

    def tool(self, name, args):
        self.on_away()          # running a command: the model is free for other tasks
        try:
            return super().tool(name, args)
        finally:
            self.on_back()

    def _path(self, p):
        p = str(p or "")
        return p if p.startswith("/") else f"tasks/{self.task['id']}/{p}"

    def run_tool(self, name, args):
        if name == "run_command":
            t = max(10, min(3600, int(float(args.get("timeout") or 300))))
            code, out = vm.run(f"cd {self.dir} && {GH_ENV}" + str(args.get("command", "")), t)
            return f"exit code {code}\n{agent._clip(out)}"
        if name in ("write_file", "read_file"):
            return agent.run_tool(name, dict(args, path=self._path(args.get("path"))))
        return agent.run_tool(name, args)


def prepare_folder(t):
    """Makes the task's folder in the AI's computer; for a GitHub task: signs git and gh in,
    clones the repository and checks out the task's own branch."""
    d = folder(t["id"])
    vm.run(f"mkdir -p {d}", 60)
    if not t.get("repo"):
        return
    tok = github.token()
    if not tok:
        raise RuntimeError("Sign in to GitHub first (button at the top of the task list).")
    code, out = vm.run("command -v gh >/dev/null && command -v git >/dev/null || "
                       f"({'sudo apt-get update -qq && ' if vm.ARM else ''}"
                       f"{vm.INSTALL.replace('-S ', '-Sy ')} git {vm.GITHUB_CLI})", 900)
    if code:
        raise RuntimeError("Couldn't install git and gh in the AI's computer:\n" + out[-800:])
    vm.write_file("../.mcos-github", f"export GH_TOKEN={vm._q(tok)}\n")
    vm.run("chmod 600 ~/.mcos-github; " + GH_ENV +
           "git config --global credential.https://github.com.helper "
           "'!f() { echo username=x-access-token; echo \"password=$GH_TOKEN\"; }; f'; "
           f"git config --global user.name {vm._q(github.user() or 'Local AI')}; "
           f"git config --global user.email {vm._q((github.user() or 'local-ai') + '@users.noreply.github.com')}",
           60)
    code, _ = vm.run(f"test -d {d}/.git", 30)
    if code:
        code, out = vm.run(GH_ENV + f"git clone https://github.com/{t['repo']}.git {d}", 1800)
        if code:
            raise RuntimeError(f"Couldn't clone {t['repo']}:\n" + out[-800:])
        b = branch(t)
        vm.run(f"cd {d} && (git checkout {b} 2>/dev/null || git checkout -b {b})", 60)


# ---------- the runner ----------

class Runner:
    """Works through the list. on_change() is called (from any thread) when something moved."""

    def __init__(self, model, ctx=16384, helper=None, on_change=lambda: None, chat=None):
        self.model, self.ctx, self.helper = model, ctx, helper
        self.on_change, self.chat = on_change, chat or ollama.chat
        self.gate = Gate()
        self.threads = {}         # task id -> thread
        self.stop_all = False
        self.yield_ids = set()    # tasks asked to step aside for more important ones
        self.loop = None

    def running(self):
        return self.loop is not None and self.loop.is_alive()

    def start(self):
        if self.running():
            return
        self.stop_all = False
        self.loop = threading.Thread(target=self._loop, daemon=True)
        self.loop.start()

    def stop(self):
        self.stop_all = True

    def _loop(self):
        while not self.stop_all:
            self.schedule()
            time.sleep(1)
        for th in list(self.threads.values()):
            th.join(timeout=5)

    def schedule(self):
        """Starts the most important queued tasks; if a queued task beats a running one and
        every slot is taken, the least important running one steps aside."""
        for tid, th in list(self.threads.items()):
            if not th.is_alive():
                self.threads.pop(tid)
        items = load()
        queued = order([t for t in items if t["state"] == "queued"])
        active = order([t for t in items if t["id"] in self.threads])
        for t in queued:
            if len(self.threads) < MAX_ACTIVE:
                self._launch(t)
                active.append(t)
                continue
            low = active[-1] if active else None
            if low and int(low["importance"]) < int(t["importance"]) and \
                    low["id"] not in self.yield_ids:
                self.yield_ids.add(low["id"])
            break

    def _launch(self, t):
        update(t["id"], state="working")
        self.gate.join(t["id"], int(t.get("importance", 5)))
        th = threading.Thread(target=self._work, args=(t["id"],), daemon=True)
        self.threads[t["id"]] = th
        th.start()
        self.on_change()

    def _cancelled(self, tid):
        t = get(tid)
        return self.stop_all or tid in self.yield_ids or t is None or t["state"] != "working"

    def _work(self, tid):
        t = get(tid)
        try:
            self._work_on(t)
        except Exception as e:  # noqa: BLE001
            update(tid, state="failed", result=str(e))
            log(tid, "✖ " + str(e))
        finally:
            self.gate.leave(tid)
            if tid in self.yield_ids:
                self.yield_ids.discard(tid)
                if (get(tid) or {}).get("state") == "working":
                    update(tid, state="queued")
                    log(tid, "⏸ Stepped aside for a more important task.")
            elif self.stop_all and (get(tid) or {}).get("state") == "working":
                update(tid, state="queued")
            self.on_change()

    def _work_on(self, t):
        tid = t["id"]
        log(tid, "▶ Getting the task's folder ready…")
        self.on_change()
        self.gate.away(tid)     # setting up isn't thinking: others may go meanwhile
        vm.start()
        prepare_folder(t)
        self.gate.back(tid, int(t.get("importance", 5)))
        a = TaskAgent(t, self.model, self.ctx, self.helper)
        imp = lambda: int((get(tid) or t).get("importance", 5))  # noqa: E731
        a.on_away = lambda: self.gate.away(tid)
        a.on_back = lambda: self.gate.back(tid, imp())
        saved = _load_chat(tid)
        if saved:
            a.messages = saved
        first = not saved
        gate, cancelled = self.gate, (lambda: self._cancelled(tid))

        def chat(model, messages, **kw):
            if not gate.acquire(tid, imp(), cancelled):
                return {"role": "assistant", "content": ""}
            try:
                return self.chat(model, messages, **kw)
            finally:
                gate.release(tid)

        box = {}

        def event(kind, data):
            if kind == "tool":
                log(tid, str(data)[:300])
            elif kind == "note":
                log(tid, "💭 " + str(data)[:300])
            elif kind == "text":
                box["final"] = str(data)
            self.on_change()

        for r in range(ROUNDS):
            prompt = self._prompt(t) if first and r == 0 else \
                "Continue with the task from where you stopped."
            box.clear()
            a.ask(prompt, event, cancelled, chat=chat)
            _save_chat(tid, a.messages)
            if cancelled():
                return
            final = box.get("final", "")
            if final and not final.startswith("I stopped after many steps"):
                update(tid, state="done", result=final)
                log(tid, "✅ " + final[:500])
                return
        update(tid, state="paused", result="It worked on this for a long time without "
                                            "finishing. Press Resume to let it go on.")

    def _prompt(self, t):
        text = f"Task: {t['title']}\n\n{t['prompt']}"
        if t.get("issue"):
            text += f"\n\n(This is GitHub issue #{t['issue']} of {t['repo']}. Mention " \
                    f"\"Fixes #{t['issue']}\" in the pull request.)"
        return text


def _load_chat(tid):
    try:
        with open(_chat_file(tid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_chat(tid, messages):
    os.makedirs(os.path.dirname(_chat_file(tid)), exist_ok=True)
    with open(_chat_file(tid), "w") as f:
        json.dump(messages, f)
