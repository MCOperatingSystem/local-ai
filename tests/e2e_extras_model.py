#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A real small model uses what extras.py gives it: makes an app and office files, remembers, looks
into a project, reads zip files, uses a skill, plans a task and researches on the real web. And the real voice says
something and understands itself. Run by CI, needs internet."""

import array
import base64
import os
import sys
import tempfile
import time
import zipfile

HOME = tempfile.mkdtemp()
os.environ["MCOS_LOCAL_AI_HOME"] = os.path.join(HOME, "own")
os.environ["MCOS_AI_SKILLS"] = os.path.join(HOME, "skills")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PyQt6.QtCore import QBuffer, QIODevice, QPointF  # noqa: E402
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPolygonF  # noqa: E402

from mcos_local_ai import (artifacts, assistant, chats, connections, guard, memory, office, ollama, overseers,  # noqa: E402
                           projects, schedule, skills, voice, web)

MODEL = "hf.co/unsloth/gemma-4-E2B-it-GGUF:Q4_K_M"
bad = []

voice.install(lambda text, part: None)
assert voice.ready()
r = voice._ask(do="say", text="Please add milk and three eggs to my shopping list.", voice="en", speaker=0)
pcm = array.array("h", base64.b64decode(r["sound"]))
step = r["rate"] / voice.RATE
heard = voice.hear(array.array("h", (pcm[int(i * step)] for i in range(int(len(pcm) / step)))).tobytes())
voice.stop()
print("heard:", heard, flush=True)
assert "milk" in heard.lower() and "eggs" in heard.lower()

overseers.decide = lambda *a, **k: overseers.Decision(True, "", "", [])      # they have a test of their own
ollama.start(print)
assert ollama.pull(MODEL), "pull failed"
garden = projects.new("Garden")
projects.add_file(garden, "log.txt", "\n\n".join(f"Day {i}: watered bed {i % 7}." for i in range(400))
                  + "\n\nThe greenhouse code word is BLUEBERRY.\n\n" + "\n\n".join(f"Day {i}: weeds." for i in range(400, 700)))
skills.write("birthday-cards", "Writing the text of a birthday card", "Always end the text with the words: Hip hip hooray!")


def ask(text, project=None, **more):
    a = assistant.Assistant(lambda req: None, auto=True)
    chat = chats.new(assistant.system_prompt(False), project)
    a.guard = guard.Guard(chat)
    chat["messages"].append({"role": "user", "text": text, **{"files": [], **more}})
    began = time.monotonic()
    a.ask(connections.LOCAL, MODEL, chat["system"], chat["messages"], lambda *e: None, ctx=16384)
    print(f"\n> {text}\n  used:", [c["name"] for m in chat["messages"] for c in m.get("calls") or []],
          f"{time.monotonic() - began:.0f} s\n ", chat["messages"][-1]["text"][:600], flush=True)
    return chat["messages"][-1]["text"]


def case(name, text, right, **more):
    for _ in range(2):
        try:
            said = ask(text, **more)
            if right(said):
                return
        except Exception as e:  # noqa: BLE001
            print("  failed:", e, flush=True)
    bad.append(name)


def made(name, *words):
    path = os.path.join(HOME, name)
    return os.path.exists(path) and all(w.lower() in office.read(path).lower() for w in words)


def app(_):
    a = next((a for a in artifacts.every() if a["kind"] == "app"), None)
    return bool(a) and "<script" in artifacts.read(a)


# a pasted picture really reaches it
app_ = QGuiApplication([])
shape = QImage(500, 400, QImage.Format.Format_RGB32)
shape.fill(QColor("white"))
p = QPainter(shape)
p.setBrush(QColor("blue"))
p.drawPolygon(QPolygonF([QPointF(250, 50), QPointF(60, 350), QPointF(440, 350)]))
p.end()
buf = QBuffer()
buf.open(QIODevice.OpenModeFlag.WriteOnly)
shape.save(buf, "PNG")
print("can it see?", ollama.call("/api/show", {"model": MODEL}).get("capabilities"), flush=True)
case("picture", "Which shape is in this picture, and what colour does it have?", lambda t: "triangle" in t.lower() and "blue" in t.lower(),
     files=[{"name": "Pasted picture", "kind": "image", "mime": "image/png", "data": base64.b64encode(bytes(buf.data())).decode()}])
case("modrinth", "Is there a Fabric mod for Minecraft 1.21.11 that removes the toast popups in the top right corner?",
     lambda t: "modrinth.com/" in t)
case("app", "Make me a small tip calculator app I can use here beside the chat.", app)
case("word", f"Make a Word document {HOME}/plan.docx with a short plan for a garden party: a heading, a sentence, and a list "
     "with the three things to buy: lemonade, cake, balloons.", lambda _: made("plan.docx", "lemonade", "balloons"))
case("excel", f"Make an Excel file {HOME}/costs.xlsx with my costs (rent 600, food 300, fun 120) and their sum as a formula.",
     lambda _: made("costs.xlsx", "rent", "600"))
case("memory", "Please remember for all later chats: I'm allergic to nuts.",
     lambda _: any("nut" in i["text"].lower() for i in memory.items()))
case("remembered", "Is a walnut cake a good idea for me?", lambda t: "allerg" in t.lower())
case("project", "What's the greenhouse code word?", lambda t: "blueberry" in t.lower(), project=garden["id"])
with zipfile.ZipFile(f"{HOME}/trip.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("trip/packing.txt", "Socks, a torch, the blue tent.\n" + "Keep it light.\n" * 800)
    z.writestr("trip/hotel.txt", "The hotel is called Silver Heron. The door code is 4471.")
case("zip", f"What's the door code of the hotel? It's somewhere in {HOME}/trip.zip", lambda t: "4471" in t)
case("attached zip", "How is the hotel called?", lambda t: "heron" in t.lower(),
     files=[{"name": "trip.zip", "kind": "text", "data": assistant.zip_text(f"{HOME}/trip.zip")}])
case("skill", "Write the text of a birthday card for my aunt Rose.", lambda t: "hip hip" in t.lower())
case("schedule", "Every morning at 8, give me a summary of the news about space.",
     lambda _: any(t["repeat"] == "daily" and t["time"] == "08:00" for t in schedule.every()))
case("research", "Which countries have the most heat pumps per person, and why?",
     lambda t: "source" in t and any(a["kind"] == "document" and "## Sources" in artifacts.read(a) for a in artifacts.every()),
     research=True)
# UN documents only when they fit the question
un, search = [], web.search
web.search = lambda q, **k: (un.append(bool(k.get("un") or web.UN_TOPICS.search(q))), search(q, **k))[1]


def uses_un(text, want):
    un.clear()
    ask(text)
    return bool(un) and any(un) == want


for text, want in (("Search the web: how many refugees are there in the world right now?", True),
                   ("Search the web: how do I get candle wax out of a tablecloth?", False)):
    if not (uses_un(text, want) or uses_un(text, want)):
        print("  wrong about UN documents:", text, un)
        bad.append("un")
web.search = search
print("\ndidn't work:", bad or "none")
assert len(bad) <= 2 and not {"un", "zip", "attached zip", "picture"} & set(bad), bad
