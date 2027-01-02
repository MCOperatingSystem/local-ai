# SPDX-License-Identifier: GPL-3.0-or-later
"""Gets MC-Browser for the AI and starts it. The AI has a copy of the program of its own: made from
the installed MC-Browser, or else downloaded from its releases. It's never the person's: another
folder, another profile (cookies, history), and a look that shows whose window it is.

own_browser.py drives it. That works over a port on this computer which takes one visitor at a time,
and MCOS AI is always that one, so no other program or command can use the AI's browser."""

import contextlib
import glob
import hashlib
import json
import lzma
import os
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request

from . import paths

with contextlib.suppress(ImportError):      # (Windows has none, and no MC-Browser yet)
    import fcntl

NAME = "MC-Browser"
LATEST = "https://api.github.com/repos/Kinggregv2/MC-Browser/releases/latest"
SITE = "https://github.com/Kinggregv2/MC-Browser"
INSTALLED = ("/opt/mcbrowser", "/usr/lib/mcbrowser", "/usr/lib64/mcbrowser")
ARCH = platform.machine()
AVAILABLE = platform.system() == "Linux" and ARCH in ("x86_64", "aarch64")
DAY = 24 * 3600
_getting = threading.Lock()

PREFS = {
    "remote.prefs.recommended": False,           # those are for test robots; a person uses this too
    "browser.startup.page": 3,                   # sign-ins that end with the browser stay (see Program.stop)
    "browser.sessionstore.resume_from_crash": True,
    "browser.shell.checkDefaultBrowser": False,
    "browser.warnOnQuit": False,
    "browser.tabs.warnOnClose": False,
    "browser.tabs.closeWindowWithLastTab": False,
    "browser.startup.blankWindow": False,
    "layout.throttled_frame_rate": 10,           # pages also get on while the window isn't on the screen
    "dom.min_background_timeout_value": 50,
    "dom.timeout.enable_budget_timer_throttling": False,
    "devtools.jsonview.enabled": False,          # data as it is, for the AI
    "toolkit.legacyUserProfileCustomizations.stylesheets": True,
}
LOOK = """/* made by MCOS AI: shows that this is the AI's browser, not yours */
#navigator-toolbox { border-top: 3px solid #1f9d57 !important; }
:root[remotecontrol] #urlbar-background, :root[remotecontrol] .urlbar-background {
  background: color-mix(in srgb, #1f9d57 16%, var(--toolbar-field-background-color, Field)) !important; }
#userContext-icons { display: none !important; }
#nav-bar::after { content: "MCOS AI's browser"; align-self: center; margin: 0 10px; padding: 3px 10px;
  border-radius: 9px; background: #1f9d57; color: white; font-weight: 600; white-space: nowrap; }
"""

