#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end "use a browser for me" with a real vision model (CI, needs internet): the
smallest Qwen3-VL from the catalog drives the window's browser on a small test page: type a
name into a box and press the button."""

import json
import os
import sys
import tempfile
import threading
import time

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import PyQt6.QtWebEngineWidgets  # noqa: E402,F401
from PyQt6.QtCore import QUrl  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from mcos_local_ai import computer, ollama  # noqa: E402

PAGE = """<html><body style="margin:0;font:20px sans-serif">
<h2 style="position:absolute;left:40px;top:10px">Sign the guest book</h2>
<input id="n" placeholder="Your name" style="position:absolute;left:40px;top:120px;width:360px;
 height:48px;font-size:22px">
<button style="position:absolute;left:440px;top:120px;width:160px;height:48px;font-size:22px"
 onclick="document.title='saved:'+document.getElementById('n').value">Add to list</button>
</body></html>"""

with open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")) as f:
    vl = [m for m in json.load(f)["models"] if m.get("vision")]
name = min(vl, key=lambda m: m["params_b"])["ollama"]
ollama.start(print)
assert ollama.pull(name), "pull failed"
print("model:", name, flush=True)

page = os.path.join(tempfile.mkdtemp(), "guest.html")
with open(page, "w") as f:
    f.write(PAGE)

app = QApplication(sys.argv)
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from mcos_local_ai.computer_page import BrowserScreen  # noqa: E402

view = QWebEngineView()
view.resize(1024, 640)
view.show()
view.load(QUrl.fromLocalFile(page))
screen = BrowserScreen(view)
result = {}


def work():
    time.sleep(5)
    try:
        agent = computer.Agent(name, screen, lambda t: print(t, flush=True),
                               lambda q: (print("asked:", q, flush=True), "yes")[1])
        computer.MAX_STEPS = 12
        result["out"] = agent.run('Type "Robin" into the name box and press "Add to list".')
    except Exception as e:  # noqa: BLE001
        result["out"] = f"error: {e}"
    result["title"] = screen.gui.run(view.title)
    app.exit(0)


threading.Thread(target=work, daemon=True).start()
app.exec()
print("result:", result, flush=True)
assert result.get("title") == "saved:Robin", result
print("OK: the model filled in the page and pressed the button")
