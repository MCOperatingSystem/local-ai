# SPDX-License-Identifier: GPL-3.0-or-later
"""What MCOS AI does in its own way on Windows and Mac. Most of it runs for real, on those systems."""

import http.server
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import assistant, browsers, fit, hardware, jobs, osdep, vm, vm_network  # noqa: E402

GB = hardware.GB


class AiNetwork(unittest.TestCase):
    """The proxy that brings the AI's computer the internet, and nothing at home."""

    def ask(self, request, where="is_global"):
        with socket.create_connection(("127.0.0.1", vm_network.proxy()), 10) as s:
            s.sendall(request)
            out = b""
            while part := s.recv(65536):
                out += part
            return out

    def test_nothing_on_this_computer(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
        self.addCleanup(srv.server_close)
        port = srv.server_address[1]
        for host in ("127.0.0.1", "localhost", "[::1]", "0.0.0.0", "10.0.0.1", "192.168.1.1", "169.254.169.254",
                     "[::ffff:127.0.0.1]"):
            for r in (f"GET http://{host}:{port}/ HTTP/1.1\r\nHost: x\r\n\r\n",
                      f"CONNECT {host}:{port} HTTP/1.1\r\n\r\n"):
                self.assertRegex(self.ask(r.encode()), rb"^HTTP/1.1 (403|502)", r)

    def test_what_it_asks_gets_through(self):
        got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"hello")

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        address = srv.server_address
        with mock.patch.object(vm_network, "connect", lambda h, p: socket.create_connection(address, 10)):
            body = b"POST /a?b=1 HTTP/1.1\r\nHost: example.com\r\nContent-Length: 3\r\n\r\nabc"
            out = self.ask(body.replace(b"/a?b", b"http://example.com/a?b"))
            self.assertTrue(out.endswith(b"hello"), out)
            with socket.create_connection(("127.0.0.1", vm_network.proxy()), 10) as s:
                s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
                self.assertIn(b"200", s.recv(1000))
                s.sendall(body)
                out = b""
                while part := s.recv(1000):
                    out += part
                self.assertTrue(out.endswith(b"hello"), out)
        self.assertEqual(got, [("/a?b=1", b"abc")] * 2)


