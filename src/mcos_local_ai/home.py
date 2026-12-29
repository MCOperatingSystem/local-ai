# SPDX-License-Identifier: GPL-3.0-or-later
"""Home PC mode: MCOS AI on one computer uses the AI that runs on another one at home.

The home PC shares its Ollama over TLS on the home network only. Pairing: it shows a code
(10 letters and digits, 10 minutes). Both sides prove they know the code together with the
home PC's certificate, so nobody in between can pose as either one. After that the other
computer keeps the certificate (only that exact one is accepted) and a token; the home PC
keeps only the token's hash and can take it back."""

import base64
import datetime
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import socket
import socketserver
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, hardware, knowledge, ollama, paths

PORT = 11437
HELLO = b"mcos-home-1?"
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # none that look alike
CODE_TIME, TRIES = 600, 10
MAX_BODY = 200 * 1024 * 1024
# what another computer may ask this one's Ollama for
ALLOWED = [("GET", r"/api/(version|tags|ps)"), ("POST", r"/api/(chat|pull|show)"),
           ("DELETE", r"/api/delete"), ("HEAD", r"/api/blobs/sha256:[0-9a-f]{64}"),
           ("POST", r"/api/blobs/sha256:[0-9a-f]{64}")]
_lock, _starting = threading.RLock(), threading.Lock()


class HomeError(Exception):
    pass


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    from .connections import write_private
    write_private(path, data)


