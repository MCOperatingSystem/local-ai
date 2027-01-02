# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the models with Ollama (https://ollama.com): always Local AI's own copy of Ollama's
official Linux build (in Local AI's folder, on its own port), started with every graphics
backend switched on. A distribution's Ollama package is often built without graphics card
support (e.g. Arch's plain "ollama"), which makes models crawl on the processor."""

import atexit
import contextlib
import contextvars
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import osdep, paths, remote

HOST = os.environ.get("MCOS_OLLAMA_HOST", "127.0.0.1:11435")
API = f"http://{HOST}"
MANUAL = "MCOS_OLLAMA_HOST" in os.environ     # they run their own


_crew = contextvars.ContextVar("crew", default="")


def api():
    """Where the runner answers: this computer's own, or the home server's (Server Link)."""
    r = remote.active()
    return (r.get("url") or f"http://{r['host']}") if r else _crew.get() or API


def _open(req, timeout):
    """urlopen for the runner; a home PC's needs its certificate and our token."""
    r = remote.active()
    if r and r.get("own"):
        from . import home
        return home.open_url(req, timeout)
    return _direct.open(req, timeout=timeout)


# never through a proxy: what's written to an own AI goes straight to it
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
HF = "https://huggingface.co/v2/"
RELEASE = "https://github.com/ollama/ollama/releases/latest/download/"


class OllamaError(Exception):
    pass


def _arch():
    return "arm64" if platform.machine().lower() in ("aarch64", "arm64") else "amd64"


def _build():
    """The name of Ollama's download for this system."""
    return "ollama-darwin" if osdep.MAC else \
        f"ollama-{'windows' if osdep.WINDOWS else 'linux'}-{_arch()}"


def own_dir():
    return os.path.join(paths.runtime(), "ollama")


def binary():
    own = os.path.join(own_dir(), "ollama.exe" if osdep.WINDOWS else
                       "ollama" if osdep.MAC else os.path.join("bin", "ollama"))
    return own if os.access(own, os.X_OK) else None


def has_rocm():
    return os.path.isdir(os.path.join(own_dir(), "lib", "ollama", "rocm"))


def request(path, body=None, timeout=30, method=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(api() + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    return _open(req, timeout)


def call(path, body=None, timeout=30, method=None):
    try:
        with request(path, body, timeout, method) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise OllamaError(_error_text(e)) from e
    except (OSError, ValueError) as e:
        raise OllamaError(f"Couldn't reach the AI runner: {e}") from e


def _error_text(e):
    try:
        return json.loads(e.read()).get("error") or str(e)
    except (OSError, ValueError):
        return str(e)


def running():
    try:
        with request("/api/version", timeout=2) as r:
            return json.load(r).get("version") or "?"
    except (OSError, ValueError):
        return None


def up(base):
    """Whether a runner answers at this address on this computer."""
    try:
        with _direct.open(base + "/api/version", timeout=2):
            return True
    except OSError:
        return False


def _download(url, dest, progress):
    req = urllib.request.Request(url, headers={"User-Agent": "mcos-local-ai"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total and time.time() - last > 0.5:
                last = time.time()
                progress(f"Downloading the AI runner… {done * 100 // total}%")


def _extract(archive, dest):
    os.makedirs(dest, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
        return
    if archive.endswith(".zst"):
        # Python's tarfile can't read zstd before 3.14; tar can when zstd is installed
        subprocess.run(["tar", "--zstd", "-xf", archive, "-C", dest], check=True)
        return
    with tarfile.open(archive) as t:
        t.extractall(dest, filter="data")


def install(progress=lambda s: None, amd=False, only_rocm=False):
    """Downloads Ollama's official build (+ its AMD graphics part when asked)."""
    base = _build()
    parts = [base] + ([f"{base}-rocm"] if amd and _arch() == "amd64" and not osdep.MAC else [])
    if only_rocm:
        parts = parts[1:]
    tmp = own_dir() + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    if only_rocm:
        shutil.copytree(own_dir(), tmp, symlinks=True)
    else:
        os.makedirs(tmp)
    for part in parts:
        for ext in ((".zip",) if osdep.WINDOWS else (".tar.zst", ".tgz")):
            archive = os.path.join(paths.runtime(), part + ext)
            try:
                _download(RELEASE + part + ext, archive, progress)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue
                raise
            progress("Unpacking the AI runner…")
            try:
                _extract(archive, tmp)
            finally:
                os.remove(archive)
            break
        else:
            if part == base:
                raise OllamaError("Couldn't find Ollama's download for this computer.")
    shutil.rmtree(own_dir(), ignore_errors=True)
    os.replace(tmp, own_dir())
    return binary()


_starting = threading.RLock()


def start(progress=lambda s: None, amd=False, local=False):
    """Makes sure Ollama answers, installing it first if needed. local: this computer's own,
    also when this computer uses a home PC's."""
    if up(API) if local else running():
        return
    r = None if local else remote.active()
    if r:
        from . import home
        progress(f"Looking for {remote.name()}…")
        if r.get("own") and home.refresh():
            progress(f"Starting the AI on {remote.name()}…")   # (the first time it installs it)
            return call("/api/version", timeout=900)
        raise OllamaError(f"{remote.name()} isn't answering. Check that it's on and sharing its "
                          "AI, or switch to \"This PC\" at the top left.")
    with _starting:                       # (several AIs may want it at once)
        if not up(API):
            _start_here(progress, amd)


# What an old runner says about an AI that came out after it
TOO_OLD = re.compile(r"newer version of ollama|unknown (model )?architecture|unsupported (model )?architecture", re.I)
_renewed = []


def renew(why, progress=lambda s: None):
    """Gets the newest runner when this one is too old for an AI: it's only downloaded once, and AIs come
    out all the time. Whether it's worth trying again."""
    if _renewed or remote.active() or not TOO_OLD.search(why) or not binary():
        return False
    with _starting:
        _renewed.append(True)             # (once: the newest one may not know it either)
        amd = has_rocm()
        progress("Updating the AI runner…")
        mine = os.path.realpath(own_dir())
        if not osdep.LINUX:
            osdep.end_programs(mine)      # (Windows can't replace a program that runs)
        install(progress, amd)            # (the old one goes on until the new one is there)
        for n in filter(str.isdigit, os.listdir("/proc")) if osdep.LINUX else ():
            try:
                exe = os.readlink(f"/proc/{n}/exe").removesuffix(" (deleted)")
                if exe.startswith((mine + "/", os.path.realpath(mine) + "/")):
                    os.kill(int(n), signal.SIGTERM)
            except OSError:
                continue
        for _ in range(40):
            if not up(API):
                break
            time.sleep(0.25)
        _start_here(progress, amd)
    return True


def _start_here(progress, amd):
    exe = binary()
    if not exe:
        exe = install(progress, amd)
    elif amd and _arch() == "amd64" and not osdep.MAC and not has_rocm():
        exe = install(progress, amd, only_rocm=True)
    progress("Starting the AI runner…")
    env = dict(os.environ, OLLAMA_HOST=HOST, OLLAMA_MODELS=paths.models(),
               # Vulkan: graphics cards that CUDA/ROCm don't cover (many AMD and Intel ones)
               OLLAMA_VULKAN="1", OLLAMA_KEEP_ALIVE="30m",
               OLLAMA_NO_CLOUD="1")       # Ollama can also pass chats on to its own servers
    os.makedirs(paths.models(), exist_ok=True)
    os.makedirs(paths.root(), exist_ok=True)
    log = open(os.path.join(paths.root(), "ollama.log"), "ab")
    subprocess.Popen([exe, "serve"], env=env, stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        if up(API):
            return
        time.sleep(0.5)
    raise OllamaError("The AI runner didn't start. See " +
                      os.path.join(paths.root(), "ollama.log"))


# --- a runner that answers many at once ----------------------------------------------------------------
#
# How many answers a runner writes at a time is fixed when it starts, and every one of them takes memory,
# also when only one is needed. So a team of agents gets a runner of its own for as long as it works.

_many = {"process": None, "at": "", "n": 0}


def _crew_note():
    return os.path.join(paths.root(), "crew-runner.pid")


def start_crew(n):
    """Starts the runner for n answers at a time, and takes the AIs out of the usual one's memory."""
    with _starting:
        p = _many["process"]
        if p and p.poll() is None and _many["n"] == n and up("http://" + _many["at"]):
            return
        stop_crew()
        _end_old_crew()
        exe = binary()
        if not exe:
            raise OllamaError("The AI runner isn't there yet.")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            at = f"127.0.0.1:{s.getsockname()[1]}"
        env = dict(os.environ, OLLAMA_HOST=at, OLLAMA_MODELS=paths.models(), OLLAMA_VULKAN="1",
                   OLLAMA_KEEP_ALIVE="5m", OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL=str(n))
        with open(os.path.join(paths.root(), "ollama-crew.log"), "wb") as log:
            p = subprocess.Popen([exe, "serve"], env=env, stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
        _many.update(process=p, at=at, n=n)
        with open(_crew_note(), "w") as f:
            f.write(str(p.pid))
        for _ in range(60):
            if up("http://" + at):
                break
            time.sleep(0.5)
        else:
            stop_crew()
            raise OllamaError("The AI runner for the team didn't start.")
    with remote.here():
        try:
            for m in call("/api/ps").get("models", []):      # (it first finishes what it's writing)
                call("/api/generate", {"model": m["name"], "keep_alive": 0}, timeout=60)
            for _ in range(60):       # both in memory at once can be more than there is
                if not call("/api/ps").get("models"):
                    break
                time.sleep(0.5)
        except OllamaError:
            pass


def stop_crew():
    """Frees the memory for the usual runner."""
    with _starting:
        p, _many["process"] = _many["process"], None
        if p and p.poll() is None and not osdep.LINUX:
            osdep.end(p.pid)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        if p:
            with contextlib.suppress(OSError):
                if osdep.LINUX:
                    os.killpg(p.pid, signal.SIGKILL)       # an AI it loaded may hold its memory a little longer
            with contextlib.suppress(OSError):
                os.remove(_crew_note())


atexit.register(stop_crew)


def _end_old_crew():
    """One that was left when MCOS AI crashed."""
    try:
        with open(_crew_note()) as f:
            pid = int(f.read())
        if not osdep.LINUX:
            if osdep.command_line(pid).startswith(own_dir()):
                osdep.end(pid)
            return
        exe = os.readlink(f"/proc/{pid}/exe")
        if exe.startswith(os.path.realpath(own_dir()) + "/"):
            os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass


@contextlib.contextmanager
def crew():
    """Inside this, for this thread, the team's runner answers instead of the usual one."""
    token = _crew.set("http://" + _many["at"] if _many["process"] else "")
    try:
        yield
    finally:
        _crew.reset(token)


def is_cloud(name):
    """Ollama's names for models that run on its servers instead of here."""
    return bool(re.search(r"[:-]cloud$", name.strip(), re.I))


def check_private(model):
    """OllamaError unless this model really runs on this computer, or on the server in the person's own
    network that they picked. For private chats, just before anything is sent."""
    host = urllib.parse.urlsplit(api()).hostname
    if not remote.private_ok() or host not in ("127.0.0.1", "localhost", "::1") or is_cloud(model) or \
            call("/api/show", {"model": model}).get("remote_host"):
        raise OllamaError("This AI doesn't run on this PC or your own server, so it can't be used "
                          "for a private chat. Nothing was sent.")


def gpu_share(model):
    """How much of a loaded model sits in graphics memory (0..1), or None if not loaded."""
    try:
        loaded = call("/api/ps").get("models", [])
    except OllamaError:
        return None
    for m in loaded:
        if m.get("name") == model or m.get("model") == model:
            size = m.get("size") or 0
            return (m.get("size_vram") or 0) / size if size else None
    return None


def model_list():
    """[{name, size, modified_at}] of the models in Local AI's Ollama."""
    return call("/api/tags").get("models", [])


def installed_models():
    return [m["name"] for m in call("/api/tags").get("models", [])]


def has(name):
    try:
        names = installed_models()
    except OllamaError:
        return False
    return name in names or name.lower() in (n.lower() for n in names)


# Download errors that go away when tried again.
PASSING_ERRORS = ("eof", "connection reset", "connection refused",
                  "timeout", "timed out", "max retries exceeded", "status code 5")


_sees = {}                    # (runner's address, model): whether it can look at pictures


def sees(model):
    """Whether this AI can look at pictures. Yes when the runner doesn't say."""
    at = (api(), model)
    if at not in _sees:
        try:
            can = call("/api/show", {"model": model}).get("capabilities")
        except (OllamaError, OSError, AttributeError):
            return True
        if not can:
            return True
        _sees[at] = "vision" in can
    return _sees[at]


def pull(name, progress=lambda done, total, status: None, cancelled=lambda: False, tries=5):
    """Downloads a model through Ollama (it resumes when started again)."""
    for attempt in range(1, tries + 1):
        try:
            return _pull(name, progress, cancelled)
        except OllamaError as e:
            if "no location header" in str(e).lower() and attempt < tries and _small_files(name):
                continue
            if attempt < tries and renew(str(e), lambda s: progress(0, 0, s)):
                continue
            if attempt == tries or not any(p in str(e).lower() for p in PASSING_ERRORS):
                raise
        for _ in range(attempt * 4):
            if cancelled():
                return False
            time.sleep(0.5)


def _small_files(name, limit=16 * 1024 * 1024):
    """Hands Ollama a Hugging Face model's small files (chat template, settings). Hugging Face
    sends those directly instead of with a redirect, which Ollama's own download can't handle.
    Returns whether there was anything new to hand over."""
    host, _, rest = name.partition("/")
    if host not in ("hf.co", "huggingface.co"):
        return False
    repo, _, tag = rest.partition(":")
    base = HF + repo
    added = False
    try:
        manifest = json.loads(_fetch(f"{base}/manifests/{tag or 'latest'}", limit))
        for layer in [*manifest.get("layers", []), manifest.get("config") or {}]:
            digest = layer.get("digest", "")
            if not digest or layer.get("size", limit) >= limit or _has_blob(digest):
                continue
            # Ollama checks the contents against the digest itself
            data = _fetch(f"{base}/blobs/{digest}", limit)
            req = urllib.request.Request(f"{api()}/api/blobs/{digest}", data=data, method="POST",
                                         headers={"Content-Type": "application/octet-stream"})
            with _open(req, 60):
                added = True
    except (OSError, ValueError) as e:
        raise OllamaError(f"Couldn't download the model's settings from Hugging Face: {e}") from e
    return added


def _fetch(url, limit):
    req = urllib.request.Request(url, headers={"User-Agent": "mcos-local-ai"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("the file is bigger than expected")
    return data


def _has_blob(digest):
    try:
        with _open(urllib.request.Request(f"{api()}/api/blobs/{digest}", method="HEAD"), 10):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def _pull(name, progress, cancelled):
    try:
        with request("/api/pull", {"model": name, "stream": True}, timeout=600) as r:
            for line in r:
                if cancelled():
                    return False
                msg = json.loads(line)
                if msg.get("error"):
                    raise OllamaError(msg["error"])
                progress(msg.get("completed", 0), msg.get("total", 0), msg.get("status", ""))
                if msg.get("status") == "success":
                    return True
    except urllib.error.HTTPError as e:
        raise OllamaError(_error_text(e)) from e
    return False


def delete(name):
    try:
        with request("/api/delete", {"model": name}, method="DELETE"):
            pass
    except urllib.error.HTTPError as e:
        raise OllamaError(_error_text(e)) from e


def chat_stream(model, messages, ctx=8192, cancelled=lambda: False):
    """Yields ("thinking"|"text", piece) while the model answers."""
    body = {"model": model, "messages": messages, "stream": True,
            "options": {"num_ctx": ctx}}
    try:
        with request("/api/chat", body, timeout=600) as r:
            for line in r:
                if cancelled():
                    return
                msg = json.loads(line)
                if msg.get("error"):
                    raise OllamaError(msg["error"])
                m = msg.get("message") or {}
                if m.get("thinking"):
                    yield "thinking", m["thinking"]
                if m.get("content"):
                    yield "text", m["content"]
                if msg.get("done"):
                    return
    except urllib.error.HTTPError as e:
        raise OllamaError(_error_text(e)) from e


def chat(model, messages, tools=None, ctx=8192, fmt=None, timeout=600, think=None, steady=False):
    """One whole answer (with tool calls, for the coding agent and the game bridge)."""
    body = {"model": model, "messages": messages, "stream": False, "options": {"num_ctx": ctx}}
    if steady:                        # the same question gets the same answer
        body["options"]["temperature"] = 0
    if think is not None:
        body["think"] = think
    if tools:
        body["tools"] = tools
    if fmt:
        body["format"] = fmt
    return call("/api/chat", body, timeout=timeout).get("message") or {}