class Memory(unittest.TestCase):
    def test_apple_chips_share_their_memory(self):
        """A 16 GB Mac doesn't have 16 GB and another 10 GB for the graphics."""
        specs = hardware.Specs(16 * GB, 12 * GB, "Apple M1", 8, disk_free=500 * GB,
                               gpus=[hardware.Gpu("Apple M1", 16 * GB * 2 // 3, "apple", True)])
        model = {"params_b": 8}
        self.assertEqual(fit.check(model, 5 * GB, specs).where, "gpu")
        self.assertFalse(fit.check({"params_b": 30}, 20 * GB, specs).ok)
        self.assertIn("can use about 11 GB", "\n".join(specs.summary()))


class WindowsCommands(unittest.TestCase):
    """What a command for Windows says no to by itself. There the person decides about the rest."""

    def test_browsers_screen_and_passwords(self):
        for c in ("chrome", "Start-Process https://example.com", "start msedge", "& 'C:\\Program Files\\Mozilla "
                  "Firefox\\firefox.exe' x", "explorer https://example.com", "ii x.html",
                  "cat \"$env:LOCALAPPDATA\\Google\\Chrome\\User Data\\Default\\Cookies\"",
                  "type %APPDATA%\\Mozilla\\Firefox\\profiles.ini", "cmdkey /list",
                  "powershell -enc aGVsbG8gd29ybGQgaGVsbG8gd29ybGQ=", "[x]::CopyFromScreen(0,0)",
                  "(New-Object -ComObject Shell.Application).Open('x')", "sudo start chrome"):
            self.assertTrue(browsers._refuse_windows(c), c)
        for c in ("Get-ChildItem ~", "winget install Mozilla.Firefox", "Restart-Service x", "git status",
                  "git clone https://github.com/mozilla/x", "Get-Date", "python start.py"):
            self.assertIsNone(browsers._refuse_windows(c), c)


@unittest.skipIf(osdep.LINUX, "Windows and Mac")
class RealComputer(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(dir=os.path.expanduser("~")))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_hardware(self):
        s = hardware.detect(self.dir, local=True)
        print("\n" + "\n".join(s.summary()), "\nfast machines:", s.kvm, s.gpus)
        self.assertGreater(s.ram_total, 2 * GB)
        self.assertGreater(s.ram_available, 0)
        self.assertNotIn("Unknown", s.cpu_name)

    def run_it(self, command, **kw):
        kw = {"timeout": 60, "quiet": 60, "tell": lambda t: None, "stopped": lambda w: None,
              "cancelled": lambda: False, "status": lambda t: None} | kw
        return assistant._run_elsewhere(command, **kw)

    def test_commands(self):
        said = []
        code, out = self.run_it("echo h\u00e9llo; exit 3", tell=said.append)
        self.assertEqual((code, out.strip()), (3, "h\u00e9llo"))
        self.assertIn("h\u00e9llo", "".join(said))
        self.assertEqual(self.run_it("cd ~")[0], 0)

    def test_a_stuck_command_is_ended_with_what_it_started(self):
        why = []
        sleep = "powershell -NoProfile -Command Start-Sleep 300" if osdep.WINDOWS else "sleep 300; true"
        code, out = self.run_it(sleep, quiet=8, stopped=why.append)
        self.assertEqual((code, why), (124, ["stuck"]))

    def test_one_that_computes_is_left_alone(self):
        work = "$t=Get-Date; while (((Get-Date)-$t).TotalSeconds -lt 20) {}; 'done'" if osdep.WINDOWS else \
            "timeout() { perl -e 'alarm 20; while(1){}'; }; timeout; echo done"
        code, out = self.run_it(work, quiet=8)
        self.assertIn("done", out)

    def test_trash(self):
        p = os.path.join(self.dir, "x.txt")
        open(p, "w").close()
        self.assertTrue(osdep.trash(p))
        self.assertFalse(os.path.exists(p))

    def test_apps_and_what_opens_a_file(self):
        apps = osdep.apps()
        print("\napps:", sorted(apps)[:40])
        self.assertTrue(apps)
        for name in ("a.txt", "a.html"):
            p = os.path.join(self.dir, name)
            open(p, "w").close()
            print(name, "opens with", osdep.opens_with(p), browsers.opener(p))
        self.assertTrue(browsers.opener(os.path.join(self.dir, "a.html"))[1])
        print("browsers:", browsers.names(), sorted(browsers.folders()))
        self.assertTrue(browsers.names())

    def test_browser_folders(self):
        base = osdep.WINDOWS and os.environ["LOCALAPPDATA"] or os.path.expanduser("~/Library/Application Support")
        made = os.path.join(base, "Mcos Test Maker")
        self.addCleanup(shutil.rmtree, made, True)
        profile = os.path.join(made, "Unknown Fork", *(["User Data"] if osdep.WINDOWS else []))
        os.makedirs(os.path.join(profile, "Default"))
        for f in ("Local State", os.path.join("Default", "Cookies")):
            with open(os.path.join(profile, f), "w") as h:
                h.write("SECRET")
        cookies = os.path.join(os.path.realpath(profile), "Default", "Cookies")
        self.assertTrue(browsers.private(cookies))
        self.assertTrue(browsers.private(cookies, browsers.folders()))
        self.assertFalse(browsers.private(os.path.join(self.dir, "x")))
        ai = assistant.Assistant(lambda r: "always", auto=True)
        for tool, args in (("read_file", {"path": cookies}), ("write_file", {"path": cookies, "content": "x"}),
                           ("list_folder", {"path": os.path.dirname(cookies)})):
            text, bad = ai.run(tool, args)
            self.assertTrue(bad and "SECRET" not in text and "browser" in text, (tool, text))
        if osdep.MAC:              # the real sandbox, with commands that don't say what they do
            notes = os.path.join(self.dir, "notes.txt")
            with open(notes, "w") as h:
                h.write("NOTES")
            self.assertIn("NOTES", self.run_it(f"cat '{notes}'")[1])
            self.assertNotIn("SECRET", self.run_it(f"cat '{cookies}'")[1])
            self.assertNotIn("SECRET", self.run_it(f"mv '{made}' '{self.dir}/moved'; cat '{self.dir}/moved/Unknown "
                                                   "Fork/Default/Cookies'")[1])
            self.assertTrue(os.path.isdir(made))
            # (other folders can still be moved)
            self.assertEqual(self.run_it(f"mkdir '{self.dir}/m1' && mv '{self.dir}/m1' '{self.dir}/m2'")[0], 0)
            for c in ("open -a Calculator", "open https://example.com", "screencapture /tmp/x.png",
                      "osascript -e 'tell application \"Finder\" to activate'",
                      "touch ~/Library/LaunchAgents/bad.plist"):
                code, out = self.run_it(c)
                self.assertNotEqual(code, 0, (c, out))
            # (a copy of the program isn't on the list, but still can't open anything)
            said = self.run_it("cp /usr/bin/open /tmp/op; /tmp/op -a Calculator")
            time.sleep(5)
            seen = subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True, text=True).stdout
            self.assertEqual(seen, "", said)
            self.assertEqual(self.run_it(f"mkdir -p '{self.dir}/a/b' && ls /usr && python3 --version")[0], 0)

    @unittest.skipUnless(vm.missing_tools() == [], "needs QEMU")
    def test_seed_disc(self):
        os.makedirs(os.path.join(self.dir, "seed"))
        for n in ("user-data", "meta-data"):
            with open(os.path.join(self.dir, "seed", n), "w") as f:
                f.write(n)
        osdep.seed_disc(os.path.join(self.dir, "seed"), os.path.join(self.dir, "seed.iso"))
        with open(os.path.join(self.dir, "seed.iso"), "rb") as f:
            self.assertIn(b"cidata", f.read(40000)[32768:])

    def test_what_a_command_used(self):
        self.assertIsNotNone(jobs.here(os.getpid()))
        self.assertGreater(jobs.here(os.getpid())[0], 0)


if __name__ == "__main__":
    unittest.main()
