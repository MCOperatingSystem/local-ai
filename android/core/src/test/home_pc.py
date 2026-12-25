"""A home PC for the phone app's tests: the real sharing code (home.py) in front of a pretend AI
runner. Prints "PORT CODE"; "drop" on stdin takes every connected device off."""
import http.server
import json
import os
import sys
import tempfile
import threading
import time

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../../src"))


class Runner(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def answer(self, d, status=200):
        body = json.dumps(d).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer({"version": "1"} if self.path == "/api/version" else
                    {"models": [{"name": "hf.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M"}]})

    def lines(self, *lines, end=True):
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for d in lines:
            raw = json.dumps(d, ensure_ascii=False).encode() + b"\n"
            for part in (raw[:7], raw[7:]):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        m = d["model"]
        if self.path == "/api/show":
            return self.answer({"capabilities": ["completion"] + (["tools"] if m in ("tools", "wiki", "link") else [])})
        if self.path == "/api/pull":
            return self.lines({"status": "pulling"}, {"status": "x", "completed": 5, "total": 10}, {"status": "success"})
        if m == "broken":
            return self.answer({"error": "out of memory"}, 500)
        if m == "slow":
            time.sleep(30)
        if m == "cut":
            return self.lines({"message": {"content": "half an"}})
        last = d["messages"][-1]
        if m == "tools" and last["role"] == "user":
            return self.lines({"message": {"tool_calls": [{"function": {
                "name": "web_search", "arguments": {"query": "weather today"}}}]}}, {"done": True, "done_reason": "stop"})
        if m in ("wiki", "link") and last["role"] == "user":
            return self.lines({"message": {"tool_calls": [{"function": {
                "name": "wikipedia", "arguments": {"query": "weather"}} if m == "wiki" else {
                "name": "open_page", "arguments": {"url": "https://en.wikipedia.org/wiki/Rain_cloud"}}}]}},
                {"done": True, "done_reason": "stop"})
        said = last["content"].split("\n")[0].replace("1. 1.", "1.")
        self.lines({"message": {"thinking": "hm"}}, {"message": {"content": "It's sunny: "}},
                   {"message": {"content": "grüße " + said}}, {"done": True, "done_reason": "stop"})


runner = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Runner)
threading.Thread(target=runner.serve_forever, daemon=True).start()
os.environ["MCOS_OLLAMA_HOST"] = f"127.0.0.1:{runner.server_port}"
from mcos_local_ai import home, knowledge  # noqa: E402

knowledge.zim_path = lambda: "/x.zim"
knowledge.read_here = lambda query, page=1: f"about {query}, part {page}"

home.share(True)
host = home.Host(port=0)
host.open()
print(host.port, home.new_code(), flush=True)
for line in sys.stdin:
    for gid, _ in home.guests():
        home.drop_guest(gid)
    print("ok", flush=True)