# Runs in the browser itself. Its window is there but not on the screen until the person asks for it, and
# closing the window only puts it away again. "show" and "tab <id>" come over a socket in the profile's
# folder: what WebDriver BiDi has for both always puts the window in front of what the person is doing.
DOOR = "mcos.sock"
SCRIPT = r"""

// made by MCOS AI
try {
  let Cc = Components.classes, Ci = Components.interfaces, shown = false, door;
  let base = w => w.docShell.treeOwner.QueryInterface(Ci.nsIInterfaceRequestor).getInterface(Ci.nsIBaseWindow);
  let hide = w => {
    base(w).visibility = false;
    w.docShell.QueryInterface(Ci.nsIBaseWindow).visibility = true;
  };
  let wayland = () => Cc["@mozilla.org/gfx/info;1"].getService(Ci.nsIGfxInfo).windowProtocol.startsWith("wayland");
  let windows = () => Array.from(Services.wm.getEnumerator("navigator:browser"));
  let show = () => {
    shown = true;
    for (let w of windows()) {
      let b = base(w);
      // (there a window can't come to the front by itself, but a new one does)
      if (b.visibility && wayland() && Services.focus.activeWindow != w) b.visibility = false;
      b.visibility = true;
      if (w.windowState == w.STATE_MINIMIZED) w.restore();
      if (Object.hasOwn(w.document, "hidden")) {
        delete w.document.hidden;
        w.gBrowser.selectedBrowser.docShellIsActive = true;
      }
      w.focus();
    }
  };
  let tab = id => {
    let { NavigableManager } = ChromeUtils.importESModule("chrome://remote/content/shared/NavigableManager.sys.mjs");
    let browser = NavigableManager.getBrowsingContextById(id).embedderElement, g = browser.documentGlobal.gBrowser;
    g.selectedTab = g.getTabForBrowser(browser);
  };
  Services.obs.addObserver(w => {
    w.addEventListener("DOMContentLoaded", () => {
      if (w.location.href != "chrome://browser/content/browser.xhtml") return;
      if (!shown) {
        base(w).visibility = false;
        // (it finishes starting once it's painted, which a window that isn't on the screen never is)
        w.addEventListener("load", () => w.setTimeout(() => {
          w.dispatchEvent(new w.Event("MozAfterPaint"));
          // until the window was on the screen once, nothing in it is painted, and pages that wait for that stand
          // still. With a window that says it's hidden (what it does with its tabs then is the browser's own way)
          // they don't wait
          if (shown) return;
          Object.defineProperty(w.document, "hidden", { configurable: true, get: () => true });
          w.gBrowser.selectedBrowser.docShellIsActive = false;
        }, 0), { once: true });
      }
      w.addEventListener("close", e => {
        if (windows().length > 1) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        shown = false;
        hide(w);
      }, true);
    }, { once: true });
  }, "domwindowopened");
  Services.obs.addObserver(() => {
    let file = Services.dirsvc.get("ProfD", Ci.nsIFile);
    file.append("mcos.sock");
    door = Cc["@mozilla.org/network/server-socket;1"].createInstance(Ci.nsIServerSocket);
    door.initWithFilename(file, 0o600, 20);
    door.asyncListen({ onStopListening() {}, onSocketAccepted(_, t) {
      let out = t.openOutputStream(1, 0, 0), into = t.openInputStream(0, 0, 0).QueryInterface(Ci.nsIAsyncInputStream);
      into.asyncWait({ onInputStreamReady() {
        let said = "ok";
        try {
          let text = Cc["@mozilla.org/scriptableinputstream;1"].createInstance(Ci.nsIScriptableInputStream);
          text.init(into);
          let [what, id] = text.read(200).trim().split(" ");
          if (what == "show") show(); else if (what == "tab") tab(id);
        } catch (e) { said = String(e); }
        try { out.write(said, said.length); out.close(); into.close(); } catch (e) {}
      } }, 0, 0, Services.tm.mainThread);
    } });
  }, "final-ui-startup");
  Services.obs.addObserver(() => door.close(), "quit-application");
} catch (e) { Components.utils.reportError(e); }
"""
MADE = hashlib.sha256(SCRIPT.encode()).hexdigest()[:12]      # which SCRIPT a copy has


class Stopped(Exception):
    """The person pressed Stop."""


def folder():
    return os.path.join(paths.root(), "mc-browser")


def screen():
    """The variables a window needs, or None when there's no screen (a scheduled task's service may
    have started before the desktop, so the login session is asked too)."""
    keys = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    if "WAYLAND_DISPLAY" not in env and "DISPLAY" not in env:
        try:
            out = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True,
                                 text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        for line in out.splitlines():
            k, _, v = line.partition("=")
            if k in keys and v:
                env.setdefault(k, v)
    return env if "WAYLAND_DISPLAY" in env or "DISPLAY" in env else None


# --- getting the program ------------------------------------------------------------------------------

def _state():
    try:
        with open(os.path.join(folder(), "state.json")) as f:
            s = json.load(f)
        return s if os.access(os.path.join(folder(), s["dir"], "mcbrowser"), os.X_OK) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _save(s):
    tmp = os.path.join(folder(), "state.json.new")
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, os.path.join(folder(), "state.json"))


def installed():
    """(folder, build) of the MC-Browser on this computer, or None."""
    for d in INSTALLED:
        try:
            with open(os.path.join(d, "application.ini")) as f:
                build = f.read()
        except OSError:
            continue
        if os.access(os.path.join(d, "mcbrowser"), os.X_OK):
            return d, hashlib.sha256(build.encode()).hexdigest()
    return None


def _open(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mcos-local-ai"}),
                                  timeout=timeout)


def _latest():
    """(address, sha256) of the newest release's file for this computer."""
    ending = f".linux-{ARCH}.tar.xz"
    try:
        with _open(LATEST) as r:
            files = [(a["browser_download_url"], (a.get("digest") or "").removeprefix("sha256:"))
                     for a in json.load(r)["assets"]]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
        # GitHub only answers so many questions an hour from one address; its website still has it
        with _open(SITE + "/releases/latest") as r:
            tag = r.geturl().rpartition("/")[2]
        with _open(f"{SITE}/releases/expanded_assets/{tag}") as r:
            page = r.read().decode("utf-8", "replace")
        files = [("https://github.com" + m[1], m[2]) for m in re.finditer(
            r'href="(/[^"]+/releases/download/[^"]+)"(?:(?!href=").)*?sha256:([0-9a-f]{64})', page, re.S)]
    hit = next((f for f in files if f[0].endswith(ending)), None)
    if hit is None:
        raise RuntimeError(f"there's no {NAME} for this kind of computer")
    return hit


