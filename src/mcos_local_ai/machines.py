# SPDX-License-Identifier: GPL-3.0-or-later
"""Whole computers for the AI to try things on: virtual machines with a desktop, on the computers of
the person's Server Link network that chip in with compute. Server Link makes and keeps them and shows
them to the person live; this only asks its service on this computer, whose address and token are in
~/.config/server-link/compute*.json (one for each network this computer is in).

The AI works in them like a person would (a picture of the screen, mouse and keyboard) and with
commands. Nothing of the person is in there except what's copied in."""

import base64
import glob
import http.client
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.parse

from . import jobs, remote

THOUSAND = re.compile(r"qwen|gemma|gemini|glm", re.I)   # say where things are from 0 to 1000


class MachineError(Exception):
    """Told to the AI as it is."""


class Link:
    def __init__(self, info):
        self.host, self.token = info["host"], info["token"]

    def request(self, method, path, body=None, headers=None, timeout=120):
        conn = http.client.HTTPConnection(self.host, timeout=timeout)
        try:
            conn.request(method, path, body, {"Authorization": f"Bearer {self.token}", **(headers or {})})
            r = conn.getresponse()
            if r.status < 400:
                return conn, r
            raw = r.read()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            raise MachineError("Server Link on this computer doesn't answer.") from e
        conn.close()
        try:
            why = json.loads(raw)["error"]
        except (ValueError, KeyError, TypeError):
            why = f"Server Link said no ({r.status})."
        raise MachineError(why)

    def call(self, method, path, data=None, timeout=120):
        conn, r = self.request(method, path, None if data is None else json.dumps(data).encode(),
                               timeout=timeout)
        try:
            return json.loads(r.read() or b"{}")
        finally:
            conn.close()


def links():
    base = os.path.dirname(remote._path())
    out = []
    for p in sorted(glob.glob(os.path.join(glob.escape(base), "compute*.json"))):
        try:
            with open(p) as f:
                d = json.load(f)
            if d.get("host", "").startswith("127.0.0.1:") and d.get("token"):
                out.append(Link(d))
        except (OSError, ValueError, AttributeError):
            pass
    return out


def there():
    """Whether some computer in the network chips in right now."""
    for link in links():
        try:
            if link.call("GET", "/places", timeout=3)["places"]:
                return True
        except (MachineError, KeyError):
            pass
    return False


class Machine:
    def __init__(self, link, info):
        self.link, self.info = link, info
        self.at = f"/on/{info['place']}/compute/{info['id']}"

    @property
    def name(self):
        return self.info["name"]

    def refresh(self):
        self.info.update(self.link.call("GET", self.at, timeout=30))
        return self.info

    def do(self, what, data=None, timeout=120):
        return self.link.call("POST", f"{self.at}/{what}", data or {}, timeout)

    def wait_on(self, status, cancelled):
        """Until its desktop is there. False when it was stopped waiting."""
        while True:
            i = self.refresh()
            if i["state"] == "on":
                return True
            if i["state"] != "making":
                raise MachineError(i.get("note") or "The machine is off.")
            status(i.get("note") or "Starting the machine…")
            for _ in range(10):
                if cancelled():
                    return False
                time.sleep(0.1)

    def picture(self):
        conn, r = self.link.request("GET", self.at + "/picture", timeout=60)
        try:
            return base64.b64encode(r.read()).decode()
        finally:
            conn.close()

    def run(self, command, most, cancelled, tell, background=False):
        """(exit code or None when it goes on in the background, output, why it was stopped or None)"""
        j = self.do("run", {"command": command, "wait": 3 if background else 1})
        said, start = "", time.monotonic()
        moved, used = start, j.get("used", 0)
        while True:
            if j["out"] != said:
                new = j["out"][len(said):] if j["out"].startswith(said) else j["out"][-2000:]
                said, moved = j["out"], time.monotonic()
                tell(new)
            if j.get("used", 0) - used >= jobs.WORK:
                used, moved = j["used"], time.monotonic()
            if not j["running"]:
                return j["code"], said, None
            if background:
                return None, said, None
            now = time.monotonic()
            reason = "cancelled" if cancelled() else "long" if now - start > most else \
                "stuck" if now - moved > jobs.QUIET else None
            if reason:
                self.do("job", {"job": j["job"], "stop": True})
                return 124, said, reason
            j = self.do("job", {"job": j["job"], "wait": 1})

    def put(self, path, dest):
        with tempfile.TemporaryFile() as f:
            with tarfile.open(fileobj=f, mode="w") as tar:
                tar.add(path, arcname=os.path.basename(path))
            n = f.tell()
            f.seek(0)
            conn, r = self.link.request("PUT", f"{self.at}/files?" + urllib.parse.urlencode({"path": dest}), f,
                                        {"Content-Length": str(n)}, timeout=3600)
            r.read()
            conn.close()

    def get(self, path, folder):
        """Copies a file or folder out of it into the new folder."""
        conn, r = self.link.request("GET", f"{self.at}/files?" + urllib.parse.urlencode({"path": path}),
                                    timeout=3600)
        os.makedirs(os.path.dirname(folder), exist_ok=True)
        tmp = tempfile.mkdtemp(prefix=".mcos-", dir=os.path.dirname(folder))
        try:
            with tarfile.open(fileobj=r, mode="r|") as tar:
                tar.extractall(tmp, filter="data")
            os.chmod(tmp, 0o755)
            os.rename(tmp, folder)
        except tarfile.TarError as e:
            raise MachineError(f"The files couldn't be copied: {e}") from e
        finally:
            conn.close()
            shutil.rmtree(tmp, ignore_errors=True)


def new(name, system):
    why = None
    for link in links():
        try:
            return Machine(link, link.call("POST", "/machines", {"name": name, "system": system}))
        except MachineError as e:
            why = e
    raise why or MachineError("No computer chips in with compute. The person can turn that on in Server "
                              "Link, on the Network tab.")


def all_machines():
    out = []
    for link in links():
        out += [Machine(link, m) for m in link.call("GET", "/machines", timeout=40)["machines"]]
    return out


def open_window(where):
    """Shows the person a machine, live. where: (place, id, name)."""
    exe = shutil.which("server-link")
    if exe:
        subprocess.Popen([exe, "--machine-window", *where], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return bool(exe)
