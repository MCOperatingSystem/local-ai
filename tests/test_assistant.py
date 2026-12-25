# SPDX-License-Identifier: GPL-3.0-or-later
"""The MCOS assistant: every AI company's API against a small fake server, the ChatGPT sign-in,
what needs the person's yes, and saved chats. No internet and no keys needed."""

import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("MCOS_LOCAL_AI_HOME", tempfile.mkdtemp())

from mcos_local_ai import (assistant, chatgpt, chats, config, connections, home, localai,  # noqa: E402
                           ollama, paths, picker, providers, remote, vm, web)

TOOL = [{"name": "look", "description": "Looks", "parameters": {
    "type": "object", "required": ["where"], "properties": {"where": {"type": "string"}}}}]
ASK = [{"role": "user", "text": "hi", "files": []}]


class Fake:
    """Answers requests from a list of (status, content type, body) and keeps what was sent."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.seen.append((self.path, dict(self.headers), body))
                a = fake.answers.pop(0)
                status, kind, out = a(self.path, body) if callable(a) else a
                out = out if isinstance(out, bytes) else out.encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                if status == 302:
                    self.send_header("Location", "http://127.0.0.1:1/stolen")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            do_GET = do_POST

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def body(self, i=-1):
        return json.loads(self.seen[i][2])

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def sse(*events):
    return 200, "text/event-stream", "".join(f"event: x\ndata: {json.dumps(e)}\n\n"
                                             for e in events)


def lines(*events):
    return 200, "application/x-ndjson", "".join(json.dumps(e) + "\n" for e in events)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        p = mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": os.path.join(self.home, "own")})
        p.start()
        self.addCleanup(p.stop)

    def fake(self, *answers):
        f = Fake(*answers)
        self.addCleanup(f.close)
        return f


class Companies(Base):
    def ask(self, conn, model, messages, events=None, tools=TOOL):
        return providers.stream({"id": "c1", "name": "X", "key": "k", **conn}, model, "sys",
                                messages, tools,
                                lambda k, p: events.append((k, p)) if events is not None else None)

    def test_claude_tool_round_trip(self):
        f = self.fake(sse(
            {"type": "message_start", "message": {}}, {"type": "ping"},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "hmm"}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "signature_delta", "signature": "SIG"}},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use", "id": "toolu_1", "name": "look", "input": {}}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": '{"whe'}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": 're": "here"}'}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
            {"type": "message_stop"}), sse(
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "Done"}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
            {"type": "message_stop"}))
        conn, ev = {"kind": "anthropic", "base": f.url}, []
        m = self.ask(conn, "claude-opus-5-6", ASK, ev)
        self.assertEqual(m["calls"], [{"id": "toolu_1", "name": "look",
                                       "args": {"where": "here"}}])
        self.assertIn(("thinking", "hmm"), ev)
        path, head, _ = f.seen[0]
        head = {k.lower(): v for k, v in head.items()}
        self.assertEqual((path, head["x-api-key"]), ("/v1/messages", "k"))
        b = f.body(0)
        self.assertEqual(b["thinking"]["type"], "adaptive")
        self.assertNotIn("temperature", b)
        chat = ASK + [m, {"role": "tool", "id": "toolu_1", "name": "look", "text": "a cat"}]
        self.assertEqual(self.ask(conn, "claude-opus-5-6", chat)["text"], "Done")
        sent = f.body()["messages"]
        # the hidden reasoning goes back exactly as it came, with the tool's result after it
        self.assertEqual(sent[1]["content"][0],
                         {"type": "thinking", "thinking": "hmm", "signature": "SIG"})
        self.assertEqual(sent[1]["content"][1]["input"], {"where": "here"})
        self.assertEqual(sent[2]["content"][0]["tool_use_id"], "toolu_1")
        self.assertEqual(f.body(0)["system"], f.body(1)["system"])

    def test_claude_never_runs_a_cut_off_tool_call(self):
        f = self.fake(sse(
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "tool_use", "id": "t", "name": "look", "input": {}}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "input_json_delta", "partial_json": '{"where": "/ho'}},
            {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
            {"type": "message_stop"}))
        m = self.ask({"kind": "anthropic", "base": f.url}, "claude-opus-5-6", ASK)
        self.assertEqual(m["calls"], [])
        self.assertNotIn("raw", m)

    def test_older_claude_gets_no_new_fields(self):
        for old in ("claude-haiku-4-5-20251001", "claude-sonnet-4-5", "claude-opus-4-1"):
            self.assertTrue(providers.OLD_CLAUDE.match(old), old)
        for new in ("claude-opus-5-6", "claude-opus-4-8", "claude-sonnet-4-6",
                    "claude-haiku-5-5", "claude-fable-5-2"):
            self.assertFalse(providers.OLD_CLAUDE.match(new), new)

    def test_openai_responses_round_trip(self):
        reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "ENC"}
        call = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "look",
                "arguments": '{"where": "x"}', "status": "completed"}
        f = self.fake(sse({"type": "response.output_item.done", "item": reasoning},
                          {"type": "response.output_item.done", "item": call},
                          {"type": "response.completed", "response": {}}),
                      sse({"type": "response.output_text.delta", "delta": "Hello"},
                          {"type": "response.completed", "response": {}}))
        conn = {"kind": "openai", "base": f.url}
        m = self.ask(conn, "gpt", ASK)
        self.assertEqual(m["calls"][0]["args"], {"where": "x"})
        chat = ASK + [m, {"role": "tool", "id": "call_1", "name": "look", "text": "ok"}]
        self.assertEqual(self.ask(conn, "gpt", chat)["text"], "Hello")
        b = f.body()
        self.assertEqual((b["store"], b["stream"]), (False, True))
        self.assertEqual([i.get("type") for i in b["input"]],
                         [None, "reasoning", "function_call", "function_call_output"])
        # another model never gets this one's hidden reasoning
        f.answers.append(sse({"type": "response.completed"}))
        self.ask(conn, "other", chat)
        self.assertNotIn("reasoning", [i.get("type") for i in f.body()["input"]])

    def test_plan_without_hidden_reasoning(self):
        f = self.fake((400, "application/json", json.dumps({"error": {
            "code": "subscription_sharing_unsupported_capability", "param": "include"}})),
            sse({"type": "response.output_text.delta", "delta": "ok"},
                {"type": "response.completed"}))
        self.assertEqual(self.ask({"kind": "openai", "base": f.url}, "gpt", ASK)["text"], "ok")
        self.assertNotIn("include", f.body())

    def test_compatible_companies(self):
        sig = {"google": {"thought_signature": "S"}}
        f = self.fake(sse(
            {"choices": [{"delta": {"content": "Let me see. "}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "a", "type": "function", "extra_content": sig,
                 "function": {"name": "look", "arguments": '{"where"'}},
                {"index": 1, "id": "b", "function": {"name": "look", "arguments": "{}"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": ': "y"}'}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
            sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}))
        conn = {"kind": "gemini", "base": f.url}
        m = self.ask(conn, "gemini-x", ASK)
        self.assertEqual([c["args"] for c in m["calls"]], [{"where": "y"}, {}])
        self.ask(conn, "gemini-x", ASK + [m])
        sent = f.body()["messages"]
        self.assertEqual(sent[2]["tool_calls"][0]["extra_content"], sig)
        # the calls had no results yet: both are closed, or the company refuses the chat
        self.assertEqual([x["tool_call_id"] for x in sent[3:]], ["a", "b"])

    def test_local_model(self):
        f = self.fake(lines(
            {"message": {"thinking": "t"}},
            {"message": {"tool_calls": [{"function": {"name": "look",
                                                      "arguments": {"where": "z"}}}]}},
            {"message": {"content": ""}, "done": True, "done_reason": "stop"}),
            (400, "application/json", '{"error": "x does not support tools"}'),
            lines({"message": {"content": "hi"}}, {"done": True}))
        with mock.patch.object(ollama, "api", lambda: f.url):
            m = providers.stream(connections.LOCAL, "q", "sys", ASK, TOOL, ctx=16384)
            self.assertEqual(m["calls"][0]["args"], {"where": "z"})
            self.assertEqual(f.body()["options"]["num_ctx"], 16384)
            self.assertEqual(providers.stream(connections.LOCAL, "q", "s", ASK, TOOL)["text"],
                             "hi")

    def test_pictures_and_files_reach_everyone(self):
        msg = [{"role": "user", "text": "what's this", "files": [
            {"name": "a.png", "kind": "image", "mime": "image/png", "data": "UE5H"},
            {"name": "n.txt", "kind": "text", "data": "notes!"}]}]
        ends = {"anthropic": sse({"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                                 {"type": "message_stop"}),
                "openai": sse({"type": "response.completed"}),
                "mistral": sse({"choices": [{"delta": {}, "finish_reason": "stop"}]})}
        for kind, end in ends.items():
            f = self.fake(end)
            self.ask({"kind": kind, "base": f.url}, "m", msg)
            self.assertIn("UE5H", f.seen[0][2].decode())
            self.assertIn("notes!", f.seen[0][2].decode())

    def test_plain_errors(self):
        def why(status, err, kind="openai"):
            f = self.fake((status, "application/json", json.dumps({"error": err})))
            with self.assertRaises(providers.ProviderError) as e:
                self.ask({"kind": kind, "base": f.url}, "m", ASK)
            return e.exception
        self.assertIn("API key", str(why(401, {"message": "bad"})))
        self.assertIn("no credit", str(why(400, {"message": "Your credit balance is too low"},
                                           "anthropic")))
        self.assertIn("too long", str(why(400, {"message": "maximum context length is 5"})))
        used = why(429, {"code": "subscription_sharing_usage_limit_exceeded"})
        self.assertEqual(used.link, chatgpt.USAGE_PAGE)

    def test_cut_off_answers_are_errors(self):
        for kind, ev in (("anthropic", {"type": "ping"}),
                         ("openai", {"type": "response.output_text.delta", "delta": "x"}),
                         ("groq", {"choices": [{"delta": {"content": "x"}}]})):
            f = self.fake(sse(ev))
            with self.assertRaises(providers.ProviderError, msg=kind):
                self.ask({"kind": kind, "base": f.url}, "m", ASK)

    def test_a_key_never_follows_a_redirect(self):
        f = self.fake((302, "text/plain", ""))
        with self.assertRaises(providers.ProviderError):
            self.ask({"kind": "groq", "base": f.url}, "m", ASK)
        self.assertEqual(len(f.seen), 1)

    def test_model_lists_leave_out_what_cant_chat(self):
        f = self.fake((200, "application/json", json.dumps({"data": [
            {"id": "gpt-9", "created": 2}, {"id": "gpt-image-3", "created": 3},
            {"id": "text-embedding-3", "created": 1}, {"id": "gpt-8", "created": 1}]})),
            (200, "application/json", json.dumps({"models": [
                {"slug": "a", "display_name": "A", "visibility": "list"},
                {"slug": "b", "visibility": "hide"}]})))
        got = providers.list_models({"id": "c", "kind": "openai", "key": "k", "base": f.url})
        self.assertEqual([m["id"] for m in got], ["gpt-9", "gpt-8"])
        with mock.patch.object(chatgpt, "access_token", lambda c: "T"):
            got = providers.list_models({"id": "c", "kind": "chatgpt", "base": f.url})
        self.assertEqual(got, [{"id": "a", "name": "A"}])


class Keys(Base):
    def test_only_this_user_can_read_them(self):
        c = connections.save({"kind": "openai", "name": "OpenAI", "key": "secret"})
        path = os.path.join(paths.root(), "connections.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(connections.get(c["id"])["key"], "secret")
        connections.remove(c["id"])
        self.assertEqual(connections.saved(), [])

    def test_unencrypted_addresses_only_at_home(self):
        self.assertEqual(connections.check_base("http://127.0.0.1:8080/v1/"),
                         "http://127.0.0.1:8080/v1")
        self.assertEqual(connections.check_base("https://x.example/v1/chat/completions"),
                         "https://x.example/v1")
        for bad in ("http://8.8.8.8/v1", "ftp://x", "x"):
            with self.assertRaises(ValueError):
                connections.check_base(bad)


class ChatGptPlan(Base):
    def setUp(self):
        super().setUp()
        from cryptography.hazmat.primitives.asymmetric import rsa
        self.key = rsa.generate_private_key(65537, 2048)
        n = self.key.public_key().public_numbers()
        b = lambda i: chatgpt._b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))  # noqa: E731
        self.jwks = {"keys": [{"kty": "RSA", "kid": "1", "n": b(n.n), "e": b(n.e)}]}

    def token(self, **claims):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        c = {"iss": chatgpt.ISSUER, "aud": "app_1", "sub": "me", "exp": time.time() + 99,
             "nonce": "N", "email": "me@example.com", **claims}
        text = ".".join(chatgpt._b64(json.dumps(x).encode())
                        for x in ({"alg": "RS256", "kid": "1"}, c))
        return text + "." + chatgpt._b64(self.key.sign(text.encode(), padding.PKCS1v15(),
                                                       hashes.SHA256()))

    def test_forged_answers_are_refused(self):
        ok = self.token()
        chatgpt.verify_id_token(ok, "app_1", "N", self.jwks["keys"])
        for t, client, nonce in ((ok[:-6] + "AAAAAA", "app_1", "N"), (ok, "app_2", "N"),
                                 (ok, "app_1", "M"), (self.token(exp=1), "app_1", "N"),
                                 (self.token(iss="https://evil"), "app_1", "N"),
                                 ("x", "app_1", "N")):
            with self.assertRaises(chatgpt.SignInError):
                chatgpt.verify_id_token(t, client, nonce, self.jwks["keys"])

    def test_sign_in_renew_and_run_out(self):
        seen, scope = {}, [chatgpt.SCOPES]

        def fake_json(url, form=None):
            if url == chatgpt.DISCOVERY:
                return {"jwks_uri": "jwks"}
            if url == "jwks":
                return self.jwks
            seen["form"] = form
            return {"access_token": "A1", "refresh_token": "R1", "expires_in": 3600,
                    "scope": scope[0], "id_token": self.token(nonce=seen["q"]["nonce"])}

        def browser(url):
            q = seen["q"] = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
            back = q["redirect_uri"] + "?"

            def visit():
                for state in ("wrong", q["state"]):     # a stranger's callback changes nothing
                    try:
                        urllib.request.urlopen(back + urllib.parse.urlencode(
                            {"code": "C", "state": state, "client_id": "app_1"})).read()
                    except OSError:
                        pass
            threading.Thread(target=visit, daemon=True).start()

        with mock.patch.object(chatgpt, "_json", fake_json):
            conn = chatgpt.sign_in(browser)
            self.assertEqual(seen["q"]["client_id"], "dynamic_agent_client")
            self.assertEqual(seen["q"]["code_challenge"], chatgpt._b64(
                hashlib.sha256(seen["form"]["code_verifier"].encode()).digest()))
            self.assertEqual((conn["client_id"], conn["account"]), ("app_1", "me@example.com"))
            self.assertEqual(chatgpt.access_token(conn["id"]), "A1")
            scope[0] = "openid"
            with self.assertRaises(chatgpt.SignInError):
                chatgpt.sign_in(browser)
        connections.save({**conn, "expires": 0})
        with mock.patch.object(chatgpt, "_json", lambda u, f: {
                "access_token": "A2", "refresh_token": "R2", "expires_in": 3600}):
            self.assertEqual(chatgpt.access_token(conn["id"]), "A2")
        self.assertEqual(connections.get(conn["id"])["refresh_token"], "R2")
        connections.save({**connections.get(conn["id"]), "expires": 0})
        f = self.fake((400, "application/json", '{"error": "invalid_grant"}'))
        with mock.patch.object(chatgpt, "TOKEN", f.url), \
                self.assertRaises(chatgpt.SignInError):
            chatgpt.access_token(conn["id"])
        self.assertTrue(connections.get(conn["id"])["signed_out"])


class Permission(Base):
    def setUp(self):
        super().setUp()
        self.asked, self.say = [], "once"
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.file = os.path.join(self.dir, "a.txt")
        with open(self.file, "w") as f:
            f.write("one two")

    def make(self, company="", auto=False):
        def approve(req):
            self.asked.append(req)
            return self.say
        a = assistant.Assistant(approve, auto=auto)
        a.company = company
        return a

    def test_reading_is_free_only_when_it_stays_here(self):
        self.assertEqual(self.make().run("read_file", {"path": self.file}), ("one two", False))
        self.assertEqual(self.asked, [])
        a = self.make("Anthropic")
        self.say = "always"
        a.run("read_file", {"path": self.file})
        a.run("list_folder", {"path": self.dir})
        self.assertEqual(len(self.asked), 1)
        self.assertIn("Anthropic", self.asked[0].note)
        self.say = None
        text, bad = a.run("list_folder", {"path": "/usr"})
        self.assertTrue(bad)
        self.assertNotIn("bin", text)

    def test_no_means_nothing_happens(self):
        self.say = None
        a = self.make()
        a.run("write_file", {"path": self.file, "content": "x"})
        a.run("edit_file", {"path": self.file, "old": "one", "new": "x"})
        a.run("run_command", {"command": f"rm {self.file}", "why": "x"})
        self.assertEqual(open(self.file).read(), "one two")
        self.assertEqual(len(self.asked), 3)

    def test_always_covers_only_what_it_says(self):
        self.say = "always"
        a = self.make()
        a.run("write_file", {"path": self.file, "content": "x"})
        a.run("write_file", {"path": self.dir + "/sub/b.txt", "content": "x"})
        self.assertEqual(len(self.asked), 1)
        a.run("write_file", {"path": self.dir + "-other/b.txt", "content": "x"})
        self.assertEqual(len(self.asked), 2)
        a.run("run_command", {"command": "true", "why": "x"})
        a.run("run_command", {"command": "true", "why": "x"})
        a.run("run_command", {"command": "true; true", "why": "x"})
        self.assertEqual(len(self.asked), 4)

    def test_on_its_own_still_asks_for_the_dangerous_things(self):
        a = self.make("OpenAI", auto=True)
        a.run("write_file", {"path": self.file, "content": "new"})
        a.run("run_command", {"command": "true", "why": "x"})
        self.assertEqual((self.asked, open(self.file).read()), ([], "new"))
        self.say = None
        for name, args in (("run_command", {"command": "sudo true", "why": "x"}),
                           ("run_command", {"command": "ls; sudo true", "why": "x"}),
                           ("run_command", {"command": "cat ~/.ssh/id_rsa", "why": "x"}),
                           ("run_command", {"command": "cat ~/.local/share/mcos-local-ai/c",
                                            "why": "x"}),
                           ("read_file", {"path": "~/.ssh/id_rsa"}),
                           ("open_page", {"url": "http://192.168.1.1/"})):
            n = len(self.asked)
            self.assertTrue(a.run(name, args)[1], args)
            self.assertEqual(len(self.asked), n + 1, args)

    def test_own_keys_cant_be_read_even_through_a_link(self):
        connections.save({"kind": "openai", "name": "x", "key": "sk-secret"})
        link = os.path.join(self.dir, "link")
        os.symlink(paths.root(), link)
        a = self.make(auto=True)
        for name, args in (("read_file", {"path": link + "/connections.json"}),
                           ("list_folder", {"path": link}),
                           ("write_file", {"path": link + "/x", "content": "x"})):
            text, bad = a.run(name, args)
            self.assertTrue(bad)
            self.assertNotIn("sk-secret", text)

    def test_bad_tool_calls_do_nothing(self):
        a = self.make()
        self.assertTrue(a.run("write_file", {providers.BAD_JSON: '{"path'})[1])
        self.assertTrue(a.run("write_file", {"content": "x"})[1])
        self.assertTrue(a.run("no_such_tool", {})[1])
        self.assertTrue(a.run("do_write_file", {})[1])
        self.assertTrue(a.run("edit_file", {"path": self.file, "old": "zzz", "new": ""})[1])
        self.assertEqual(self.asked, [])

    def test_stop_ends_a_command_and_what_it_started(self):
        t = time.monotonic()
        with self.assertRaises(providers.Cancelled):
            assistant.run_command("sleep 30 & sleep 30",
                                  lambda: time.monotonic() - t > 0.3)
        self.assertLess(time.monotonic() - t, 5)

    def test_browser_rules(self):
        class Browser:
            did, url = [], "https://shop.example/x"
            items = [{"n": 1, "kind": "button", "text": "Buy now", "url": url},
                     {"n": 2, "kind": "box", "text": "Password", "secret": True, "url": url},
                     {"n": 3, "kind": "link", "text": "More", "url": url}]

            def read(self, keep=False):
                return {"title": "Shop", "url": self.url, "text": "hello", "items": self.items}

            def click(self, n):
                self.did.append(n)
                self.url = "https://other.example/"
        b = Browser()
        a = self.make("OpenAI", auto=True)
        a.browser = b
        self.say = None
        self.assertTrue(a.run("browser_click", {"number": 1})[1])
        self.assertTrue(a.run("browser_type", {"number": 2, "text": "x"})[1])
        self.assertEqual((b.did, len(self.asked)), ([], 1))
        # a link that leads to another site: that site needs its own yes
        a.auto = False
        a.allowed.add(("site", "shop.example"))
        text, bad = a.run("browser_click", {"number": 3})
        self.assertEqual(b.did, [3])
        self.assertTrue(bad)
        self.assertNotIn("hello", text)
        # "Allow" once is one question, not one for every step on that site
        self.say, n = "once", len(self.asked)
        a.run("browser_read", {})
        a.run("browser_read", {})
        self.assertEqual(len(self.asked), n + 1)

    def test_the_whole_loop(self):
        a = self.make()
        answers = [{"role": "assistant", "text": "", "calls": [
            {"id": "1", "name": "read_file", "args": {"path": self.file}}]},
            {"role": "assistant", "text": "It says one two", "calls": []}]
        msgs, kinds = list(ASK), []
        a.ask({"id": "c", "kind": "openai", "name": "O"}, "m", "s", msgs,
              lambda k, d: kinds.append(k), stream=lambda *x: answers.pop(0))
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(kinds, ["message", "call", "result", "message"])


class Chats(Base):
    def test_save_search_delete(self):
        c = chats.new("s")
        c["title"] = "Holiday"
        c["messages"] = [{"role": "user", "text": "beach in Spain"}]
        chats.save(c)
        self.assertEqual([x[1] for x in chats.listing("spain")], ["Holiday"])
        self.assertEqual(chats.listing("norway"), [])
        chats.rename(c["id"], "Trip")
        self.assertEqual(chats.load(c["id"])["title"], "Trip")
        chats.delete(c["id"])
        self.assertEqual(chats.listing(), [])

    def test_old_chats_come_along_but_never_private_ones(self):
        p = config.save_profile({"use": "chat", "ollama_name": "q", "model_label": "Q"})
        config.save_chat(p["id"], [{"role": "user", "content": "old question"},
                                   {"role": "assistant", "content": "old answer"}], [])
        s = config.save_profile({"use": "support", "ollama_name": "g"})
        config.save_chat(s["id"], [{"role": "user", "content": "private"}], [])
        for _ in range(2):
            chats.import_old("s")
        got = chats.listing()
        self.assertEqual(len(got), 1)
        self.assertEqual([m["text"] for m in chats.load(got[0][0])["messages"]],
                         ["old question", "old answer"])
        self.assertEqual([m for _, m, _ in connections.choices()], ["q"])


class HomeNetwork(unittest.TestCase):
    def test_private_addresses(self):
        for u in ("http://127.0.0.1/", "http://192.168.0.1", "http://[::1]/", "http://10.1.1.1",
                  "http://2130706433/", "http://nas.local/"):
            self.assertTrue(web.is_private(u), u)
        self.assertFalse(web.is_private("https://1.1.1.1/"))


class HomePc(unittest.TestCase):
    """Two computers: the home PC's folder and this one's."""

    def setUp(self):
        self.pc = tempfile.mkdtemp()
        self.runner = Fake()
        self.at(self.pc)
        for p in (mock.patch.object(ollama, "API", self.runner.url),
                  mock.patch.object(ollama, "up", lambda base: True)):
            p.start()
            self.addCleanup(p.stop)
        home.share(True)
        self.host = home.Host(0)
        self.host.open()
        self.addCleanup(self.host.close)
        self.address = f"127.0.0.1:{self.host.port}"
        self.code = home.new_code()

    def at(self, folder):
        """The server reads its own folder in its own threads, so both share one environment:
        the link file is the only one this side writes."""
        p = mock.patch.dict(os.environ, {"MCOS_LOCAL_AI_HOME": folder})
        p.start()
        self.addCleanup(p.stop)

    def test_pair_use_and_take_back(self):
        with self.assertRaises(home.HomeError):
            home.connect("AAAAA-AAAAA", self.address)
        self.assertIsNone(remote.linked())
        home.connect(self.code.lower().replace("-", " "), self.address)
        self.assertTrue(remote.active()["own"])
        self.assertGreater(remote.specs().ram_total, 0)
        self.assertEqual(oct(os.stat(home.link_file()).st_mode & 0o777), "0o600")
        self.assertNotIn(home.link()["token"], open(home.share_file()).read())
        self.runner.answers = [(200, "application/json", '{"version": "1"}'),
                               (200, "application/json", '{"done": true}')]
        self.assertEqual(ollama.running(), "1")
        with ollama.request("/api/chat", {"model": "m"}) as r:
            self.assertEqual(json.load(r), {"done": True})
        self.assertNotIn("Authorization", self.runner.seen[-1][1])
        # only the AI is shared
        for path in ("/api/create", "/api/../x", "/"):
            with self.assertRaises(ollama.OllamaError):
                ollama.call(path, {})
        self.assertEqual(len(self.runner.seen), 2)
        # the code worked once
        with self.assertRaises(home.HomeError):
            home.connect(self.code, self.address)
        remote.switch(False)
        self.assertIsNone(remote.active())
        self.assertEqual(ollama.api(), self.runner.url)
        remote.switch(True)
        home.drop_guest(home.guests()[0][0])
        with self.assertRaises(ollama.OllamaError):
            ollama.call("/api/tags")

    def test_too_many_guesses_and_old_codes(self):
        for _ in range(home.TRIES):
            with self.assertRaises(home.HomeError):
                home.connect("AAAAA-AAAAA", self.address)
        with self.assertRaises(home.HomeError):
            home.connect(self.code, self.address)
        code = home.new_code()
        with mock.patch.object(home.time, "time", lambda: time.monotonic() + 1e12), \
                self.assertRaises(home.HomeError):
            home.connect(code, self.address)

    def test_another_certificate_is_refused(self):
        home.connect(self.code, self.address)
        d = home._read(home.link_file())
        home._write(home.link_file(), {**d, "cert": home._make_cert()[0]})
        self.assertIsNone(ollama.running())
        self.assertEqual(self.runner.seen, [])

    def test_found_by_itself(self):
        with mock.patch.object(home, "PORT", self.host.port):
            found = home.find(0.5, self.host.port)
        self.assertEqual([f["id"] for f in found], [home.cert_id(home._read(
            home.share_file())["cert"])])

    def test_only_from_home(self):
        self.assertTrue(home.at_home("192.168.1.20"))
        self.assertTrue(home.at_home("::ffff:10.0.0.2"))
        self.assertFalse(home.at_home("8.8.8.8"))


class OwnAi(unittest.TestCase):
    def test_a_quick_and_a_smart_one(self):
        def c(name, speed, gb):
            f = mock.Mock(speed=speed, ok=True)
            return picker.Choice({"id": name, "name": name}, f, 0, mock.Mock(size=gb << 30))
        smart, quick = c("smart", 10, 20), c("quick", 60, 5)

        def recommend(models, specs, use, prefer, ctx, want=4):
            return ([smart, quick] if prefer == "smart" else [quick, smart]), []
        for free, want in ((100, ["fast", "smart"]), (26, ["smart"])):
            with mock.patch.object(localai.picker, "recommend", recommend), \
                    mock.patch.object(localai.catalog, "load", lambda **k: [1]), \
                    mock.patch.object(localai.hardware, "detect",
                                      lambda *a: mock.Mock(disk_free=free << 30)):
                self.assertEqual([k for _, k in localai.pair()[1]], want)

    def test_names(self):
        self.assertRaises(ValueError, localai.named, "a b; rm")
        self.assertRaises(ValueError, localai.named, "hf.co/x/stable-diffusion")
        self.assertEqual(localai.named(" qwen3:14b ").model["ollama"], "qwen3:14b")

    def test_safe_computer(self):
        asked = []
        a = assistant.Assistant(lambda r: asked.append(r.title))
        a.safe = True
        new = os.path.join(tempfile.mkdtemp(), "game")
        with mock.patch.object(vm, "running", lambda: True), \
                mock.patch.object(vm, "ready", lambda: True), \
                mock.patch.object(vm, "run", lambda c: (0, "ran " + c)), \
                mock.patch.object(vm, "copy_out") as copy:
            self.assertEqual(a.run("safe_computer", {"command": "ls"}),
                             ("exit code 0\nran ls", False))
            self.assertEqual(asked, [])
            self.assertTrue(a.run("safe_computer_copy", {"folder": new})[1])
            self.assertEqual(len(asked), 1)
            self.assertTrue(a.run("safe_computer_copy", {"folder": os.path.dirname(new)})[1])
            copy.assert_not_called()
        a.private = True
        self.assertEqual(a.tools, [])
        self.assertTrue(a.run("read_file", {"path": "/etc/hostname"})[1])


if __name__ == "__main__":
    unittest.main()
