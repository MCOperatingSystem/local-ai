# SPDX-License-Identifier: GPL-3.0-or-later
"""The real MCOS AI window against a fake AI company and a small website: connects a key, chats,
sets up an own AI, asks before it writes, uses the browser, stops, keeps a private chat locked,
and connects to a home PC. The AI's browser needs a screen: xvfb-run python3 tests/e2e_ui.py (the window
itself can do with QT_QPA_PLATFORM=offscreen). Give a folder to keep pictures of each screen."""

import http.server
import json
import os
import sys
import tempfile
import threading
import time
import types
from unittest import mock

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None

import PyQt6.QtWebEngineWidgets  # noqa: E402,F401
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton  # noqa: E402

from mcos_local_ai import (cards, chats, config, connect, connections, home, localai,  # noqa: E402
                           jobs, ollama, overseers, own_browser, paths, picker, remote, secure, ui)

TARGET = os.path.join(HOME, "list.txt")
posted, requests, slow = [], [], threading.Event()


def call(name, **args):
    return [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"c{len(requests)}",
             "function": {"name": name, "arguments": json.dumps(args)}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]


def say(text):
    return [{"choices": [{"delta": {"content": text[i:i + 7]}}]} for i in range(0, len(text), 7)
            ] + [{"choices": [{"delta": {}, "finish_reason": "stop"}]}]


ANSWER = """Here's a small plan for **Saturday**:

1. Buy bread and cheese
2. Pick up the parcel

| Shop | Opens |
|---|---|
| Bakery | 7:00 |
| Post office | 9:00 |

And the script you asked for:

```bash
echo "hello from MCOS AI"
```

I saved the list in your home folder."""