def _download(url, want, dest, status, cancelled):
    done, digest = 0, hashlib.sha256()
    with _open(url, 60) as r, open(dest, "wb") as f:
        size = int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(1 << 18):
            if cancelled():
                raise Stopped()
            f.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            status(f"Getting the AI's browser ({min(100, done * 100 // max(1, size))}%)")
    if (size and done != size) or (want and want != digest.hexdigest()):
        raise OSError("the download came out damaged; try again")


def _own(app):
    """What makes a copy the AI's own."""
    file = os.path.join(app, "distribution", "policies.json")
    try:
        with open(file) as f:
            rules = json.load(f)
    except (OSError, ValueError):
        rules = {"policies": {}}
    rules["policies"].update(DisablePrivateBrowsing=True, DontCheckDefaultBrowser=True)
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file, "w") as f:
        json.dump(rules, f, indent=1)
    # MC-Browser starts its own Tor for private windows, on one fixed port. The AI has no private
    # windows, and its Tor would be in the way of the person's MC-Browser: this one ends at once.
    os.makedirs(os.path.join(app, "tor"), exist_ok=True)
    tor = os.path.join(app, "tor", "tor")
    if os.path.lexists(tor):
        os.remove(tor)
    with open(tor, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(tor, 0o755)
    try:
        with open(os.path.join(app, "librewolf.cfg"), encoding="utf-8") as f:
            theirs = f.read()
    except OSError:
        theirs = "// (the first line is never read)"
    with open(os.path.join(app, "mcos.cfg"), "w", encoding="utf-8") as f:
        f.write(theirs + SCRIPT)
    os.makedirs(os.path.join(app, "defaults", "pref"), exist_ok=True)
    with open(os.path.join(app, "defaults", "pref", "zz-mcos.js"), "w") as f:
        f.write('pref("general.config.filename", "mcos.cfg");\npref("general.config.obscure_value", 0);\n'
                'pref("general.config.sandbox_enabled", false);\n')


def get(status=lambda text: None, cancelled=lambda: False, fresh=False):
    """Makes sure the AI's copy is there; gets a newer one if there is one (for a downloaded copy
    that's looked up once a day, and only with fresh). Returns its folder."""
    if not AVAILABLE:
        raise RuntimeError(f"{NAME} doesn't run on this kind of computer")
    while not _getting.acquire(timeout=0.3):
        if cancelled():
            raise Stopped()
        status("Getting the AI's browser")
    try:
        os.makedirs(folder(), mode=0o700, exist_ok=True)
        s, theirs, asset = _state(), installed(), None
        if s and s.get("made") != MADE:        # made by an older MCOS AI
            _own(os.path.join(folder(), s["dir"]))
            s["made"] = MADE
            _save(s)
        if s and (s.get("build") == theirs[1] if theirs else
                  s.get("asset") and (not fresh or 0 <= time.time() - s.get("looked", 0) < DAY)):
            return os.path.join(folder(), s["dir"])
        if not theirs:
            try:
                asset = _latest()
            except (OSError, ValueError, KeyError) as e:
                if s:
                    return os.path.join(folder(), s["dir"])
                raise RuntimeError(f"the AI's browser couldn't be downloaded ({e}). Check the "
                                   "internet connection and try again") from e
            if s and s.get("asset") == asset[0]:
                _save({**s, "looked": time.time()})
                return os.path.join(folder(), s["dir"])
        name = f"app-{time.time_ns()}"
        new = os.path.join(folder(), name + ".new")
        try:
            if theirs:
                status("Getting the AI's browser ready")
                shutil.copytree(theirs[0], new, symlinks=True)
            else:
                pack = os.path.join(folder(), name + ".new.tar.xz")
                try:
                    _download(*asset, pack, status, cancelled)
                    status("Unpacking the AI's browser")
                    with tarfile.open(pack) as t:
                        t.extractall(new, filter="data")
                finally:
                    if os.path.exists(pack):
                        os.remove(pack)
                inner = os.path.join(new, "mcbrowser")
                if os.path.isdir(inner):
                    os.rename(inner, new + ".in")
                    os.rmdir(new)
                    os.rename(new + ".in", new)
            _own(new)
            os.rename(new, os.path.join(folder(), name))
        except (OSError, tarfile.TarError, lzma.LZMAError, shutil.Error) as e:
            if s:                          # the old one still works
                return os.path.join(folder(), s["dir"])
            raise RuntimeError(f"the AI's browser couldn't be set up: {getattr(e, 'strerror', None) or e}") from e
        finally:
            for left in (new, new + ".in"):
                shutil.rmtree(left, ignore_errors=True)
        _save({"dir": name, "looked": time.time(), "made": MADE,
               **({"build": theirs[1]} if theirs else {"asset": asset[0]})})
        return os.path.join(folder(), name)
    finally:
        _getting.release()


def ready():
    return bool(_state())


def _tidy(keep):
    """Removes older copies that no other MCOS AI has open."""
    for n in os.listdir(folder()):
        p = os.path.join(folder(), n)
        if not n.startswith("app-") or not os.path.isdir(p) or n.endswith((".new", ".in")) or p == keep:
            continue
        with open(p + ".lock", "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            shutil.rmtree(p, ignore_errors=True)
            os.remove(p + ".lock")


# --- running it ---------------------------------------------------------------------------------------

class Program:
    """The running browser. port: where it can be told what to do."""

    def __init__(self, app):
        env = screen()
        if env is None:
            raise RuntimeError("there's no screen to show the browser on")
        self.locks = [open(app + ".lock", "w")]
        fcntl.flock(self.locks[0], fcntl.LOCK_SH)
        try:
            _tidy(app)
            self.profile = self._profile()
            self.said = os.path.join(self.profile, "WebDriverBiDiServer.json")
            self.door = os.path.join(self.profile, DOOR)
            for old in (self.said, self.door):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(old)
            argv = [os.path.join(app, "mcbrowser"), "--new-instance", "--profile", self.profile,
                    "--name", paths.APP_ID, "--class", paths.APP_ID, "--remote-debugging-port", "0"]
            if ends := shutil.which("setpriv"):       # if MCOS AI crashes, the browser ends too
                argv = [ends, "--pdeathsig", "TERM", *argv]
            started, box = threading.Event(), {}

            def run():     # (it would also end with the thread that started it, so that one stays)
                try:
                    box["p"] = subprocess.Popen(argv, env={**os.environ, **env}, stdin=subprocess.DEVNULL,
                                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                start_new_session=True)
                except OSError as e:
                    box["e"] = e
                started.set()
                if "p" in box:
                    box["p"].wait()
            threading.Thread(target=run, daemon=True).start()
            started.wait()
            if "e" in box:
                raise RuntimeError(f"the AI's browser didn't start: {box['e'].strerror}")
            self.p = box["p"]
            self.port = self._port()
        except BaseException:
            if hasattr(self, "p"):
                self.p.kill()
            self._unlock()
            raise

    def _unlock(self):
        for f in self.locks:
            f.close()

    def _profile(self):
        """The AI's profile; a second MCOS AI (a scheduled task) gets another one."""
        for i in range(1, 50):
            p = os.path.join(folder(), "profile" + (f"-{i}" if i > 1 else ""))
            os.makedirs(os.path.join(p, "chrome"), mode=0o700, exist_ok=True)
            lock = open(os.path.join(p, "mcos.lock"), "w")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                lock.close()
                continue
            self.locks.append(lock)
            with open(os.path.join(p, "user.js"), "w") as f:
                f.writelines(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in PREFS.items())
            with open(os.path.join(p, "chrome", "userChrome.css"), "w") as f:
                f.write(LOOK)
            return p
        raise RuntimeError("too many of the AI's browsers are open")

    def _port(self, most=60):
        end = time.monotonic() + most
        while time.monotonic() < end:
            if self.p.poll() is not None:
                break
            try:
                with open(self.said) as f:
                    return int(json.load(f)["ws_port"])
            except (OSError, ValueError, KeyError):
                time.sleep(0.05)
        raise RuntimeError("the AI's browser didn't start. If it keeps happening, restart the computer")

    def alive(self):
        return self.p.poll() is None

    def stop(self, wait=10):
        """Waits for it to close by itself first, so it saves its sign-ins."""
        for ask in (lambda: None, self.p.terminate, self.p.kill):
            ask()
            try:
                self.p.wait(wait)
                break
            except subprocess.TimeoutExpired:
                wait = 5
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.door)
        self._unlock()


def _doors():
    """Every open browser of the AI: scheduled tasks have one of their own."""
    return glob.glob(os.path.join(glob.escape(folder()), "profile*", DOOR))


def is_open():
    return bool(_doors())


def tell(door, what):
    """Says "show" or "tab <id>" to an open browser. Whether it did that."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(5)
        try:
            s.connect(door)
            s.sendall(what.encode())
            return s.recv(200) == b"ok"
        except OSError:
            return False


def show():
    """Puts the open browsers on the person's screen, in front. Whether there was one."""
    return any([tell(d, "show") for d in _doors()])
