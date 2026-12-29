# SPDX-License-Identifier: GPL-3.0-or-later
"""Tasks the assistant does by itself at set times, like a summary of the news every morning. The
background service that also serves games (bridge.py) starts them while the computer is on; one that
was missed runs once when it's on again. The answer is a new chat in the list.

Nobody is there to say yes, so everything that would ask the person is a no. The small AIs that
oversee it decide the rest, as always."""

import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid

from . import connections, github_watch, osdep, paths

REPEAT = ("once", "hourly", "daily", "weekdays", "weekly", "monthly")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_lock = threading.RLock()


def _file():
    return os.path.join(paths.root(), "schedule.json")


def every():
    try:
        with open(_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _change(fn):
    """(The window and the service both change it: the lock file keeps them apart.)"""
    os.makedirs(paths.root(), exist_ok=True)
    with _lock, open(_file() + ".lock", "w") as lock:
        with osdep.locked(lock):
            rows = every()
            out = fn(rows)
            connections.write_private(_file(), rows)
            return out


def following(t, after):
    """When a task runs next after this moment (a datetime), or None."""
    if t["repeat"] == "once":
        when = datetime.datetime.fromisoformat(f"{t['day']}T{t['time']}")
        return when if when > after else None
    hour, minute = map(int, t["time"].split(":"))
    if t["repeat"] == "hourly":
        when = after.replace(minute=minute, second=0, microsecond=0)
        return when if when > after else when + datetime.timedelta(hours=1)
    when = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for _ in range(400):
        if when > after and (
                t["repeat"] == "daily" or t["repeat"] == "weekdays" and when.weekday() < 5
                or t["repeat"] == "weekly" and DAYS[when.weekday()] == t["day"]
                or t["repeat"] == "monthly" and (when.day == int(t["day"]) or when.day < int(t["day"]) and (
                    when + datetime.timedelta(days=1)).day == 1)):
            return when
        when = (when + datetime.timedelta(days=1)).replace(hour=hour, minute=minute)
    return None


def add(name, task, repeat, at, day="", choice=None, project=None, now=None):
    now = now or datetime.datetime.now()
    repeat, day = str(repeat).lower().strip(), str(day or "").lower().strip()
    if repeat not in REPEAT:
        raise ValueError(f"repeat is one of: {', '.join(REPEAT)}")
    try:
        at = datetime.datetime.strptime(str(at).strip(), "%H:%M").strftime("%H:%M")
        if repeat == "once":
            day = datetime.date.fromisoformat(day or now.date().isoformat()).isoformat()
        elif repeat == "weekly":
            day = next(d for d in DAYS if day and d.startswith(day[:3]))
        elif repeat == "monthly":
            day = str(int(day or now.day))
            if not 1 <= int(day) <= 31:
                raise ValueError
        else:
            day = ""
    except (ValueError, StopIteration) as e:
        raise ValueError("time has to look like 08:30, and day like 2026-12-31 (once), monday (weekly) or 1 to 31 "
                         "(monthly)") from e
    t = {"id": uuid.uuid4().hex[:8], "name": name.strip()[:80] or task[:40], "task": task.strip(), "repeat": repeat,
         "time": at, "day": day, "choice": list(choice) if choice else None, "project": project, "on": True}
    when = following(t, now)
    if when is None:
        raise ValueError("that time is already over")
    t["next"] = when.isoformat()
    _change(lambda rows: rows.append(t))
    return t


def remove(tid):
    def drop(rows):
        n = len(rows)
        rows[:] = [t for t in rows if t["id"] != tid]
        return len(rows) < n
    return _change(drop)


def switch(tid, on):
    def do(rows):
        for t in rows:
            if t["id"] == tid:
                when = following(t, datetime.datetime.now())
                t["on"], t["next"] = on and when is not None, when.isoformat() if when else None
    _change(do)


def said(t):
    """A task's times in plain words."""
    day = t["day"].capitalize()
    return {"once": f"once, on {t['day']} at {t['time']}", "hourly": f"every hour at :{t['time'][3:]}",
            "daily": f"every day at {t['time']}", "weekdays": f"Monday to Friday at {t['time']}",
            "weekly": f"every {day} at {t['time']}", "monthly": f"every month on day {day} at {t['time']}"}[t["repeat"]]


def due(now=None):
    """Takes the tasks whose time has come, and sets their next one."""
    now = now or datetime.datetime.now()

    def take(rows):
        out = []
        for t in rows:
            if t.get("on") and t.get("next") and datetime.datetime.fromisoformat(t["next"]) <= now:
                out.append(dict(t))
                when = following(t, now)
                t["next"], t["on"] = when.isoformat() if when else None, when is not None
        return out
    if not any(t.get("on") and t.get("next") and t["next"] <= now.isoformat() for t in every()):
        return []
    return _change(take)


def watch(start=None, wait=30):
    """Runs for good, in the background service. One task after the other."""
    program = os.path.join(paths.LIB, "..", "..", "bin", "mcos-local-ai")
    if not os.path.exists(program):
        program = os.path.join(os.path.dirname(__file__), "..", "mcos-local-ai")
    argv = [sys.executable, program] if osdep.LINUX else osdep.program()
    start = start or (lambda t: subprocess.run([*argv, "--task", json.dumps(t)], timeout=4 * 3600))
    time.sleep(min(wait, 30))         # (just logged in: the desktop comes first)
    while True:
        try:
            for t in due() + github_watch.due(notify):
                start(t)
        except Exception as e:  # noqa: BLE001 — one bad task doesn't stop the others
            print(f"A scheduled task failed: {e}", file=sys.stderr, flush=True)
        time.sleep(wait)


NOBODY = """

You do this by yourself at a set time: "{name}" ({when}). The person isn't there. Don't ask anything: do the \
task as well as you can and write what they should read later. What needs their yes can't be done now; say so."""


def run(t):
    """Does one task now and saves it as a chat. Returns the chat."""
    from . import assistant, block, chats, guard, home, mcbrowser, own_browser, providers, web  # noqa: F401
    if block.blocked():
        return None
    web.through = own_browser.fetch if own_browser.AVAILABLE and mcbrowser.screen() else None
    chat = chats.new(assistant.system_prompt(False), t.get("project"))
    now = datetime.datetime.now()
    chat.update(title=f"{t['name']} ({now.day} {now:%b, %H:%M})", new=True)
    chat["messages"].append({"role": "user", "text": t["task"], "files": []})
    pick = t.get("choice")
    if not pick or connections.get(pick[0]) is None:
        pick = connections.default_choice()
    left = [pick] if pick else []
    left += [("local", m) for m, _, _ in connections.local_models()[:1] if ("local", m) != tuple(pick or ())]
    why = "There's no AI set up. Open MCOS AI and pick one."
    for cid, model in left:
        brain = assistant.Assistant(lambda req: None, None, True)
        brain.guard, brain.unattended = guard.Guard(chat), t
        conn = connections.get(cid)
        try:
            brain.ask(conn, model, chat["system"], chat["messages"], lambda kind, data: None,
                      connections.model_context(model) if cid == "local" else None)
            why = ""
            break
        except providers.ProviderError as e:
            why = str(e)
            chat["messages"] = providers.repair(chat["messages"])
            if not e.away:
                break
    if why:
        chat["messages"].append({"role": "assistant", "text": f"This didn't work: {why}", "calls": []})
    chats.save(chat)
    notify(t["name"], "It didn't work. Open MCOS AI to see why." if why else "It's done. The answer is in MCOS AI.")
    return chat


def notify(title, text):
    if not osdep.LINUX:
        osdep.notify(title, text)
    elif shutil.which("notify-send"):
        try:
            subprocess.run(["notify-send", "-a", "MCOS AI", "-i", "mcos-local-ai", title, text], timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
