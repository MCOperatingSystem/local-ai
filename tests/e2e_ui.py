# SPDX-License-Identifier: GPL-3.0-or-later
"""The real MCOS window against a fake AI company and a small website: connects a key, chats,
asks before it writes, uses the browser, stops, and survives a restart. Needs a display (or
QT_QPA_PLATFORM=offscreen). Give a folder to keep pictures of each screen."""

import http.server
import json
import os
import sys
import tempfile
import threading
import time

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None

import PyQt6.QtWebEngineWidgets  # noqa: E402,F401
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from mcos_local_ai import chats, connections, ui  # noqa: E402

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
echo "hello from MCOS"
```

I saved the list in your home folder."""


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
        if "library" in users[-1]:
            n = len(done) - len([m for m in done if m["tool_call_id"] in ("c1",)])
            out = (call("browser_open", url=WEB + "/") if n == 0 else
                   call("browser_type", number=1, text="Hobbit", send=True) if n == 1 else
                   say("They have it." if "The Hobbit" in last["content"] else "Not there."))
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
    QTest.mouseClick(card.findChildren(ui.QPushButton)[which], Qt.MouseButton.LeftButton)


w = ui.Window()
w.show()
assert isinstance(w.stack.currentWidget(), ui.Settings), "the first start shows the AIs"
shot(w, "1-settings")
s = w.stack.currentWidget()
s.kind.setCurrentIndex(s.kind.findData("custom"))
s.name.setText("Test AI")
s.base.setText("http://8.8.8.8/v1")
s.connect_key()
assert "encrypted" in s.note.text()
s.base.setText(WEB + "/v1")
s.key.setText("k")
s.connect_key()
until(lambda: connections.saved())
until(lambda: w.choice)
assert w.choice[1] == "smart-1"
w.new_chat()
shot(w, "2-new-chat")

write(w, "Plan my Saturday and save the shopping list")
allow(w)
until(lambda: w.worker is None)
assert open(TARGET).read() == "bread\ncheese\n"
assert w.chat["messages"][-1]["text"] == ANSWER
shot(w, "3-answer")

write(w, "Is The Hobbit in the library? Use the browser")
allow(w, 1)                                # this site for the whole chat
until(lambda: w.worker is None)
assert w.chat["messages"][-1]["text"] == "They have it.", w.chat["messages"][-3:]
shot(w, "4-browser")

# a stopped answer keeps what was written, and the chat goes on
write(w, "wait please")
until(lambda: w.pending)
w.stop()
assert w.worker is None and w.chat["messages"][-1]["role"] == "assistant"
slow.set()
write(w, "Is it in the library now? Look again")
until(lambda: w.worker is None)
n = len(w.chat["messages"])

saved = w.chat["id"]
w.new_chat()
assert [c[0] for c in chats.listing("hobbit")] == [saved]
w.search.setText("hobbit")
w._open_item(w.list.item(0))
assert w.chat["id"] == saved and len(w.chat["messages"]) == n
w.search.clear()
w.open_more()
shot(w, "5-more")
w.open_tool("support")
shot(w, "6-private")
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