class FakeOllama(http.server.BaseHTTPRequestHandler):
    """The runner on this computer (and, through home.Host, on the "home PC")."""
    have, asked, vote = set(), [], "allow"

    def do_GET(self):
        self.out({"version": "0", "models": [{"name": n} for n in self.have]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/pull":
            self.have.add(body["model"])
            return self.out({"completed": 5, "total": 10}, {"status": "success"})
        if self.path == "/api/show":
            return self.out({"details": {}})
        if body.get("format"):            # the small AI that guards the online one
            return self.out({"message": {"content": json.dumps(
                {"secrets": [], "does": "It isn't what they asked.", "harm": "other harm",
                 "vote": self.vote, "final": False})}})
        self.asked.append(body)
        self.out({"message": {"content": "Hi from " + body["model"]}}, {"done": True})

    def out(self, *rows):
        self.send_response(200)
        self.end_headers()
        for x in rows:
            self.wfile.write(json.dumps(x).encode() + b"\n")

    def log_message(self, *a):
        pass


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/v1/models":
            return self.send(json.dumps({"data": [{"id": "smart-1"}, {"id": "tiny-image"}]}))
        q = self.path.partition("?")[2]
        self.send("<title>Library</title><h1>Town library</h1><form><input name=q "
                  "aria-label='Search books'><button>Search</button></form><form method=post>"
                  "<input type=password name=p aria-label=Password></form>"
                  f"<p>{'Found: The Hobbit' if 'hobbit' in q.lower() else 'Open 9 to 17'}</p>",
                  "text/html")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(body)
        last = body["messages"][-1]
        done = [m for m in body["messages"] if m["role"] == "tool"]
        users = [m["content"] for m in body["messages"] if m["role"] == "user"]
        if "wait" in users[-1]:
            self.start()
            for ev in say("This takes long "):
                self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                if ev["choices"][0].get("finish_reason"):
                    break
                self.wfile.flush()
                slow.wait(20)
            return
        if "You lead a group" in users[-1]:
            out = say("Shared out.") if last["role"] == "tool" else call(
                "share_out", shared="Folder ~/farm, the farm is called Mossy Hill", parts=["The fields", "The animals"])
        elif "Your part, do only this" in users[-1] or "All parts are done" in users[-1]:
            out = say("The fields are in fields.py." if "this:\nThe fields" in users[-1] else "The animals are in "
                      "animals.py." if "this:\nThe animals" in users[-1] else "The farm game is in ~/farm and starts.")
        elif "Check the result" in users[-1]:
            out = say("OK")
        elif "farm game" in users[-1]:
            out = [call("agents_start", kind="code", count=2, task="Make a small farm game in ~/farm"),
                   say("I've started them."), say("Your farm game is in the folder farm.")][len(done)]
        elif "Together" in users[-1]:
            out = [call("team_send", to="This PC", message="Say hi to Matt"), call("team_wait"),
                   say("The other one says hi.")][len(done)]
        elif "library" in users[-1]:
            n = len(done) - len([m for m in done if m["tool_call_id"] in ("c1",)])
            out = (call("browser_open", url=WEB + "/") if n == 0 else
                   call("browser_type", number=1, text="Hobbit", send=True) if n == 1 else
                   say("They have it." if "The Hobbit" in last["content"] else "Not there."))
        elif "Build" in users[-1]:
            out = say("The build waits for an answer. Shall I overwrite the old one?") if done else call(
                "run_command", why="Build it", command="echo '[1/3] Compiling main.c'; sleep 1; echo '[2/3] "
                "Linking game'; echo 'Overwrite the old build? [y/N]'; sleep 60")
        elif not done:
            out = call("write_file", path=TARGET, content="bread\ncheese\n")
        else:
            out = say(ANSWER)
        self.start()
        for ev in out:
            self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

    def send(self, text, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
WEB = f"http://127.0.0.1:{srv.server_port}"
runner = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
threading.Thread(target=runner.serve_forever, daemon=True).start()
ollama.API = f"http://127.0.0.1:{runner.server_port}"


def choice(name, speed):
    return picker.Choice({"id": name, "name": name.title(), "ollama": name + ":1b"},
                         types.SimpleNamespace(ok=True, label="Fast", speed=speed, reason=""), 1)


localai.pair = lambda: (None, [(choice("rabbit", 50), "fast"), (choice("owl", 9), "smart")])
localai.offline = lambda: (None, [(choice("rabbit", 50), "fast")])
localai.find = lambda use="chat": (None, [choice("owl", 9)], [])

app = QApplication([sys.argv[0]])
ui.look(app)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: None)


def until(what, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if what():
            return
        time.sleep(0.01)
    raise SystemExit(f"timed out waiting: {what.__code__.co_firstlineno}")


def shot(win, name):
    for _ in range(15):
        app.processEvents()
        time.sleep(0.02)
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        win.grab().save(os.path.join(SHOTS, name + ".png"))


def write(win, text):
    win.composer.box.setPlainText(text)
    QTest.keyClick(win.composer.box, Qt.Key.Key_Return)


def allow(win, which=0):
    until(lambda: win.ask_card is not None)
    card = win.ask_card
    shot(win, f"ask-{len(requests)}")
    QTest.mouseClick(card.findChildren(QPushButton)[which], Qt.MouseButton.LeftButton)


w = ui.Window()
w.show()
first = w.stack.currentWidget()
assert isinstance(first, connect.WelcomePage) and not w.side.isVisible(), "the choice comes first"
assert first.plan_btn.text().startswith("Use my ChatGPT plan") and not w.setup.job
shot(w, "0-first-start")
first.key_btn.click()
assert first.keys.isVisible() and not first.options.isVisible()
shot(w, "0-key")
first.cancel()
with mock.patch.object(connect.chatgpt, "sign_in", side_effect=RuntimeError("no luck")):
    first.plan_btn.click()
    assert first.signing.isVisible()
    until(lambda: first.note.text())
assert first.note.text() == "no luck" and first.options.isVisible()
w.open_settings()
assert not w.findChildren(cards.LocalCard)[0].findChildren(ui.QLineEdit), "advanced is off"
shot(w, "1-settings")
s = w.stack.currentWidget()
assert s.findChildren(cards.BrowsersCard)
w.new_chat()
first = w.stack.currentWidget()
assert isinstance(first, connect.WelcomePage)
first.go("key")
s = first.form
s.kind.setCurrentIndex(s.kind.findData("custom"))
s.name.setText("Test AI")
s.base.setText("http://8.8.8.8/v1")
s.connect_key()
assert "encrypted" in first.note.text()
s.base.setText(WEB + "/v1")
s.key.setText("k")
s.connect_key()
until(lambda: w.stack.currentWidget() is w.chat_page)
assert w.choice[1] == "smart-1" and w.side.isVisible()
# an own AI for offline use comes along by itself, and doesn't take over
until(lambda: w.setup.job is None)
assert not w.setup.error, w.setup.error
assert [n for _, n, _ in connections.local_models()] == ["Rabbit"]
assert w.choice[1] == "smart-1"
shot(w, "2-new-chat")

assert w.composer.mode.text().startswith("Works on its own")
write(w, "Plan my Saturday and save the shopping list")
until(lambda: w.worker is None or w.ask_card is not None)
assert w.ask_card is None, "it asked"
assert open(TARGET).read() == "bread\ncheese\n"
assert w.chat["messages"][-1]["text"] == ANSWER
shot(w, "3-answer")

# an overseer of another maker came along by itself, and its no is shown
assert config.load()["overseers"] == [overseers.OVERSEERS[0].tag] and not w.setup.guards_off
os.remove(TARGET)
FakeOllama.vote = "decline"
w.new_chat()
write(w, "Plan my Saturday and save the shopping list")
until(lambda: w.worker is None or w.ask_card is not None)
assert w.ask_card is None and not os.path.exists(TARGET)
assert any(x.text().startswith("✋") for x in w.talk.findChildren(QLabel))
shot(w, "3-declined")
FakeOllama.vote = "allow"
w.open_settings()
card = w.findChildren(cards.SecurityCard)[-1]
assert card.levels["low"].isChecked()
shot(w, "3-security")
card.levels["medium"].click()
until(lambda: w.setup.job is None)
assert len(config.load()["overseers"]) == 2 and card.state.text().startswith("✓")
w.stack.currentWidget().ensureWidgetVisible(card)
shot(w, "3-security")
# a build shows what it prints while it runs, and one that hangs is noticed
w.new_chat()
with mock.patch.object(jobs, "QUIET", 4):
    write(w, "Build my test project")
    until(lambda: w.step is not None and "Overwrite" in w.step.printed)
    assert not w.step.body.isHidden() and "[2/3]" in w.step.body.toPlainText()
    shot(w, "3-build-running")
    until(lambda: w.worker is None)
assert any(x.text().startswith("⏱ Nothing moved") for x in w.talk.findChildren(QLabel))
assert "Stopped: for 4 seconds" in w.chat["messages"][-2]["text"], w.chat["messages"][-2]
shot(w, "3-build-stuck")
w.new_chat()
w.composer.set_mode(False)
assert w.composer.mode.text().startswith("Asks first") and config.load()["works_alone"] is False
write(w, "Is The Hobbit in the library? Use the browser")
allow(w, 1)                                # this site for the whole chat
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "They have it.", w.chat["messages"][-3:]
w.tick()
assert w.composer.look.isVisible()         # the button that shows it
shot(w, "4-browser")
with mock.patch.object(own_browser, "show") as show:       # (e2e_browser.py has the real one: here it would take the keys)
    w.composer.look.click()
    until(lambda: show.called)
assert w.browser.read()["title"] and own_browser.window().alive()

# a stopped answer keeps what was written, and the chat goes on
write(w, "wait please")
until(lambda: w.pending)
w.stop()
assert w.worker is None and w.chat["messages"][-1]["role"] == "assistant"
slow.set()
write(w, "Is it in the library now? Look again")
until(lambda: w.worker is None)
n = len(w.chat["messages"])

# messages sent while it answers wait their turn: they can be changed, taken out or sent at once
def waiting():
    return [m["text"] for m in w.waiting]


def asked():
    return [m["text"] for m in w.chat["messages"] if m["role"] == "user"]


saved = w.chat["id"]
w.new_chat()
w.composer.set_mode(True)
slow.clear()
write(w, "wait for the queue")
until(lambda: w.pending)
assert w.composer.halt.isVisible() and not w.composer.go.isVisible()
for text in ("first & foremost", "second", "third", "fourth"):
    write(w, text)
assert waiting() == ["first & foremost", "second", "third", "fourth"] and len(asked()) == 1
w.composer.box.setPlainText("still typing")
assert w.composer.halt.isVisible() and w.composer.go.isVisible()
shot(w, "4-queue")
w.composer.box.clear()


def press(what, at):
    QTest.mouseClick([b for b in w.composer.queue.widget().findChildren(ui.QToolButton)
                      if b.text() == what][at], Qt.MouseButton.LeftButton)


press("✕", 1)
press("third", 0)
assert w.composer.box.toPlainText() == "third" and waiting() == ["first & foremost", "fourth"]
write(w, "third, changed")
slow.set()
until(lambda: w.worker is None and not w.waiting)
assert asked() == ["wait for the queue", "first & foremost", "fourth", "third, changed"], asked()
assert w.chat["messages"][-1]["role"] == "assistant" and w.composer.queue.isHidden()
# a stop stops everything; what waits goes on when they say so
slow.clear()
write(w, "wait again")
until(lambda: w.pending)
write(w, "after the stop")
write(w, "and the last")
w.stop()
app.processEvents()
assert w.worker is None and waiting() == ["after the stop", "and the last"]
press("Send now", 1)
until(lambda: w.worker is None and not w.waiting)
assert asked()[-3:] == ["wait again", "and the last", "after the stop"], asked()
# another chat never gets them
write(w, "wait once more")
until(lambda: w.pending)
write(w, "not for the next chat")
w.new_chat()
assert not w.waiting and w.worker is None and w.composer.queue.isHidden()
slow.set()

# a message written while a manager's coder works is answered while it goes on, and nothing in the window stops the coder
BOSS, CODER = "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M", "qwen3.6:35b"
coding, coded, ended = threading.Event(), threading.Event(), []


def answers(conn, model, system, messages, tools, event, cancelled, ctx=None):
    done, said = [m for m in messages if m["role"] == "tool"], "Coder 1 made the game."
    calls = []
    if 'You\'re the agent "' in system:
        coding.set()
        while not coded.wait(0.05):
            if cancelled():
                ended.append("stopped")
                raise ui.providers.Cancelled()
        ended.append("finished")
    elif w.worker.team.aside:
        said = "Yes, the one from Chrome. Coder 1 is writing it."
    elif not done:
        said, calls = "", [{"id": "a1", "name": "agents_start", "args": {"kind": "code", "task": "The dino game"}}]
    elif len(done) == 1:
        said, calls = "", [{"id": "a2", "name": "team_wait", "args": {}}]
    if said:
        event("text", said)
    return {"role": "assistant", "text": said, "calls": calls}


w.new_chat()
before = w.choice
with mock.patch.object(ui.providers, "stream", answers), mock.patch.object(
        connections, "local_models", lambda: [(BOSS, "Gemma 4 E4B", 16384), (CODER, "Qwen3.6 35B", 16384)]), mock.patch.object(
        ui.crew.Crew, "fits", lambda s: (1, 16384)), mock.patch.object(ui.crew.Crew, "own_place", lambda s: True), mock.patch.object(
        ui.assistant.Assistant, "wake", lambda *a: None):
    w.choice, w.chat["manager"] = ("local", BOSS), True
    write(w, "make a dino game")
    until(coding.is_set)
    worker = w.worker
    write(w, "you know what dino game im talking about right?")
    assert "Send now" not in [b.text() for b in w.composer.queue.widget().findChildren(ui.QToolButton)]
    until(lambda: any("the one from Chrome" in (m.get("text") or "") for m in w.chat["messages"]))
    assert w.worker is worker and not ended and worker.team.working, "the coder was stopped"
    until(lambda: not w.waiting)
    shot(w, "4-answered-while-coding")
    coded.set()
    until(lambda: w.worker is None)
assert ended == ["finished"], ended
texts = [m["text"] for m in w.chat["messages"] if m["role"] != "tool" and m["text"]]
assert texts == ["make a dino game", "you know what dino game im talking about right?",
                 "Yes, the one from Chrome. Coder 1 is writing it.", "Coder 1 made the game."], texts
w.new_chat()
w.choice = before
w._open_item(next(w.list.item(i) for i in range(w.list.count())
                  if w.list.item(i).data(Qt.ItemDataRole.UserRole) == saved))
w.composer.set_mode(False)
w.new_chat()
assert [c[0] for c in chats.listing("hobbit")] == [saved]
w.search.setText("hobbit")
w._open_item(w.list.item(0))
assert w.chat["id"] == saved and len(w.chat["messages"]) == n
w.search.clear()

# no internet: the own AI answers, and says so
w.new_chat()
conn = connections.saved()[0]
connections.save({**conn, "base": "http://127.0.0.1:1/v1"})
write(w, "are you there?")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Hi from rabbit:1b", w.chat["messages"]
assert any("Rabbit on this PC answers" in x.text() for x in w.talk.findChildren(QLabel))
assert w.choice[1] == "smart-1", "the next question tries the online one again"
shot(w, "3-offline")
connections.save(conn)

# a password stays here: the chat shows it, the company gets a stand-in, the disk neither
w.new_chat()
write(w, "my root password is hunter22, use it when needed")
allow(w, 2)
until(lambda: w.worker is None)
assert "hunter22" not in json.dumps(requests[-1]) and w.chat["secrets"][0]["id"] in json.dumps(
    requests[-1])
assert "hunter22" in w.chat["messages"][0]["text"]
assert any("random stand-in" in x.text() for x in w.talk.findChildren(QLabel))
assert "hunter22" not in open(chats._path(w.chat["id"])).read()
shot(w, "3-password")

# one click gets a quick and a smart AI, and both can be picked
w.setup.start()
until(lambda: w.setup.job is None)
assert not w.setup.error, w.setup.error
assert [n for _, _, n in connections.choices()][:2] == ["Rabbit", "Owl"]
w.pick_model("local", "rabbit:1b")
w.new_chat()
write(w, "hello")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Hi from rabbit:1b" and FakeOllama.asked[-1]["tools"]

# full autonomy: only for an own AI, off until it's switched on
modes = w.composer.mode.menu()
modes.aboutToShow.emit()
assert w.composer.mode.text().startswith("Asks first") and w.composer.full.isEnabled()
w.composer.full.trigger()
assert w.composer.mode.text().startswith("Full autonomy") and config.load()["full_autonomy"] is True
shot(w, "11-full-autonomy")
w.pick_model(conn["id"], "smart-1")
modes.aboutToShow.emit()
assert w.composer.mode.text().startswith("Works on its own") and not w.composer.full.isEnabled()

# a team: an online AI and one on this PC write to each other
w.new_chat()
w.composer.mates.aboutToShow.emit()
mate = next(a for a in w.composer.mates.actions() if a.text() == "Rabbit (this PC)")
mate.trigger()
assert w.composer.team.text().startswith("Team of 2") and w.chat["team"] == [["local", "rabbit:1b", "here"]]
until(lambda: w.setup.job is None)
write(w, "Together, please")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "The other one says hi.", w.chat["messages"]
assert "Say hi to Matt" in json.dumps(FakeOllama.asked[-1]) and "Hi from rabbit" in json.dumps(requests[-1])
said = [x.text() for x in w.talk.findChildren(QLabel)]
assert "💬 Test AI → This PC: Say hi to Matt" in said and any("This PC → Test AI" in x for x in said), said
shot(w, "12-team")
w.pick_mate(None)
assert w.composer.team.text().startswith("Team ▾")

# a manager: its agents share the work out, and the chat shows one line for them
w.new_chat()
w.composer.mates.aboutToShow.emit()
w.composer.mates.actions()[0].trigger()
assert w.composer.team.text().startswith("Manager ▾") and w.chat["manager"]
w.composer.mates.aboutToShow.emit()
assert [a.text() for a in w.composer.mates.actions() if a.isChecked()] == ["A manager that hands out the work", "Test AI"]
w.composer.mates.popup(w.composer.team.mapToGlobal(w.composer.team.rect().topLeft()))
shot(w.composer.mates, "12-manager-menu")
w.composer.mates.hide()
until(lambda: w.setup.job is None)
write(w, "Make me a farm game with two coders")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Your farm game is in the folder farm.", w.chat["messages"]
crew_step = next(x for x in w.talk.findChildren(ui.Step) if x.title.startswith("2 Coders"))
assert "2 of 2 parts done" in crew_step.title and crew_step.state == "✓", crew_step.title
for t in ("The fields are in fields.py", "Coder 2 checks the result", "The farm game is in ~/farm"):
    assert t in crew_step.details, crew_step.details
crew_step.flip()
shot(w, "12-manager")
w.composer.mates.aboutToShow.emit()
w.composer.mates.actions()[0].trigger()
assert w.composer.team.text().startswith("Team ▾")
w.composer.set_mode(False)
w.pick_model("local", "rabbit:1b")

# a private chat: encrypted, not in the list, no tools, locked by Esc
listed = len(chats.listing())
w.open_private()
shot(w, "5-private")
page = w.stack.currentWidget()
# without a passphrase: nothing on the disk, exported on request, gone after Esc
page.quick.click()
until(lambda: w.private())
write(w, "whispered words")
until(lambda: w.worker is None)
shot(w, "5-private-unsaved")
w.showMinimized()
app.processEvents()
w.showNormal()
app.processEvents()
assert w.unsaved() and len(w.chat["messages"]) == 2, "minimising doesn't lose it"
w.open_settings()
w.back_to_chat()
assert w.unsaved() and len(w.chat["messages"]) == 2
out = os.path.join(HOME, "private.md")
with mock.patch.object(ui.QFileDialog, "getSaveFileName", lambda *a: (out, "")):
    w.export(None)
    until(lambda: os.path.exists(out))
until(lambda: "isn't encrypted" in w.said)
assert "whispered words" in open(out).read() and "Hi from owl:1b" in open(out).read()
with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
    w.open_private()
    assert w.unsaved() and w.private_btn.isChecked()
assert not os.path.exists(paths.chats())
for d, _, fs in os.walk(os.environ["MCOS_LOCAL_AI_HOME"]):
    for f in (os.path.join(d, f) for f in fs):
        # (the open browser's lock is a link to nowhere)
        assert not os.path.isfile(f) or "whispered" not in open(f, errors="replace").read(), f
QTest.keyClick(w, Qt.Key.Key_Escape)
until(lambda: not w.private())
assert w.chat["messages"] == [] and len(chats.listing()) == listed
# on a server of the Server Link network
rack = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("Rack", (FakeOllama,), {"have": set(), "asked": []}))
threading.Thread(target=rack.serve_forever, daemon=True).start()
Rack, link = rack.RequestHandlerClass, os.path.join(HOME, "config", "server-link")
os.makedirs(link)
os.environ["XDG_CONFIG_HOME"] = os.path.dirname(link)
with open(os.path.join(link, "ai-computers.json"), "w") as f:
    json.dump({"computers": [{"server": "r1", "name": "Rack", "host": f"127.0.0.1:{rack.server_port}", "specs": {}}]}, f)
w.open_private()
page = w.stack.currentWidget()
page.where.setCurrentIndex(1)
page.where.activated.emit(1)
shot(w, "5-private-server")
page.a.setText("battery staple")
page.b.setText("battery staple")
mine = len(FakeOllama.asked)
page.create()
until(lambda: w.private())
write(w, "on the rack")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Hi from owl:1b" and Rack.have == {"owl:1b"}, w.chat["messages"]
assert len(Rack.asked) == 1 and len(FakeOllama.asked) == mine and "Rack" in w.foot.text()
os.remove(os.path.join(link, "ai-computers.json"))
write(w, "are you there?")
until(lambda: w.worker is None)
assert len(Rack.asked) == 1 and len(FakeOllama.asked) == mine and w.chat["messages"][-1]["role"] == "user"
QTest.keyClick(w, Qt.Key.Key_Escape)
until(lambda: not w.private())
w.open_private()
page = w.stack.currentWidget()
page.old.setText("battery staple")
page.open()
assert "isn't on" in page.note.text()
page.where.setCurrentIndex(0)
page.where.activated.emit(0)
page.open()                               # it moves to this PC
until(lambda: w.private())
assert w.chat["messages"][0]["text"] == "on the rack" and "this PC" in w.foot.text()
QTest.keyClick(w, Qt.Key.Key_Escape)
w.open_private()
page = w.stack.currentWidget()
page.old.setText("wrong one")
page.open()
assert "doesn't open" in page.note.text()
page.a.setText("correct horse")
page.b.setText("correct horse")
page.create()
until(lambda: w.private())
write(w, "a secret")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Hi from owl:1b" and "tools" not in FakeOllama.asked[-1]
shot(w, "6-private-chat")
pid = w.chat["vault"].pid
QTest.keyClick(w, Qt.Key.Key_Escape)
until(lambda: not w.private())
assert w.chat["messages"] == [] and len(chats.listing()) == listed
assert "secret" not in open(secure.vault_path(pid)).read()
w.open_private()
page = w.stack.currentWidget()
page.old.setText("correct horse")
page.open()
assert [m["text"] for m in w.chat["messages"]] == ["a secret", "Hi from owl:1b"]
w.open_settings()
assert w.chat is None

# the home PC (here: this computer, over the real encrypted connection)
w.new_chat()
w.host.stop()
home.share(True)
host = home.Host(0)
host.open()
code = home.new_code()
w.set_home(True)
page = w.stack.currentWidget()
assert isinstance(page, ui.HomePage)
shot(w, "8-home")
page.code.setText(code)
page.address.setText(f"127.0.0.1:{host.port}")
page.connect_home()
until(lambda: remote.active() or page.note.text())
assert remote.active(), page.note.text()
until(lambda: w.stack.currentWidget() is not page)
assert w.home_btn.isChecked() and w.choice is None, "nothing is set up there yet"
shot(w, "9-home-start")
assert isinstance(w.stack.currentWidget(), connect.WelcomePage)
w.stack.currentWidget().local.click()
until(lambda: w.setup.job is None)
assert w.choice == ("local", "owl:1b")
write(w, "hello home")
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "Hi from owl:1b", w.chat["messages"]
# a private chat stays on this computer, also now
with mock.patch.object(home, "open_url", side_effect=AssertionError("left this computer")):
    w.open_private()
    page = w.stack.currentWidget()
    page.old.setText("correct horse")
    page.open()
    write(w, "still here?")
    until(lambda: w.worker is None)
    assert w.chat["messages"][-1]["text"] == "Hi from owl:1b", w.chat["messages"]
    assert "this PC" in w.foot.text()
w.new_chat()
w.set_home(False)
assert w.here_btn.isChecked() and not remote.active() and w.choice[0] == "local"
w.open_settings()
shot(w, "10-settings-full")
host.close()
w.new_chat()
ui.LIGHT.update(ui.DARK)
ui.look(app)
w._open_item(w.list.item(0))
shot(w, "7-dark")
w.close()
for t in list(ui._ending):
    t.wait(3000)
w.deleteLater()
app.processEvents()
print("ok")
sys.stdout.flush()
os._exit(0)
