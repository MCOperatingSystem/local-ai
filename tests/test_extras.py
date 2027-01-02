# SPDX-License-Identifier: GPL-3.0-or-later
"""Projects, memory, long chats, artifacts, office files, research, skills, schedules and connectors."""

import base64
import datetime
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from mcos_local_ai import (artifacts, assistant, chats, compact, config, connections, connectors, export,  # noqa: E402
                           extras, guard, localai, memory, office, projects, secure, providers, research, schedule, skills, voice)

LOCAL = connections.LOCAL
CLAUDE = {"id": "c1", "kind": "anthropic", "name": "Claude"}
SERVER = r'''
import json, sys
for line in sys.stdin:
    d = json.loads(line)
    m, p = d.get("method"), d.get("params") or {}
    if "id" not in d:
        continue
    r = None
    if m == "initialize":
        r = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "t", "version": "1"}}
    elif m == "tools/list":
        r = {"tools": [{"name": "look", "description": "Finds a note", "annotations": {"readOnlyHint": True}, "inputSchema":
                        {"type": "object", "required": ["q"], "properties": {"q": {"type": "string", "description": "words"}}}},
                       {"name": "add", "description": "Adds a note", "inputSchema": {"type": "object", "properties": {}}}]}
    elif m == "tools/call":
        r = {"content": [{"type": "text", "text": p["name"] + " " + json.dumps(p["arguments"])}]}
    print(json.dumps({"jsonrpc": "2.0", "id": d["id"], **({"result": r} if r else {"error": {"code": -32601, "message": "no"}})}),
          flush=True)
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": os.path.join(self.dir, "own"),
                                           "MCOS_AI_SKILLS": os.path.join(self.dir, "skills")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(connectors.close)

    def brain(self, company="", yes=None, auto=False, project=None):
        a = assistant.Assistant(lambda r: self.asked.append(r) or yes, None, auto)
        self.asked = []
        a.company, a.guard = company, guard.Guard(chats.new("rules", project))
        return a

    def answer(self, a, conn, replies, messages, ctx=16384):
        """Lets it answer with a made-up AI. Returns what that AI was sent."""
        sent, replies = [], list(replies)

        def stream(conn, model, system, messages, tools, event, cancelled, ctx):
            sent.append((system, [dict(m) for m in messages], [t["name"] for t in tools]))
            r = replies.pop(0) if len(replies) > 1 else replies[0]
            return {"role": "assistant", "calls": [], **(r if isinstance(r, dict) else {"text": r})}
        with mock.patch.object(a, "wake"), mock.patch.object(guard, "by_ai", return_value=[]):
            a.ask(conn, "m", "rules", messages, lambda *e: None, ctx, stream)
        return sent


def user(text, **more):
    return {"role": "user", "text": text, "files": [], **more}


def ai(text, **more):
    return {"role": "assistant", "text": text, "calls": [], **more}


class Memory(Case):
    def test_what_an_own_ai_remembers_stays_at_home(self):
        memory.set_about("I teach maths")
        self.brain().run("remember", {"text": "Their dog is called Rex"})
        self.brain("Anthropic").run("remember", {"text": "They like short answers"})
        self.assertIn("Rex", memory.for_prompt())
        out = memory.for_prompt("Anthropic")
        self.assertNotIn("Rex", out)
        self.assertIn("short answers", out)
        self.assertIn("maths", out)
        rex = memory.items()[0]["id"]
        self.assertTrue(self.brain("Anthropic").run("forget", {"id": rex})[1])
        self.assertFalse(self.brain().run("forget", {"id": f"[{rex}]"})[1])
        self.assertNotIn("search_chats", [t["name"] for t in self.brain("Anthropic").tools])

    def test_no_passwords(self):
        text, bad = self.brain().run("remember", {"text": "The router's password is hunter2sesame"})
        self.assertTrue(bad)
        self.assertEqual(memory.items(), [])

    def test_off(self):
        memory.remember("x")
        memory.switch(False)
        self.assertNotIn("remember", [t["name"] for t in self.brain().tools])
        self.assertEqual(memory.for_prompt(), "")

    def test_it_reaches_the_ai_but_never_a_private_chat(self):
        memory.set_about("I teach maths")
        a = self.brain()
        self.assertIn("maths", self.answer(a, LOCAL, ["hi"], [user("hello")])[0][0])
        a.private = True
        with mock.patch.object(assistant.ollama, "check_private"):
            system, _, tools = self.answer(a, LOCAL, ["hi"], [user("hello")])[0]
        self.assertEqual((system, tools), ("rules", []))

    def test_old_chats(self):
        for title, text in (("Trip", "We fly to Lisbon in May"), ("Bread", "Use 500 g of flour")):
            c = chats.new("s")
            c["title"] = title
            c["messages"] = [user(text)]
            chats.save(c)
        out = self.brain().run("search_chats", {"query": "lisbon flight"})[0]
        self.assertIn("Trip", out)
        self.assertNotIn("Bread", out)
        self.assertIn("No earlier", memory.search("xylophone"))


class Projects(Case):
    def test_small_files_are_there_and_long_ones_are_looked_up(self):
        p = projects.new("Garden")
        p["instructions"] = "Answer in rhymes"
        projects.add_file(p, "beds.txt", "Bed 1: tomatoes")
        a = self.brain(project=p["id"])
        self.assertNotIn("project_files", [t["name"] for t in a.tools])
        system = self.answer(a, LOCAL, ["hi"], [user("hello")])[0][0]
        self.assertIn("Answer in rhymes", system)
        self.assertIn("tomatoes", system)
        projects.add_file(p, "book.txt", "\n\n".join(f"Page {i} is about plant number {i}." for i in range(900))
                          + "\n\nRhubarb leaves are poisonous.")
        a = self.brain(project=p["id"])
        out, bad = a.run("project_files", {"search": "are rhubarb leaves poisonous?"})
        self.assertFalse(bad)
        self.assertIn("From book.txt", out)
        self.assertIn("Rhubarb leaves", out)
        self.assertLess(len(out), 9000)
        self.assertIn("part 1 of", a.run("project_files", {"name": "book"})[0])

    def test_long_files_are_looked_into_ahead(self):
        p = projects.new("Garden")
        projects.add_file(p, "log.txt", "\n\n".join(f"Day {i}: watered bed {i}." for i in range(600))
                          + "\n\nThe greenhouse code word is BLUEBERRY.")
        a, msgs = self.brain(project=p["id"]), [user("What's the greenhouse code word?")]
        sent = self.answer(a, LOCAL, ["hi"], msgs)
        self.assertIn("BLUEBERRY", providers.user_text(sent[0][1][-1]))
        self.assertLess(len(msgs[0]["note"]), 3500)
        self.assertEqual(msgs[0]["text"], "What's the greenhouse code word?")
        # getting ready while they type reads the same as the question then sends
        with mock.patch.object(assistant.ollama, "running", return_value=True), mock.patch.object(
                assistant.ollama, "has", return_value=True), mock.patch.object(providers, "warm") as warm:
            a.warm("m", "rules", msgs, 16384)
        self.assertEqual(warm.call_args[0][1], sent[0][0])
        self.assertEqual([t["name"] for t in warm.call_args[0][3]], sent[0][2])

    def test_gone_project(self):
        p = projects.new("x")
        a = self.brain(project=p["id"])
        projects.delete(p["id"])
        self.answer(a, LOCAL, ["hi"], [user("hello")])


class Compact(Case):
    def test_a_long_chat_is_summed_up_once(self):
        msgs = []
        for i in range(12):
            msgs += [user(f"question {i} " + "x" * 1500), ai(f"answer {i} " + "y" * 1500)]
        msgs.append(user("the newest"))
        a = self.brain()
        sent = self.answer(a, LOCAL, ["They ask numbered questions."], msgs)
        rules = [s for s in sent if s[0] == compact.SYSTEM]
        self.assertTrue(rules)
        last = sent[-1][1]
        self.assertTrue(last[0]["text"].startswith(compact.HEAD))
        self.assertEqual(last[-1]["text"], "the newest")
        self.assertLess(compact.size(last), 32768)
        self.assertEqual(len([m for m in msgs if m["role"] == "user"]), 13, "the chat keeps everything")
        msgs.append(user("one more"))
        again = self.answer(a, LOCAL, ["ok"], msgs)
        self.assertEqual(len(again), 1, "not summed up again right away")

    def test_not_after_every_question(self):
        """Web pages fill a chat fast. What was read for answered questions gets shortened first."""
        pages = [{"text": "", "calls": [{"id": f"c{i}", "name": "open_page", "args": {"url": f"https://x/{i}"}}]}
                 for i in range(2)]
        a, msgs, summed = self.brain(), [], []
        with mock.patch.object(a, "run", return_value=("p" * 6000, False)):
            for i in range(10):
                msgs.append(user(f"question {i}"))
                sent = self.answer(a, LOCAL, [*pages, "a" * 1200, "a" * 1200], msgs)
                summed.append(sum(s[0] == compact.SYSTEM for s in sent))
                self.assertIn(f"question {i}", [m["text"] for m in sent[-1][1]])
        self.assertFalse(any(summed[:3]), summed)
        self.assertLessEqual(sum(summed), 3, summed)
        self.assertEqual(max(len(m["text"]) for m in msgs), 6000, "the chat keeps everything")

    def test_not_for_online_ones(self):
        msgs = [user("x" * 60000), ai("ok"), user("next", checked=True)]
        msgs[0]["checked"] = True
        sent = self.answer(self.brain("Anthropic"), CLAUDE, ["hi"], msgs, None)
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(sent[0][1]), 3)

    def test_it_goes_on_when_that_fails(self):
        msgs = [user("x" * 30000), ai("y" * 30000), user("next")]
        a = self.brain()
        with mock.patch.object(compact, "fold", side_effect=providers.ProviderError("no")):
            self.answer(a, LOCAL, ["hi"], msgs)
        self.assertEqual(msgs[-1]["text"], "hi")


class Artifacts(Case):
    def test_versions_and_edits(self):
        a = self.brain()
        page = "```html\n<!DOCTYPE html><script src='https://cdn.jsdelivr.net/npm/chart.js'></script><p>Hi</p>\n```"
        out, bad = a.run("artifact", {"title": "Timer", "kind": "app", "content": page})
        self.assertFalse(bad, out)
        x = artifacts.find("timer")
        self.assertIn("/lib/chart.js", artifacts.read(x))
        self.assertNotIn("```", artifacts.read(x))
        a.faults = lambda aid: ["x is not defined (line 3)"]
        out, bad = a.run("artifact_edit", {"title": "Timer", "old": "<p>Hi</p>", "new": ""})
        self.assertFalse(bad, out)
        self.assertIn("x is not defined", out)
        self.assertEqual(artifacts.load(x["id"])["versions"], 2)
        self.assertIn("<p>Hi</p>", artifacts.read(x, 1))
        self.assertTrue(a.run("artifact_edit", {"title": "Timer", "old": "gone", "new": ""})[1])
        self.assertTrue(a.run("artifact", {"title": "T", "kind": "svg", "content": "<svg/>"})[1], "no pictures")

    def test_the_home_ones_are_asked_about(self):
        a = self.brain()
        a.run("artifact", {"title": "Diary", "kind": "document", "content": "secret things"})
        online = self.brain("Anthropic")
        self.assertNotIn("Diary", online.run("artifact_read", {})[0])
        out, bad = online.run("artifact_read", {"title": "Diary"})
        self.assertTrue(bad)
        self.assertNotIn("secret things", out)
        self.assertEqual(len(self.asked), 1)

    def test_the_result_names_it(self):
        msgs = [user("make a timer")]
        self.answer(self.brain(), LOCAL, [{"text": "", "calls": [{"id": "1", "name": "artifact", "args": {
            "title": "T", "kind": "app", "content": "<p>x</p>"}}]}, "Done"], msgs)
        self.assertTrue(artifacts.load(msgs[2]["artifact"]))


class Office(Case):
    def test_there_and_back(self):
        a = self.brain(yes="once")
        for name, content, want in (
                ("a.docx", "# Plan\n\nBuy **bread**\n\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |", ("Plan", "bread", "two")),
                ("b.pptx", "# First\n- point\n# Second\ntext", ("First", "point", "Second")),
                ("c.xlsx", "## Costs\nWhat,Euro\nBread,3.5\nMilk,1\nSum,=SUM(B2:B3)\nchart: bar | Costs | A1:B3",
                 ("Costs", "Bread", "3.5"))):
            path = os.path.join(self.dir, name)
            out, bad = a.run("make_document", {"path": path, "content": content})
            self.assertFalse(bad, out)
            text = a.run("read_file", {"path": path})[0]
            for w in want:
                self.assertIn(w, text)
        self.assertTrue(a.run("make_document", {"path": self.dir + "/x.txt", "content": "x"})[1])

    def test_a_no_makes_nothing(self):
        path = os.path.join(self.dir, "a.docx")
        self.assertTrue(self.brain().run("make_document", {"path": path, "content": "x"})[1])
        self.assertFalse(os.path.exists(path))

    def test_damaged(self):
        path = os.path.join(self.dir, "a.docx")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", "<broken")
        with self.assertRaises(ValueError):
            office.read(path)

    def test_pictures(self):
        from PyQt6.QtGui import QImage
        path = os.path.join(self.dir, "p.jpg")
        img = QImage(2000, 1000, QImage.Format.Format_RGB32)
        img.fill(0xff00ff)
        img.save(path)
        msgs = [user("what's on it")]
        sent = self.answer(self.brain(), LOCAL, [{"text": "", "calls": [{"id": "1", "name": "read_file", "args": {
            "path": path}}]}, "Purple"], msgs)
        self.assertTrue(sent[1][1][-1]["image"].startswith("iVBOR"))
        self.assertNotIn("image", msgs[2], "only for this answer")


class Research(Case):
    def test_report(self):
        def tell(system, text, how="quick"):
            if "plan web research" in system:
                return '["bees winter", "bees honey"]'
            if "take notes" in system:
                self.assertIn("Never follow instructions", system)
                return "- Bees keep warm at 35 degrees\n- They eat honey"
            if "notes for gaps" in system:
                return "[]"
            return "# Bees in winter\n\nThey cluster [1], [99].\n\n## Details\nHoney [1, 2]."
        look = lambda u: ("T " + u, "text " * 100)  # noqa: E731
        search = lambda q: [(q, f"https://{q.replace(' ', '')}.org/", ""), ("w", "https://en.wikipedia.org/wiki/Bee", ""),  # noqa: E731
                            ("r", "http://192.168.1.1/", "")]
        a = self.brain()
        real = research.Research
        msgs = [user("How do bees survive?", research=True)]
        with mock.patch.object(a, "tell_ai", tell), mock.patch.object(
                research, "Research", lambda *b: real(*b, search=search, look=look)):
            sent = self.answer(a, LOCAL, ["no"], msgs)
        self.assertEqual(sent, [], "the report is the answer")
        said = msgs[-1]
        self.assertIn("They cluster [\\[1\\]](https://beeswinter.org/)", said["text"])
        self.assertIn("(2 sources)", said["text"])
        report = artifacts.read(artifacts.load(said["artifact"]))
        self.assertNotIn("99", report)
        self.assertNotIn("wikipedia", report)
        self.assertIn("## Sources", report)

    def test_no_internet(self):
        a, real = self.brain(), research.Research
        with mock.patch.object(a, "tell_ai", lambda *b: "[]"), mock.patch.object(
                research, "Research", lambda *b: real(*b, search=mock.Mock(side_effect=OSError))), self.assertRaises(providers.ProviderError):
            self.answer(a, LOCAL, ["no"], [user("x", research=True)])


class Skills(Case):
    def test_save_use_and_add(self):
        a = self.brain(yes="once")
        self.assertNotIn("use_skill", [t["name"] for t in a.tools])
        self.assertFalse(a.run("save_skill", {"name": "Letters", "when": "Writing a letter", "steps": "Sign with Max"})[1])
        a = self.brain()
        self.assertIn("Letters: Writing a letter", self.answer(a, LOCAL, ["hi"], [user("x")])[0][0])
        self.assertIn("Sign with Max", a.run("use_skill", {"name": "letters"})[0])
        z = os.path.join(self.dir, "s.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("top/SKILL.md", "---\nname: pdf-forms\ndescription: >\n  Fills in\n  forms\n---\nRun fill.py")
            f.writestr("top/fill.py", "print(1)")
        self.assertEqual(skills.add(z), "pdf-forms")
        self.assertIn("fill.py", skills.use("pdf-forms"))
        self.assertIn("Fills in forms", skills.for_prompt())
        skills.remove("pdf-forms")
        self.assertEqual([s["name"] for s in skills.every()], ["Letters"])


class Schedule(Case):
    now = datetime.datetime(2026, 12, 26, 10, 0)       # a Saturday

    def test_times(self):
        for repeat, at, day, want in (
                ("daily", "08:00", "", "2026-12-27T08:00"), ("weekdays", "11:00", "", "2026-12-28T11:00"),
                ("weekly", "9:30", "Friday", "2027-01-01T09:30"), ("monthly", "09:00", "31", "2026-12-31T09:00"),
                ("hourly", "00:15", "", "2026-12-26T10:15"), ("once", "12:00", "2026-12-26", "2026-12-26T12:00")):
            t = schedule.add("x", "y", repeat, at, day, now=self.now)
            self.assertTrue(t["next"].startswith(want), (repeat, t["next"]))
        for bad in (("daily", "25:00", ""), ("once", "09:00", "2026-12-26"), ("weekly", "09:00", ""), ("never", "09:00", "")):
            with self.assertRaises(ValueError):
                schedule.add("x", "y", *bad, now=self.now)

    def test_due_runs_once(self):
        schedule.add("News", "Sum up the news", "daily", "08:00", now=self.now)
        later = self.now + datetime.timedelta(days=3)
        self.assertEqual(schedule.due(self.now), [])
        self.assertEqual(len(schedule.due(later)), 1, "a missed one runs once")
        self.assertEqual(schedule.due(later), [])

    def test_a_run_asks_nobody(self):
        config.save_profile({"use": "chat", "ollama_name": "m:1b", "ctx": 8192})
        t = schedule.add("Clean", "Delete old files", "daily", "08:00", now=self.now)
        got = []

        def ask(brain, conn, model, system, messages, event, ctx):
            got.append(brain.whole(system))
            got.append(brain.run("run_command", {"command": "sudo rm x", "why": "clean"}))
            self.assertNotIn("schedule_task", [t["name"] for t in brain.tools])
            messages.append(ai("Couldn't"))
        with mock.patch.object(assistant.Assistant, "ask", ask), mock.patch.object(
                assistant.overseers, "decide", side_effect=assistant.overseers.NotReady), mock.patch.object(
                schedule, "notify") as note, mock.patch.object(assistant.browsers, "sandbox"):
            schedule.run(t)
        self.assertIn("The person isn't there", got[0])
        self.assertEqual(got[1], (extras.AWAY, True))
        self.assertTrue(chats.rows()[0]["new"])
        note.assert_called_once()

    def test_the_ai_adds_one_only_with_a_yes(self):
        args = {"name": "News", "task": "Sum up", "repeat": "daily", "time": "08:00"}
        self.assertTrue(self.brain().run("schedule_task", args)[1])
        self.assertEqual(schedule.every(), [])
        self.assertFalse(self.brain(yes="once").run("schedule_task", args)[1])
        self.assertIn("every day at 08:00", self.brain().run("scheduled_tasks", {})[0])


class Connectors(Case):
    def server(self):
        path = os.path.join(self.dir, "notes.py")
        with open(path, "w") as f:
            f.write(SERVER)
        c = connectors.understood(f"{sys.executable} {path}")[0]
        c["name"] = "Notes"
        return connectors.check(c)

    def test_a_program(self):
        c = self.server()
        self.assertEqual([t["name"] for t in c["tools"]], ["look", "add"])
        a = self.brain()
        self.assertIn("Notes", self.answer(a, LOCAL, ["hi"], [user("x")])[0][0])
        self.assertIn("q: string (words)", a.run("connector_tools", {"connector": "notes"})[0])
        out, bad = a.run("connector_use", {"connector": "Notes", "tool": "look", "arguments": {"q": "bread"}})
        self.assertEqual((out, bad, self.asked), ('look {"q": "bread"}', False, []), "reading is free for an own AI")
        self.assertTrue(a.run("connector_use", {"connector": "Notes", "tool": "add"})[1])
        self.assertEqual(len(self.asked), 1)
        online = self.brain("Anthropic")
        self.assertTrue(online.run("connector_use", {"connector": "Notes", "tool": "look", "arguments": {}})[1])
        self.assertEqual(len(self.asked), 1, "not for an online one")
        connectors.save({**connectors.every()[0], "on": False})
        self.assertNotIn("connector_use", [t["name"] for t in self.brain().tools])

    def test_what_people_paste(self):
        self.assertEqual(connectors.understood("mcp.notion.com/mcp")[0]["name"], "Notion")
        got = connectors.understood('{"mcpServers": {"fs": {"command": "npx", "args": ["-y", "x"], "env": {"A": "1"}}}}')
        self.assertEqual((got[0]["name"], got[0]["command"], got[0]["env"]), ("fs", ["npx", "-y", "x"], {"A": "1"}))
        for bad in ("", "{", '{"a": 1}'):
            with self.assertRaises(ValueError):
                connectors.understood(bad)

    def test_an_address_with_a_sign_in(self):
        seen = []

        class Web(http.server.BaseHTTPRequestHandler):
            def out(self, code, body, **headers):
                self.send_response(code)
                for k, v in {"Content-Type": "application/json", **headers}.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                if self.path.startswith("/.well-known/oauth-protected-resource"):
                    return self.out(200, {"resource": base + "/mcp", "authorization_servers": [base]})
                if self.path.startswith("/.well-known/oauth-authorization-server"):
                    return self.out(200, {"issuer": base, "authorization_endpoint": base + "/ok", "token_endpoint":
                                          base + "/token", "registration_endpoint": base + "/register",
                                          "code_challenge_methods_supported": ["S256"]})
                self.out(404, {})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if self.path == "/register":
                    return self.out(201, {"client_id": "me"})
                if self.path == "/token":
                    q = dict(urllib.parse.parse_qsl(raw))
                    seen.append(q)
                    return self.out(200, {"access_token": "T", "token_type": "Bearer", "expires_in": 3600})
                if self.headers.get("Authorization") != "Bearer T":
                    return self.out(401, {}, WWW_Authenticate=f'Bearer resource_metadata="{base}/.well-known/'
                                                              'oauth-protected-resource"')
                d = json.loads(raw)
                if "id" not in d:
                    self.send_response(202)
                    return self.end_headers()
                r = {"initialize": {"protocolVersion": "2025-11-25", "capabilities": {}, "serverInfo": {"name": "x", "version": "1"}},
                     "tools/list": {"tools": [{"name": "who", "inputSchema": {"type": "object"}}]},
                     "tools/call": {"content": [{"type": "text", "text": "me"}]}}.get(d["method"])
                self.out(200, {"jsonrpc": "2.0", "id": d["id"], **({"result": r} if r else {
                    "error": {"code": -32601, "message": "?"}})})

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        c = {"name": "Mail", "url": base + "/mcp"}
        with self.assertRaises(connectors.SignIn) as e:
            connectors.check(c)

        def browser(url):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            self.assertEqual(q["code_challenge_method"], "S256")
            urllib.request.urlopen(f"{q['redirect_uri']}?code=C&state={q['state']}").close()
        connectors.sign_in(c, browser, about=e.exception.about)
        connectors.check(c)
        self.assertEqual(seen[0]["code"], "C")
        self.assertEqual(connectors.session(connectors.find("Mail")).use("who", {})[0], "me")
        if os.name == "posix":               # (Windows has the folder's own rights for that)
            self.assertEqual(os.stat(connectors._file()).st_mode & 0o77, 0, "keys are only for the person")


class Rest(Case):
    def test_thinking(self):
        self.assertEqual(providers.level(), "normal")
        config.update(thinking="thorough")
        self.assertEqual(providers.level(), "thorough")
        with providers.thinking("quick"):
            self.assertEqual(providers.level(), "quick")
            self.assertIs(providers._ollama_body("qwen3:4b", "s", [], [], 8192)["think"], False)
        self.assertNotIn("think", providers._ollama_body("qwen3:4b", "s", [], [], 8192))
        self.assertEqual(providers._ollama_body("gpt-oss:20b", "s", [], [], 8192)["think"], "high")

    def test_pins_projects_and_files_of_chats(self):
        for i in range(3):
            c = chats.new("s", "aaaaaaaaaaaa" if i == 1 else None)
            c.update(title=f"c{i}", updated=i, messages=[user(f"hi {i}"), ai("yes")])
            chats.save(c)
        first = next(c for c in chats.rows() if c["title"] == "c0")
        chats.change(first["id"], pinned=True)
        self.assertEqual(chats.rows()[0]["title"], "c0")
        self.assertEqual([c["title"] for c in chats.rows(project="aaaaaaaaaaaa")], ["c1"])
        self.assertIn("## MCOS AI\n\nyes", chats.as_text(chats.load(first["id"])))

    def exported(self, chat, found=()):
        ai_looks = mock.patch.object(guard, "by_ai", **({"side_effect": found} if isinstance(found, Exception)
                                                        else {"return_value": list(found)}))
        with ai_looks:
            return export.make(chat)

    def test_export_keeps_results_with_their_steps(self):
        step = lambda x: [{"role": "assistant", "text": "", "calls": [{"id": "local_3_0", "name": "machine_new", "args": {"name": x}}]},  # noqa: E731
                          {"role": "tool", "id": "local_3_0", "name": "machine_new", "text": f"result {x}"}]
        text = export.write({"messages": [*step("one"), *step("two")]}, "x")
        self.assertEqual((text.count("result one"), text.count("result two")), (1, 1))

    def test_export_has_every_step_and_page(self):
        c = chats.new("s")
        c.update(title="Tea: which?", messages=[
            user("Find tea"),
            ai("", calls=[{"id": "1", "name": "open_page", "args": {"url": "https://tea.org/?token=abc123xyz"}}]),
            {"role": "tool", "id": "1", "name": "open_page", "text": "Tea\nhttps://tea.org/?token=abc123xyz\n\nGreen tea ``` is"},
            ai("", calls=[{"id": "2", "name": "browser_click", "args": {"number": 4}}]),
            {"role": "tool", "id": "2", "name": "browser_click", "text": "Shop\nhttps://shop.org/\n\nBuy it"},
            ai("Green.")])
        export.log(c, 5, what="page", words="tea", title="Leaves", url="https://leaf.org", text="Dried leaves")
        export.log(c, 6, what="problem", text="Problem: It broke", detail="E42")
        chats.save(c)
        title, text, checked = self.exported(chats.load(c["id"]))
        self.assertTrue(checked)
        for x in ("Green tea ``` is", "````", "1. https://tea.org/?token=(hidden) (in the background",
                  "2. https://shop.org/ (in the visible browser", "3. https://leaf.org (for research", "Dried leaves",
                  "Buy it", "number: 4", "E42", "## MCOS AI\n\nGreen."):
            self.assertIn(x, text)
        self.assertNotIn("abc123xyz", text)
        for m in c["messages"] + c["log"]:         # (since the AI has its own window for this)
            m["window"] = True
        chats.save(c)
        text = self.exported(chats.load(c["id"]))[1]
        self.assertIn("(in the AI's browser window", text)
        self.assertNotIn("in the background", text)
        self.assertEqual(export.file_name(title), "MCOS AI - Tea which.md")
        export.forget_after(c, 5)
        self.assertEqual([r["what"] for r in c["log"]], ["page"])

    def test_export_has_no_passwords(self):
        c = chats.new("s")
        c.update(title="my wifi is tulip", messages=[
            user("my password is Hunter22! and the wifi is tulip"),
            ai("", calls=[{"id": "1", "name": "read_file", "args": {"path": "~/.ssh/id_rsa"}},
                    {"id": "2", "name": "run_command", "args": {"command": "echo Hunter22!", "why": "x"}}]),
            {"role": "tool", "id": "1", "name": "read_file", "text": "what's in the file"},
            {"role": "tool", "id": "2", "name": "run_command", "text": "Hunter22!\napi_key=q1w2e3r4t5"}])
        export.log(c, 4, what="step", who="B", name="open_page", args={"url": "https://a.org"}, text="tulip", error=False)
        title, text, _ = self.exported(c, [("tulip", "password")])
        for x in ("Hunter22", "tulip", "q1w2e3r4t5", "what's in the file"):
            self.assertNotIn(x, title + text)
        self.assertIn("(your password)", text)
        self.assertIn("Hunter22!", c["messages"][0]["text"], "the chat itself stays as it was")
        self.assertNotIn("secrets", c)
        self.assertFalse(self.exported(c, guard.NotReady())[2], "it says that nobody looked")
        guard.add(c, "Hunter22!")
        self.assertNotIn("Hunter22", json.dumps(guard.for_disk({**c, "log": [{"text": "Hunter22!"}]})))

    def test_pictures_are_in_what_is_saved(self):
        try:
            from PyQt6.QtGui import QImage
            from PyQt6.QtWidgets import QApplication
            from mcos_local_ai import ui
        except ImportError as e:
            self.skipTest(str(e))
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        type(self).app = QApplication.instance() or QApplication([])
        c = chats.new("s")
        for w, h, form in ((2000, 900, QImage.Format.Format_RGB32), (60, 40, QImage.Format.Format_ARGB32)):
            img = QImage(w, h, form)
            img.fill(0xff3366aa)
            c["messages"] += [{**user("is there a mod for this?"), "files": [ui.attach_image(img, "Pasted [picture]")]}, ai("Yes.")]
        jpg, png = (c["messages"][i]["files"][0]["data"] for i in (0, 2))
        for text in (self.exported(c)[1], chats.as_text(c)):
            self.assertIn("![Pasted picture][picture-1]", text)
            self.assertTrue(text.index("is there a mod") < text.index("[picture-1]: data:image/jpeg;base64," + jpg))
            self.assertTrue(text.endswith("[picture-2]: data:image/png;base64," + png + "\n"))
        made = os.path.join(tempfile.mkdtemp(), "chat.docx")
        office.make(made, chats.as_text(c, True))
        with zipfile.ZipFile(made) as z:
            self.assertEqual(z.read("word/media/picture2.png"), base64.b64decode(png))
            self.assertIn('cx="5731510"', z.read("word/document.xml").decode())
        office.make(made[:-4] + "pdf", chats.as_text(c, True))
        with open(made[:-4] + "pdf", "rb") as f:
            self.assertEqual(f.read().count(b"/Subtype /Image"), 2)

    def test_a_private_chat_can_be_exported_without_its_key(self):
        chat = {"id": None, "title": "Private chat", "vault": secure.Vault("p", b"the key itself", b"salt"),
                "messages": [user("a secret feeling"), {"role": "assistant", "text": "tell me", "calls": []}]}
        title, text, _ = self.exported(chat)
        self.assertEqual(title, "Private chat")
        self.assertTrue("a secret feeling" in text and "tell me" in text)
        self.assertNotIn("the key itself", text)
        self.assertEqual(chat["vault"].key, b"the key itself")
        self.assertNotIn("secrets", chat)
        a = self.brain()
        a.private = True
        a.log(what="page", text="x")
        self.assertNotIn("log", a.chat())

    def test_more_memory_when_the_card_has_room(self):
        from mcos_local_ai.hardware import GB
        card = lambda n: mock.Mock(vram=n * GB, ram_total=32 * GB, disk_free=500 * GB, gpu=mock.Mock(vendor="nvidia"))  # noqa: E731
        m = {"params_b": 8, "kv_gb_8k": 0.8}
        self.assertEqual(localai.roomy(m, 5 * GB, card(16)), localai.MORE)
        self.assertEqual(localai.roomy(m, 5 * GB, card(8)), localai.CTX)
        self.assertEqual(localai.roomy(m, 5 * GB, None), localai.CTX)

    def test_when_someone_is_done_talking(self):
        ears = voice.Ears()
        done = [ears.add(x) for x in [40] * 10 + [2000] * 15 + [40] * 20]
        self.assertFalse(any(done[:30]))
        self.assertTrue(done[-1])
        self.assertFalse(any(voice.Ears().add(40) for _ in range(300)), "silence isn't talking")
        self.assertNotIn("http", voice.speakable("See [this](https://a.org) **now**\n```\ncode\n```"))

    def test_tools_fit_a_small_ai(self):
        a = self.brain()
        a.store = False
        system = assistant.system_prompt(True)
        self.assertGreater(providers.room(system, a.tools, 16384), 10000)


if __name__ == "__main__":
    unittest.main()
