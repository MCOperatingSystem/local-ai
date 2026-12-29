# SPDX-License-Identifier: GPL-3.0-or-later
"""The internet for the AI's computer on Windows and Mac, where passt (see vm.py) doesn't exist.

QEMU gives it no network at all there. Instead a small proxy in this app fetches what programs in
it ask for, and only from the internet: nothing on this computer or in the home network. It gets to
the proxy through the login we already have (ssh -R)."""

import ipaddress
import select
import socket
import socketserver
import subprocess
import threading
import urllib.parse

PORT = 3128                    # in the AI's computer
_state = {"port": None, "ssh": None}
_lock = threading.Lock()

SETUP = """write_files:
  - path: /etc/environment
    append: true
    content: |
      http_proxy=http://127.0.0.1:{port}
      https_proxy=http://127.0.0.1:{port}
      HTTP_PROXY=http://127.0.0.1:{port}
      HTTPS_PROXY=http://127.0.0.1:{port}
      no_proxy=localhost,127.0.0.1,::1
  - path: /etc/sudoers.d/90-proxy
    permissions: "0440"
    content: |
      Defaults env_keep += "http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy"
""".format(port=PORT)


def connect(host, port):
    """A connection to a server on the internet. OSError for one at home or on this computer."""
    why = OSError("no such server")
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(address[0].split("%")[0]).is_global:
            raise PermissionError("the AI's computer only gets to the internet")
        s = socket.socket(family, kind, proto)
        s.settimeout(30)
        try:
            s.connect(address)           # (exactly the address that was checked)
            s.settimeout(None)
            return s
        except OSError as e:
            s.close()
            why = e
    raise why


class _Proxy(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(65536).decode("latin-1").split()
        if len(line) != 3:
            return
        method, url, version = line
        head = []
        while (h := self.rfile.readline(65536)) not in (b"\r\n", b"\n", b""):
            head.append(h)
        try:
            if method == "CONNECT":
                host, _, port = url.rpartition(":")
                there = connect(host.strip("[]"), int(port))
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                u = urllib.parse.urlsplit(url)
                if u.scheme != "http" or not u.hostname:
                    raise ValueError("not a web address")
                there = connect(u.hostname, u.port or 80)
                path = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))
                # one request per connection: the next may be for another server
                keep = [h for h in head if not h.lower().startswith((b"proxy-", b"connection:"))]
                there.sendall(f"{method} {path} {version}\r\n".encode("latin-1") + b"".join(keep) +
                              b"Connection: close\r\n\r\n")
        except (OSError, ValueError) as e:
            code = "403 Forbidden" if isinstance(e, PermissionError) else "502 Bad Gateway"
            self.wfile.write(f"HTTP/1.1 {code}\r\nConnection: close\r\nContent-Type: text/plain\r\n\r\n"
                             f"{e}\n".encode())
            return
        with there:
            self._pass(there)

    def _pass(self, there):
        here = self.connection
        # what was read ahead with the request (a form's contents)
        here.setblocking(False)
        try:
            early = self.rfile.read1(65536) or b""
        except OSError:
            early = b""
        here.setblocking(True)
        if early:
            there.sendall(early)
        both = {here: there, there: here}
        while both:
            for s in select.select(list(both), [], [], 600)[0] or [None]:
                if s is None:
                    return
                to = both[s]
                try:
                    data = s.recv(65536)
                    if data:
                        to.sendall(data)
                        continue
                    to.shutdown(socket.SHUT_WR)
                except OSError:
                    return
                del both[s]


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass                             # a program in there hung up


def proxy():
    """Starts the proxy (once) and returns its port on this computer."""
    if not _state["port"]:
        server = _Server(("127.0.0.1", 0), _Proxy)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _state["port"] = server.server_address[1]
    return _state["port"]


def ensure(ssh_cmd):
    """Connects the AI's computer with the proxy, unless it is already."""
    with _lock:
        p = _state["ssh"]
        if p and p.poll() is None:
            return
        _state["ssh"] = subprocess.Popen(
            ssh_cmd("-N", "-o", "ExitOnForwardFailure=yes", "-R", f"127.0.0.1:{PORT}:127.0.0.1:{proxy()}"),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop():
    with _lock:
        if _state["ssh"] and _state["ssh"].poll() is None:
            _state["ssh"].terminate()
        _state["ssh"] = None
