# SPDX-License-Identifier: GPL-3.0-or-later
"""Handing a chat to Claude and taking back what it made."""

import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, SRC)

from mcos_local_ai import chats, claude_link, guard, projects, secure  # noqa: E402

KEY = "sk-ant-api03-" + "Ab1" * 30


def parts(link):
    u = urllib.parse.urlparse(link)
    return u, {k: v[0] for k, v in urllib.parse.parse_qs(u.query, strict_parsing=True).items()}


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for p in (mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": self.dir}), mock.patch.object(guard, "by_ai", return_value=[])):
            p.start()
            self.addCleanup(p.stop)

    def chat(self, *messages, **more):
        c = {**chats.new("rules"), "title": "A game", **more}
        c["messages"] = [{"role": r, "text": t, **({"calls": []} if r == "assistant" else {})} for r, t in messages]
        chats.save(c)
        return c

    def browser(self, **request):
        data, out = json.dumps(request).encode(), io.BytesIO()
        claude_link.browser_host(io.BytesIO(struct.pack("=I", len(data)) + data), out)
        raw = out.getvalue()
        self.assertEqual(struct.unpack("=I", raw[:4])[0], len(raw) - 4)
        return json.loads(raw[4:])

    # to Claude

    def test_private_chat_is_never_handed_over(self):
        for vault in (secure.Unsaved(), object()):
            c = {"id": None, "title": "Private chat", "vault": vault, "messages": [{"role": "user", "text": "secret"}]}
            for cid in (None, "a" * 32):
                with self.assertRaises(claude_link.NotAllowed):
                    claude_link.hand_over({**c, "id": cid})
        self.assertFalse(os.path.exists(claude_link.folder()))

    def test_keys_and_what_the_own_ai_read_stay_here(self):
        c = self.chat(("user", f"Use {KEY} for it"), ("assistant", "Looking"), ("assistant", "Done"))
        c["messages"][1]["calls"] = [{"id": "1", "name": "read_file", "args": {"path": "~/diary.txt"}}]
        c["messages"].insert(2, {"role": "tool", "id": "1", "name": "read_file", "text": "dear diary", "home": True})
        h = claude_link.hand_over(c, f"and {KEY} again")
        for link in (claude_link.for_web(h), claude_link.for_program(h), json.dumps(h)):
            for bad in (KEY, "diary"):
                self.assertNotIn(bad, urllib.parse.unquote(link))
        self.assertIn("again", h["last"])
        self.assertIn(KEY, c["messages"][0]["text"])          # the chat itself stays as it was
        self.assertEqual(len(c["messages"]), 4)
        self.assertEqual(os.stat(claude_link._handed(c["id"])).st_mode & 0o777, 0o600)

    def test_says_so_when_nobody_could_look_for_passwords(self):
        c = self.chat(("user", "what's wrong with my password for the router"))
        with mock.patch.object(guard, "by_ai", side_effect=guard.NotReady):
            self.assertFalse(claude_link.hand_over(c)["checked"])
        self.assertTrue(claude_link.hand_over(c)["checked"])

    def test_web_link(self):
        c = self.chat(("user", "Fix https://github.com/me/game.git please & thank you"), ("assistant", "é" * 9000 + " the end"))
        link = claude_link.for_web(claude_link.hand_over(c))
        u, q = parts(link)
        self.assertEqual((u.scheme, u.netloc, u.path), ("https", "claude.ai", "/code"))
        self.assertEqual(q["repositories"], "me/game")
        self.assertLessEqual(len(link), claude_link.LINK)
        self.assertGreater(len(link), claude_link.LINK - 100)
        self.assertTrue(q["prompt"].endswith("the end"))
        self.assertIn(claude_link.CUT.strip(), q["prompt"])
        short = parts(claude_link.for_web(claude_link.hand_over(self.chat(("user", "a & b = c?\n#1")))))[1]
        self.assertTrue(short["prompt"].endswith("a & b = c?\n#1"))
        self.assertNotIn("repositories", short)

    def test_program_link(self):
        p = projects.new("Game")
        p["folder"] = self.dir
        projects.save(p)
        c = self.chat(("user", "Make it faster " * 900), project=p["id"])
        u, q = parts(claude_link.for_program(claude_link.hand_over(c)))
        self.assertEqual((u.scheme, u.netloc), ("claude-cli", "open"))
        self.assertEqual(q["cwd"], os.path.realpath(self.dir))
        self.assertLessEqual(len(q["q"]), claude_link.CLI)
        self.assertIn(c["id"], q["q"])

    # Claude Code

    def test_reads_only_what_was_handed_over(self):
        c, other = self.chat(("user", "make a game")), self.chat(("user", "my diary"))
        claude_link.hand_over(c)

        def call(name, **args):
            r = claude_link.answer({"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})["result"]
            return r["content"][0]["text"], r.get("isError", False)
        self.assertIn("make a game", call("read_chat", id=c["id"])[0])
        for bad in (other["id"], "../assistant/" + other["id"], None, 5):
            for name in ("read_chat", "give_back"):
                text, failed = call(name, id=bad, text="x")
                self.assertTrue(failed)
                self.assertNotIn("diary", text)
        self.assertEqual(claude_link.waiting(), [])
        self.assertEqual(call("give_back", id=c["id"], text="It's in ~/game"), ("It's in MCOS AI now.", False))
        self.assertTrue(call("give_back", id=c["id"], text=" ")[1])
        (_, got), = claude_link.waiting()
        self.assertEqual(got, {"text": "It's in ~/game", "chat": c["id"], "source": "Claude Code"})
        chats.delete(c["id"])
        self.assertTrue(call("read_chat", id=c["id"])[1])

    def test_long_chat_in_parts(self):
        c = self.chat(("user", "first " + "x" * claude_link.PAGE), ("assistant", "last"))
        claude_link.hand_over(c)
        self.assertIn("last", claude_link._call("read_chat", {"id": c["id"]}))
        self.assertIn("first", claude_link._call("read_chat", {"id": c["id"], "page": 1}))

    def test_program_speaks_mcp(self):
        asks = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 2, "method": "nonsense"}]
        r = subprocess.run([sys.executable, os.path.join(SRC, "mcos-local-ai"), "--mcp"], capture_output=True, text=True,
                           input="\n".join(map(json.dumps, asks)) + "\nnot json\n", timeout=60)
        out = [json.loads(x) for x in r.stdout.splitlines()]
        self.assertEqual([o["id"] for o in out], [0, 1, 2, None])
        self.assertEqual([t["name"] for t in out[1]["result"]["tools"]], ["read_chat", "give_back"])

    # the browser extension

    def test_extension(self):
        c = self.chat(("user", f"key {KEY}"))
        self.assertEqual([x["id"] for x in self.browser(do="chats")["chats"]], [c["id"]])
        r = self.browser(do="hand", where="web", chat=c["id"], task=f"go on with {KEY}", repo="me/game")
        self.assertTrue(r["ok"] and r["checked"])
        self.assertNotIn(KEY, urllib.parse.unquote(r["link"]))
        self.assertEqual(parts(r["link"])[1]["repositories"], "me/game")
        self.assertEqual(parts(self.browser(do="hand", where="web", task="hi", repo="no repo")["link"])[1], {"prompt": "hi"})
        with mock.patch.object(claude_link, "open_window") as opened:
            self.assertTrue(self.browser(do="back", text="An answer", source="claude.ai")["ok"])
        opened.assert_called_once()
        self.assertEqual(claude_link.waiting()[0][1], {"text": "An answer", "chat": "", "source": "claude.ai"})

    def test_extension_is_told_what_is_wrong(self):
        with mock.patch.object(claude_link, "open_program") as opened, mock.patch.object(claude_link, "program", return_value=None):
            for r in ({"do": "hand", "where": "web", "task": " "}, {"do": "hand", "where": "program", "task": "x"},
                      {"do": "hand", "where": "web", "chat": "../../x"}, {"do": "hand", "where": "web", "chat": "b" * 32},
                      {"do": "open", "link": "file:///etc/passwd"}, {"do": "back", "text": ""}, {"do": "new"}, {}):
                got = self.browser(**r)
                self.assertFalse(got["ok"], r)
                self.assertTrue(got["why"], r)
        opened.assert_not_called()

    def test_one_name_everywhere(self):
        root = os.path.join(SRC, "..")
        with open(os.path.join(root, "data", "org.mcos.ai.json")) as f:
            host = json.load(f)
        with open(os.path.join(root, "extension", "manifest.json")) as f:
            ext = json.load(f)
        self.assertEqual(host["allowed_extensions"], [ext["browser_specific_settings"]["gecko"]["id"]])
        self.assertEqual(host["name"], claude_link.BROWSER_HOST)
        with open(os.path.join(root, "extension", "shared.js")) as f:
            self.assertIn(f'"{claude_link.BROWSER_HOST}"', f.read())


if __name__ == "__main__":
    unittest.main()