def _proof(code, side, nonce, cert):
    """Shows knowledge of the code for exactly this certificate."""
    key = hashlib.scrypt(re.sub(r"[^A-Z0-9]", "", code.upper()).encode(), salt=nonce,
                         n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.new(key, side + hashlib.sha256(cert).digest(), "sha256").hexdigest()


def at_home(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_private or ip.is_loopback or ip.is_link_local


# --- the home PC: sharing its AI --------------------------------------------------------------

def share_file():
    return os.path.join(paths.root(), "home-share.json")


def shared():
    return bool(_read(share_file()).get("on"))


def _make_cert():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MCOS home PC")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=2))
            .not_valid_after(now + datetime.timedelta(days=36500))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode())


def share(on):
    with _lock:
        data = _read(share_file())
        if on and not data.get("cert"):
            data["cert"], data["key"] = _make_cert()
        data["on"] = bool(on)
        data.pop("code", None)
        _write(share_file(), data)


def new_code():
    """A fresh pairing code, shown as ABCDE-FGHJK."""
    code = "".join(secrets.choice(LETTERS) for _ in range(10))
    with _lock:
        data = _read(share_file())
        data["code"] = {"code": code, "until": time.time() + CODE_TIME, "tries": TRIES}
        _write(share_file(), data)
    return code[:5] + "-" + code[5:]


def guests():
    """[(id, name)] of the computers that may use this one's AI."""
    return [(t["hash"], t.get("name") or "Computer") for t in
            _read(share_file()).get("tokens", [])]


def drop_guest(gid):
    with _lock:
        data = _read(share_file())
        data["tokens"] = [t for t in data.get("tokens", []) if t["hash"] != gid]
        _write(share_file(), data)


def _pair(body):
    """The home PC's half of pairing: the answer, or None when the code is wrong."""
    try:
        req = json.loads(body)
        nonce, mac = base64.b64decode(req["nonce"]), str(req["proof"])
        name = str(req.get("name") or "Computer")[:60]
    except (ValueError, KeyError, TypeError):
        return None
    with _lock:
        data = _read(share_file())
        code = data.get("code") or {}
        if len(nonce) != 32 or not code or time.time() > code["until"] or code["tries"] < 1:
            return None
        code["tries"] -= 1
        cert = ssl.PEM_cert_to_DER_cert(data["cert"])
        good = hmac.compare_digest(_proof(code["code"], b"guest", nonce, cert), mac)
        answer = None
        if good:
            token = secrets.token_urlsafe(32)
            answer = {"proof": _proof(code["code"], b"home", nonce, cert), "token": token,
                      "name": socket.gethostname(), "specs": _specs()}
            data.pop("code")              # one code, one computer
            data.setdefault("tokens", []).append(
                {"hash": hashlib.sha256(token.encode()).hexdigest(), "name": name})
        _write(share_file(), data)
        return answer


def _specs():
    s = hardware.detect(paths.root(), local=True)
    return {"ram_total": s.ram_total, "ram_available": s.ram_available, "cpu_name": s.cpu_name,
            "cpu_threads": s.cpu_threads, "cpu_flags": sorted(s.cpu_flags),
            "disk_free": s.disk_free, "wikipedia": bool(knowledge.zim_path()), "gpus": [
                {"name": g.name, "vram": g.vram, "vendor": g.vendor, "dedicated": g.dedicated}
                for g in s.gpus]}


class _Handler(http.server.BaseHTTPRequestHandler):
    timeout = 60
    disable_nagle_algorithm = True        # each word goes out at once, not with the next ones

    def setup(self):
        self.request.settimeout(15)
        self.request.do_handshake()
        super().setup()

    def answer(self, status, data=b""):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def known(self):
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        h = hashlib.sha256(token.encode()).hexdigest()
        return any(hmac.compare_digest(h, gid) for gid, _ in guests())

    def handle_any(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self.answer(400)
        if self.path == "/pair" and self.command == "POST":
            a = _pair(self.rfile.read(n)) if 0 < n < 4096 else None
            return self.answer(200 if a else 403, a or {"error": "wrong code"})
        if not self.known():
            return self.answer(401, {"error": "This computer isn't connected to the home PC any "
                                     "more. Connect it again in MCOS AI."})
        if self.path == "/specs" and self.command == "GET":
            return self.answer(200, _specs())
        if self.path == "/wikipedia" and self.command == "POST":
            return self.wikipedia(self.rfile.read(n) if 0 < n < 10_000 else b"")
        if not 0 <= n <= MAX_BODY or not any(
                m == self.command and re.fullmatch(p, self.path) for m, p in ALLOWED):
            return self.answer(403, {"error": "That isn't shared."})
        self.forward(self.rfile.read(n) if n else None)

    def wikipedia(self, body):
        """An article from this computer's offline copy."""
        try:
            req = json.loads(body)
            text = knowledge.read_here(str(req["query"])[:500], int(req.get("page") or 1))
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.answer(400, {"error": "What should be looked up?"})
        except Exception as e:  # noqa: BLE001  (a damaged file)
            return self.answer(500, {"error": f"The copy of Wikipedia can't be read: {e}"})
        if text is None:
            return self.answer(404, {"error": "There's no offline copy of Wikipedia here."})
        self.answer(200, {"text": text})

    def forward(self, body):
        try:
            with _starting:
                if not ollama.up(ollama.API):
                    gpu = hardware.detect(paths.root(), local=True).gpu
                    ollama.start(amd=bool(gpu and gpu.vendor == "amd"), local=True)
            req = urllib.request.Request(ollama.API + self.path, data=body, method=self.command,
                                         headers={"Content-Type": self.headers.get(
                                             "Content-Type") or "application/json"})
            r = urllib.request.urlopen(req, timeout=1800)
        except urllib.error.HTTPError as e:
            return self.answer(e.code, e.read())
        except (OSError, ollama.OllamaError) as e:
            return self.answer(502, {"error": f"The AI on the home PC didn't start: {e}"})
        with r:
            self.send_response(r.status)
            self.send_header("Content-Type", r.headers.get("Content-Type") or "application/json")
            self.end_headers()
            # as it's written, piece by piece; when the other side hangs up, so does Ollama's
            while piece := r.read1(65536):
                self.wfile.write(piece)
                self.wfile.flush()

    do_GET = do_POST = do_DELETE = do_HEAD = handle_any

    def log_message(self, *a):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # (HTTPServer asks the network for this computer's full name here: on a Mac that can take a minute)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "", self.server_address[1]

    def __init__(self, port, context):
        self.context = context
        super().__init__(("0.0.0.0", port), _Handler)

    def verify_request(self, request, address):
        return at_home(address[0])

    def get_request(self):
        s, address = super().get_request()
        # the handshake happens in the connection's own thread, so nobody can hold up the rest
        return self.context.wrap_socket(s, server_side=True, do_handshake_on_connect=False), \
            address

    def handle_error(self, request, address):
        pass                              # someone hung up


class Host:
    """Answers other computers while sharing is on. The games' service and the window both run
    one; whoever gets the port first does the work."""

    def __init__(self, port=PORT):
        self.port, self.server, self.udp = port, None, None
        self.stopped = threading.Event()

    def keep(self):
        """Follows the switch in Settings until stop()."""
        def loop():
            while not self.stopped.wait(2):
                self.check()
        self.check()
        threading.Thread(target=loop, daemon=True).start()

    def check(self):
        on = shared()
        if on and self.server is None:
            try:
                self.open()
            except OSError:
                self.close()              # the other one has it
        elif not on and self.server is not None:
            self.close()

    def open(self):
        data = _read(share_file())
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        import random
        import tempfile
        with tempfile.TemporaryDirectory() as folder:     # (made readable to us only)
            pem = os.path.join(folder, "home.pem")
            with open(pem, "w") as f:                     # (closed first: Windows doesn't share open files)
                f.write(data["key"] + data["cert"])
            context.load_cert_chain(pem)
        # the same number for both; with "any free one" (0) it can be free for only one of them
        for left in range(9 if self.port == 0 else 0, -1, -1):
            # (Windows keeps whole stretches of numbers for itself, so the next free one may not do either)
            port = self.port or random.randrange(20000, 60000)
            try:
                self.server = _Server(port, context)
            except OSError:
                if not left:
                    raise
                continue
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self.udp.bind(("0.0.0.0", self.server.server_port))
                break
            except OSError:
                self.udp.close()
                self.server.server_close()      # (it isn't serving yet, so no shutdown)
                self.server = self.udp = None
                if not left:
                    raise
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        threading.Thread(target=self._say_hello, args=(self.udp, data["cert"]),
                         daemon=True).start()

    def _say_hello(self, sock, cert):
        me = json.dumps({"mcos": 1, "name": socket.gethostname(), "port": self.port,
                         "id": cert_id(cert)}).encode()
        while True:
            try:
                data, address = sock.recvfrom(64)
                if data == HELLO and at_home(address[0]):
                    sock.sendto(me, address)
            except OSError:
                if sock.fileno() < 0:
                    return

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if self.udp:
            self.udp.close()
        self.server = self.udp = None

    def stop(self):
        self.stopped.set()
        self.close()


# --- the other computer: using the home PC's AI ------------------------------------------------

def link_file():
    return os.path.join(paths.root(), "home-pc.json")


def link():
    """The home PC this computer is connected to, or None."""
    d = _read(link_file())
    return d if d.get("url") and d.get("cert") and d.get("token") else None


def unlink():
    try:
        os.remove(link_file())
    except FileNotFoundError:
        pass


def cert_id(pem):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def find(seconds=2.0, port=PORT):
    """Home PCs that answer on this network: [{"name", "url", "id"}]."""
    out = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.3)
        for to in ("255.255.255.255", "127.0.0.1"):
            try:
                s.sendto(HELLO, (to, port))
            except OSError:
                pass
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                data, address = s.recvfrom(2048)
                d = json.loads(data)
                if d.get("mcos") == 1:
                    out.setdefault(d["id"], {"name": str(d["name"])[:60], "id": str(d["id"]),
                                             "url": f"https://{address[0]}:{int(d['port'])}"})
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
    return list(out.values())


def _context(pem):
    """Accepts exactly this certificate and nothing else."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.minimum_version = ssl.TLSVersion.TLSv1_3
    c.check_hostname = False              # the address may change; the certificate may not
    c.load_verify_locations(cadata=pem)
    return c


def _open(req, pem, timeout):
    # no proxy: this never leaves the home network
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                       urllib.request.HTTPSHandler(context=_context(pem))
                                       ).open(req, timeout=timeout)


def open_url(req, timeout):
    """urlopen for the linked home PC."""
    d = link()
    if not d:
        raise OSError("no home PC is connected")
    req.add_header("Authorization", "Bearer " + d["token"])
    return _open(req, d["cert"], timeout)


def wikipedia(query, page=1):
    """An article from the home PC's offline copy of Wikipedia."""
    req = urllib.request.Request(link()["url"] + "/wikipedia", method="POST", data=json.dumps(
        {"query": query, "page": page}).encode())
    with open_url(req, 60) as r:
        return str(json.loads(r.read(1_000_000))["text"])


_looked = 0.0


def look_again():
    """Notices in the background what changed on the home PC, like a new copy of Wikipedia. At
    most every 10 minutes."""
    global _looked
    if _looked and time.monotonic() < _looked + 600:
        return
    _looked = time.monotonic()

    def look():
        try:
            d = link()
            with open_url(urllib.request.Request(d["url"] + "/specs"), 6) as r:
                specs = json.loads(r.read(100_000))
        except (OSError, ValueError, TypeError):
            return
        now = link()
        if now and now["token"] == d["token"] and isinstance(specs, dict):
            _write(link_file(), {**now, "specs": specs})
    threading.Thread(target=look, daemon=True).start()


def connect(code, address=""):
    """Pairs with the home PC that shows this code. Returns its name; HomeError says why not."""
    if len(re.sub(r"[^A-Z0-9]", "", code.upper())) != 10:
        raise HomeError("The code has 10 letters and digits, like ABCDE-FGHJK.")
    address = re.sub(r"^https?://", "", address.strip()).strip("/")
    if address:
        places = [f"https://{address}" if re.search(r":\d+$", address)
                  else f"https://{address}:{PORT}"]
    else:
        places = [p["url"] for p in find()]
        if not places:
            raise HomeError("Couldn't find your home PC. Is it on, on the same network, and is "
                            "sharing switched on there? You can also type its address.")
    wrong = False
    for url in places:
        u = urllib.parse.urlparse(url)
        try:
            pem = ssl.get_server_certificate((u.hostname, u.port), timeout=8)
        except (OSError, ValueError):
            continue
        der, nonce = ssl.PEM_cert_to_DER_cert(pem), secrets.token_bytes(32)
        body = json.dumps({"nonce": base64.b64encode(nonce).decode(),
                           "proof": _proof(code, b"guest", nonce, der),
                           "name": socket.gethostname()}).encode()
        try:
            with _open(urllib.request.Request(url + "/pair", data=body, method="POST"), pem,
                       20) as r:
                a = json.loads(r.read(100_000))
        except urllib.error.HTTPError:
            wrong = True
            continue
        except (OSError, ValueError):
            continue
        if not hmac.compare_digest(_proof(code, b"home", nonce, der), str(a.get("proof"))):
            wrong = True
            continue
        _write(link_file(), {"url": url, "name": str(a["name"])[:60], "cert": pem,
                             "token": a["token"], "specs": a.get("specs") or {}})
        config.update(ai_where="home")
        return str(a["name"])
    raise HomeError("That code isn't right, or it's older than 10 minutes. Make a new one on "
                    "the home PC." if wrong else "Couldn't reach your home PC. Is it on, and is "
                    "sharing switched on there?")


def refresh():
    """Finds the home PC again after its address changed, and reads its hardware anew. True
    when it answers."""
    d = link()
    if not d:
        return False
    mine = cert_id(d["cert"])
    for url in [d["url"]] + [None]:
        if url is None:
            url = next((p["url"] for p in find() if p["id"] == mine), None)
            if not url or url == d["url"]:
                return False
        try:
            req = urllib.request.Request(url + "/specs",
                                         headers={"Authorization": "Bearer " + d["token"]})
            with _open(req, d["cert"], 6) as r:
                specs = json.loads(r.read(100_000))
        except (OSError, ValueError):
            continue
        _write(link_file(), {**d, "url": url, "specs": specs})
        return True
    return False
