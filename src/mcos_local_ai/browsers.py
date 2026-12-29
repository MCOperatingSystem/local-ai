# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeps every AI away from the person's own browsers. Plain code, no AI: it finds the installed
and running Firefox- and Chromium-based browsers and where they keep cookies, passwords and
history. The AI has its own browser with its own cookies (own_browser.py: a copy of MC-Browser in MCOS AI's own
folder, never the installed one); there is no setting
that lets it use another one.

* Files: the assistant's file tools refuse anything in a browser's folders.
* Opening: open_on_screen refuses browsers, websites, and files that a browser would open.
* Commands run in a sandbox (bubblewrap) without the browsers' programs and folders, and without
  the screen, the desktop's message bus, sound and input devices. So a command can't open a
  window, take a picture of one, or ask another program to do it. No sandbox, no commands.

What this can't stop: "sudo" commands, which run as the administrator, outside the sandbox. They
are only checked by their text, and always need the person's yes and password. The same goes for
a script the AI made that the person starts themselves later."""

import glob
import os
import re
import shutil
import subprocess

from . import osdep, paths

NAMES = re.compile(
    r"(?:^|[./_\s-])(firefox|mozilla|librewolf|waterfox|floorp|zen(?=$|[\s_-]?browser)|icecat|"
    r"palemoon|pale moon|basilisk|seamonkey|tor-?browser|mullvad-?browser|mc-?browser|chromium|"
    r"(?:google[.-])?chrome|thorium|brave|bravesoftware|vivaldi|opera|microsoft[. -]?edge|helium|"
    r"yandex-?browser|msedge|iexplore|internet explorer|safari(?=$|\.app)|epiphany|falkon|qutebrowser|konqueror|kfmclient)(?![a-z])", re.I)
# programs that hand something to the person's browser, or look at or use the screen
OPENERS = {"xdg-open", "kde-open", "kde-open5", "kde-open6", "gnome-open", "exo-open", "gvfs-open",
           "sensible-browser", "x-www-browser", "www-browser", "gtk-launch", "kstart", "kstart5",
           "kioclient", "kioclient5", "kioclient6", "dex"}
WATCHERS = {"grim", "spectacle", "scrot", "maim", "gnome-screenshot", "flameshot", "import", "xwd",
            "wf-recorder", "wl-screenrec", "gpu-screen-recorder", "kooha", "xdotool", "ydotool",
            "kdotool", "wtype", "wmctrl"}
KEYRINGS = {"secret-tool", "kwallet-query", "kwalletcli", "seahorse"}
WRAPPERS = {"sudo", "pkexec", "doas", "run0", "su", "env", "nohup", "setsid", "exec", "time",
            "timeout", "nice", "ionice", "command", "bash", "sh", "zsh", "eval", "then", "do",
            "else", "if", "while", "xargs", "dbus-run-session", "systemd-run"}
MINE = ("MCOS AI refused this just now: it's the person's own browser, which no AI may open, look at "
        "or read. ")
USE_OWN = "Use your own browser (browser_open), or give them the link to click."
# what starts by itself later, outside the sandbox: commands can't change it
STARTS = (".config/autostart", ".config/systemd/user", ".local/share/applications",
          ".config/plasma-workspace/env", ".config/environment.d", ".config/fish",
          ".local/share/dbus-1", ".config/mimeapps.list", ".bashrc", ".bash_profile",
          ".bash_login", ".profile", ".zshrc", ".zshenv", ".zprofile", ".xprofile", ".xinitrc")


def _home(*p):
    return os.path.join(os.path.realpath(os.path.expanduser("~")), *p)


def _ls(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _profile(folder):
    """Whether a folder holds a browser's profiles, whatever the browser is called."""
    has = lambda *n: os.path.exists(os.path.join(folder, *n))  # noqa: E731
    return has("profiles.ini") or has("cookies.sqlite") or has("places.sqlite") or \
        (has("Local State") and (has("Default") or has("Profile 1")))


def _program(folder):
    """Whether a browser is installed in this folder (not just an app built like one)."""
    has = lambda *n: os.path.exists(os.path.join(folder, *n))  # noqa: E731
    return has("omni.ja") or (has("chrome_100_percent.pak") and not has("resources", "app.asar")
                              and not has("resources", "app"))


# --- finding them ------------------------------------------------------------------------------------

def app_dirs():
    dirs = [paths.data_home()] + (os.environ.get("XDG_DATA_DIRS") or
                                  "/usr/local/share:/usr/share").split(":")
    dirs += ["/var/lib/flatpak/exports/share", _home(".local/share/flatpak/exports/share"),
             "/var/lib/snapd/desktop"]
    return [os.path.join(d, "applications") for d in dict.fromkeys(dirs)]


def entry(path):
    """A .desktop file's main keys."""
    out = {}
    try:
        with open(path, errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("[") and line != "[Desktop Entry]":
                    break
                k, eq, v = line.partition("=")
                if eq:
                    out.setdefault(k.strip(), v.strip())
    except OSError:
        pass
    return out


def desktop_file(app):
    """The path of an app's .desktop file by its id."""
    app = app.removesuffix(".desktop")
    for d in app_dirs():
        for p in (os.path.join(d, app + ".desktop"),
                  os.path.join(d, app.replace("-", "/", 1) + ".desktop")):
            if os.path.isfile(p):
                return p
    return None


def is_browser(desktop):
    """Whether a .desktop file starts a browser."""
    e = entry(desktop)
    return bool("WebBrowser" in e.get("Categories", "").split(";")
                or re.search(r"x-scheme-handler/https?(;|$)", e.get("MimeType", ""))
                or NAMES.search(os.path.basename(desktop)[:-8])
                or NAMES.search(e.get("Exec", "").split(" %")[0]))


def installed():
    """{.desktop path: name} of the browsers on this computer."""
    if not osdep.LINUX:
        return {p: os.path.splitext(os.path.basename(p))[0] for p in osdep.apps().values() if _named(p)}
    out = {}
    for d in app_dirs():
        for p in glob.glob(os.path.join(glob.escape(d), "**", "*.desktop"), recursive=True):
            if is_browser(p):
                out[p] = entry(p).get("Name") or os.path.basename(p)[:-8]
    return out


def _named(app):
    """Whether an app is a browser, by its name (Windows and Mac)."""
    return bool(NAMES.search(os.path.splitext(os.path.basename(app))[0]))


def names():
    return sorted(set(installed().values()), key=str.lower)


def running():
    """[(program, [arguments])] of the browsers that are open now."""
    if not osdep.LINUX:
        import psutil
        return [(p.info["exe"], p.info["cmdline"] or []) for p in psutil.process_iter(["exe", "cmdline"])
                if p.info["exe"] and _named(p.info["exe"])]
    out = []
    for pid in _ls("/proc"):
        if not pid.isdigit():
            continue
        try:
            exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
            if not (NAMES.search(os.path.basename(exe)) or _program(os.path.dirname(exe))):
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                out.append((exe, f.read().decode("utf-8", "replace").split("\0")))
        except OSError:
            continue                      # it ended, or belongs to someone else
    return out


def _places():
    """Where programs keep their files on Windows and Mac."""
    if osdep.WINDOWS:
        base = _home("AppData")
        return [os.environ.get("LOCALAPPDATA") or os.path.join(base, "Local"),
                os.environ.get("APPDATA") or os.path.join(base, "Roaming"),
                os.path.join(base, "LocalLow")]
    return [_home("Library", *p) for p in (("Application Support",), ("Caches",), ("Containers",),
                                           ("WebKit",), ("HTTPStorages",), ("Saved Application State",))]


def _folders_elsewhere():
    """The same as folders(), for Windows and Mac: a maker's folder with the browser in it."""
    out = {_home("Library", n) for n in ("Safari", "Cookies")} if osdep.MAC else set()
    for base in _places():
        for n in _ls(base):
            p = os.path.join(base, n)
            if n == "MC OS" or not os.path.isdir(p):
                continue
            if NAMES.search(n) or (osdep.MAC and n.startswith("com.apple.Safari")):
                out.add(p)
            for x in _ls(p):
                q = os.path.join(p, x)
                if NAMES.search(x) or (n == "Microsoft" and x.lower().startswith(("edge", "windows\\inetc"))) or \
                        _profile(q) or _profile(os.path.join(q, "User Data")):
                    out.add(q)
            if _profile(p) or _profile(os.path.join(p, "User Data")):
                out.add(p)
    if osdep.WINDOWS:
        out |= {os.path.join(_places()[0], "Microsoft", "Windows", n) for n in ("INetCookies", "INetCache",
                                                                               "History", "WebCache")}
    return {p for p in out if os.path.isdir(p)}


def folders():
    """Where the browsers keep cookies, passwords, history and saved pages."""
    if not osdep.LINUX:
        found = _folders_elsewhere() | _given_folders()
        return {os.path.realpath(p) for p in found} - {_home(), *map(os.path.realpath, _places())}
    out = set()
    for base in (_home(), _home(".config"), _home(".cache"), _home(".local/share"),
                 _home(".local/state"), _home("snap"), _home(".var/app")):
        for n in _ls(base):
            p = os.path.join(base, n)
            if base == _home() and not n.startswith("."):
                if re.match(r"(tor|mullvad)-?browser", n, re.I):
                    out.add(p)
                continue
            if NAMES.search(n):
                out.add(p)
            elif os.path.isdir(p) and p not in (_home(".config"), _home(".cache"),
                                                _home(".local"), _home(".var")):
                inner = [os.path.join(p, x) for x in _ls(p)]
                if base == _home(".var/app"):
                    inner += [os.path.join(p, a, x) for a in ("config", "data", ".")
                              for x in _ls(os.path.join(p, a))]
                out.update(x for x in [p, *inner] if os.path.isdir(x) and _profile(x))
    out |= _given_folders()
    return {os.path.realpath(p) for p in out} - {"/", _home(), _home(".config")}


def _given_folders():
    """The folders that the browsers that are open now were told to use."""
    out = set()
    for _, args in running():
        for i, a in enumerate(args):
            m = re.match(r"--?(?:user-data-dir|profile)(?:=(.+))?$", a)
            p = m and (m.group(1) or (args[i + 1] if i + 1 < len(args) else ""))
            if p and os.path.isabs(p) and os.path.isdir(p):
                out.add(p)
    return out


def programs():
    """(folders, files) the browsers are installed in."""
    dirs, files = set(), set()
    exes = {exe for exe, _ in running()}
    for d in installed():
        cmd = entry(d).get("Exec", "").replace('"', "").split()
        exes.update(filter(None, (shutil.which(c) for c in cmd
                                  if NAMES.search(os.path.basename(c)))))
    for d in (os.environ.get("PATH") or os.defpath).split(":"):
        exes.update(os.path.join(d, n) for n in _ls(d) if NAMES.match(n))
    for exe in exes:
        real = os.path.realpath(exe)
        if _program(os.path.dirname(real)):
            dirs.add(os.path.dirname(real))
        elif os.path.isfile(real) and NAMES.search(os.path.basename(real)):
            files.add(real)
    for base in ("/usr/lib", "/usr/lib64", "/opt", "/opt/google", "/opt/microsoft",
                 "/var/lib/flatpak/app", _home(".local/share/flatpak/app"), "/snap"):
        for n in _ls(base):
            p = os.path.join(base, n)
            if os.path.isdir(p) and (NAMES.search(n) or _program(p)) and \
                    (base not in ("/usr/lib", "/usr/lib64") or _program(p)):
                dirs.add(os.path.realpath(p))
    return dirs, files


# --- what the AI is told no to ---------------------------------------------------------------------------

def private(path, known=None):
    """Whether a (real) path belongs to one of the person's browsers."""
    for f in folders() if known is None else known:
        if path == f or os.path.normcase(path).startswith(os.path.normcase(f) + os.sep):
            return True
    while path and path != os.path.dirname(path):
        if _profile(path):
            return True
        path = os.path.dirname(path)
    return False


def refuse(command):
    """Why a command isn't even tried, or None. The sandbox is what really keeps it out; this
    says so in plain words, and is the only check for sudo commands."""
    if osdep.WINDOWS:
        return _refuse_windows(command)
    home = os.path.expanduser("~")
    plain = command.replace("${HOME}", "~").replace("$HOME", "~").replace(home, "~")
    if any(f.replace(_home(), "~") in plain for f in folders()):
        return MINE + "Its folders are off limits."
    for m in re.finditer(r"(?:~|/)[^\s'\";|&<>]*", plain):
        parts = m.group().split("/")
        if any(p.startswith(".") and NAMES.search(p) or
               a in (".config", ".cache", "share", "app", "snap") and NAMES.search(p)
               for a, p in zip([""] + parts, parts)):
            return MINE + "Its folders are off limits."
    for piece in re.split(r"[;&|\n(){}`]+", command):
        words = [w.strip("'\"") for w in piece.split()]
        while words and (words[0] in WRAPPERS or words[0].startswith("-") or not words[0]
                         or re.match(r"\w+=|\d+[smh]?$", words[0])
                         or os.path.basename(words[0]) in WRAPPERS):
            words.pop(0)
        if not words:
            continue
        prog, rest = os.path.basename(words[0]), words[1:]
        if prog == "gio" and rest[:1] == ["trash"]:
            return "Use move_to_trash for that."
        if prog in OPENERS or (prog == "gio" and rest[:1] in (["open"], ["launch"])):
            return ("Commands can't open windows. Use open_on_screen for files and apps. For "
                    "websites: " + USE_OWN)
        if prog in KEYRINGS:
            return "The person's saved passwords are off limits."
        if prog in WATCHERS:
            return "No AI may look at or control the person's screen."
        if NAMES.match(prog) or (prog in ("flatpak", "snap") and "run" in rest
                                 and any(NAMES.search(w) for w in rest)):
            return MINE + USE_OWN
    return None


# what opens windows or starts something later in a Windows command, or reads the screen or passwords
WINDOWS_OPENS = re.compile(r"(?:^|[\s;|&({'\"/])(?:start-process|start|saps|invoke-item|ii|explorer|rundll32|mshta|"
                           r"hh|control|start-job|psr|snippingtool)(?:\.exe)?(?=$|[\s'\";)])|shell\.application|"
                           r"createobject|-comobject", re.I)
WINDOWS_WATCHES = re.compile(r"copyfromscreen|printwindow|bitblt|sendkeys|sendinput|keybd_event|mouse_event|"
                             r"getasynckeystate|setwindowshookex", re.I)
WINDOWS_SECRETS = re.compile(r"cmdkey|vaultcmd|passwordvault|cryptunprotectdata|protecteddata|mimikatz|"
                             r"get-storedcredential|-encodedcommand|\s-e(?:nc?)?\s+[a-z0-9+/=]{20}|frombase64string",
                             re.I)


def _refuse_windows(command):
    """The same for Windows' commands. There's no sandbox there, so this is stricter, and the person
    has to say yes to every command."""
    plain = re.sub(r"\$\{?env:(\w+)\}?|%(\w+)%", lambda m: os.environ.get(m[1] or m[2], m[0]), command, flags=re.I)
    plain = re.sub(r"\$home\b|(?<![\w])~(?=[\\/])", lambda m: os.path.expanduser("~"), plain, flags=re.I)
    plain = re.sub(r"/+", "/", plain.replace("\\", "/").replace("`", "")).lower()
    if any(osdep.slashes(f).lower() in plain for f in folders()):
        return MINE + "Its folders are off limits."
    if re.search(r"(?:^|[\s;|&({'\"/])(?:chrome|msedge|firefox|brave|opera|vivaldi|iexplore|chromium|librewolf|"
                 r"waterfox|microsoft-edge:|https?://\S+\s*$)(?:\.exe)?(?=$|[\s'\";)/:])", plain) and \
            not re.match(r"\s*(?:sudo\s+)?(?:winget|git|curl|npm|pip|python|py)\b", plain):
        return MINE + USE_OWN
    if re.search(r"/user data(?:/|$|['\"])|/(?:local|locallow|roaming)/(?:google/chrome|mozilla|microsoft/edge|bravesoftware)(?:/|$|['\"\s])",
                 plain):
        return MINE + "Its folders are off limits."
    if WINDOWS_SECRETS.search(plain):
        return "The person's saved passwords are off limits."
    if WINDOWS_WATCHES.search(plain):
        return "No AI may look at or control the person's screen."
    if WINDOWS_OPENS.search(plain):
        return "Commands can't open windows. Use open_on_screen for files and apps. For websites: " + USE_OWN
    return None


def opener(path):
    """(.desktop file that opens this file or folder, None) or (None, why the AI can't)."""
    if re.search(r"\.(x?html?|mhtml|svgz?|url|webloc|desktop)$", path, re.I) and \
            not os.path.isdir(path):
        return None, "That would open in the person's browser. " + USE_OWN
    if not osdep.LINUX:
        app = osdep.opens_with(path)
        if not app:
            return None, ("MCOS AI can't tell which app would open that, so it doesn't. Tell the person "
                          "where the file is.")
        if _named(app):
            return None, "That would open in the person's browser. Tell them where the file is."
        return app, None
    try:
        def ask(*a):
            return subprocess.run(["xdg-mime", "query", *a], capture_output=True, text=True,
                                  timeout=15).stdout.strip()
        kind = "inode/directory" if os.path.isdir(path) else \
            ask("filetype", path).partition(";")[0]
        app = ask("default", kind) if kind else ""
    except (OSError, subprocess.TimeoutExpired):
        app = ""
    desktop = desktop_file(app) if app else None
    if desktop is None:
        return None, ("MCOS AI can't tell which app would open that, so it doesn't. Tell the person "
                      "where the file is.")
    if is_browser(desktop):
        return None, "That would open in the person's browser. Tell them where the file is."
    return desktop, None


# --- the sandbox for commands ------------------------------------------------------------------------------

class NoSandbox(Exception):
    pass


_works = None


def sandbox():
    """The start of the command line that shuts a command off from the browsers and the screen."""
    if osdep.MAC:
        return _sandbox_mac()
    if osdep.WINDOWS:
        raise NoSandbox("Windows has no sandbox that keeps commands away from the person's browsers.")
    global _works
    exe = shutil.which("bwrap")
    if exe and not _works:
        _works = subprocess.run([exe, "--unshare-user", "--dev-bind", "/", "/", "true"],
                                capture_output=True).returncode == 0
    if not exe or not _works:
        raise NoSandbox("Commands can't run on this computer: " + (
            "the system doesn't allow the sandbox (bubblewrap) that keeps the AI away from the "
            "person's browsers" if exe else "the program bubblewrap, which keeps the AI away from "
            "the person's browsers, isn't installed") + ". Tell the person.")
    uid = os.getuid()
    dirs, files = programs()
    dirs |= folders() | {os.path.realpath(paths.root()), f"/run/user/{uid}", "/dev/input"}
    dirs.add(os.path.realpath(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"))
    files |= {"/dev/uinput", "/run/docker.sock"}
    if os.environ.get("XAUTHORITY"):
        files.add(os.path.realpath(os.environ["XAUTHORITY"]))
    files.add(_home(".Xauthority"))
    # terminals and keys that are open to other programs through /tmp
    for n in _ls("/tmp"):
        if re.match(r"\.X11-unix|\.ICE-unix|tmux-|screen|ssh-|dbus-|xauth|\.xauth", n):
            p = "/tmp/" + n
            (dirs if os.path.isdir(p) else files).add(p)
    argv = [exe, "--unshare-user", "--cap-drop", "ALL", "--dev-bind", "/", "/"]
    # a folder on the way to a hidden one is its own mount, so it can't be moved away to get at
    # what's under it the next time
    ways = set()
    for d in [*dirs, *(_home(n) for n in STARTS)]:
        while (d := os.path.dirname(d)).startswith(_home() + "/"):
            ways.add(d)
    for n in STARTS[:3]:
        os.makedirs(_home(n), exist_ok=True)      # else a command could make it itself
    for d in sorted(ways):
        argv += ["--bind-try", d, d]
    for n in STARTS:
        argv += ["--ro-bind-try", _home(n), _home(n)]
    for d in sorted(dirs):
        if os.path.isdir(d) and d not in ("/", "/usr", "/usr/bin", "/usr/lib", "/usr/lib64",
                                          "/tmp", _home()):
            argv += ["--tmpfs", d]
        elif os.path.isfile(d):
            files.add(d)
    for f in sorted(files):
        if os.path.exists(f) and not os.path.isdir(f) and \
                not any(f.startswith(d + "/") for d in dirs):
            argv += ["--ro-bind", "/dev/null", f]
    for k in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DBUS_SESSION_BUS_ADDRESS",
              "XAUTHORITY", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK", "TMUX", "BROWSER"):
        argv += ["--unsetenv", k]
    return argv + ["--"]


# what a Mac's commands could use to open windows, look at the screen or start something later
MAC_PROGRAMS = ("/usr/bin/open", "/usr/bin/osascript", "/usr/bin/osacompile", "/usr/sbin/screencapture",
                "/usr/bin/security", "/bin/launchctl", "/usr/bin/automator", "/usr/bin/shortcuts",
                "/usr/bin/at", "/usr/bin/crontab", "/usr/bin/pbpaste", "/usr/bin/pbcopy")
MAC_STARTS = ("Library/LaunchAgents", "Library/Services", ".zshrc", ".zshenv", ".zprofile", ".zlogin",
              ".bashrc", ".bash_profile", ".bash_login", ".profile", ".config/fish")


def _sandbox_mac():
    """macOS' own sandbox. What the last rule that fits says, counts."""
    def q(p):
        return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'
    hidden = folders() | {os.path.realpath(paths.root()), _home("Library", "Keychains"),
                          _home("Library", "Messages"), _home("Library", "Mail")}
    # (also browsers that aren't there yet, or whose folder is still empty)
    hidden |= {_home("Library", "Safari"), _home("Library", "Cookies")}
    above = set()
    for p in hidden | {_home(p) for p in MAC_STARTS}:
        while (p := os.path.dirname(p)) not in above and p != "/":
            above.add(p)
    apps = set(installed()) | {exe.split(".app/")[0] + ".app" for exe, _ in running() if ".app/" in exe}
    rules = ["(version 1)", "(allow default)",
             "(deny file-read* file-write* " + " ".join(f"(subpath {q(p)})" for p in sorted(hidden)) + ")",
             "(deny file-write* " + " ".join(f"(subpath {q(_home(p))})" for p in MAC_STARTS) + ")",
             # (the rules go by a folder's place: moved together with a folder above it, it would be open)
             "(deny file-write-unlink " + " ".join(f"(literal {q(p)})" for p in sorted(above)) + ")",
             "(deny process-exec* " + " ".join(f"(literal {q(p)})" for p in MAC_PROGRAMS) +
             "".join(f" (subpath {q(p)})" for p in sorted(apps)) + ")",
             # the screen, the clipboard, opening apps, controlling them, and saved passwords
             '(deny mach-lookup (global-name "com.apple.windowserver.active") '
             '(global-name "com.apple.coreservices.launchservicesd") '
             '(global-name "com.apple.pasteboard.1") (global-name "com.apple.SecurityServer") '
             '(global-name "com.apple.coreservices.appleevents") (global-name "com.apple.screencapture.interactive") '
             '(global-name-regex #"^com\\.apple\\.(windowserver|lsd|screencapturekit|replayd))"))',
             "(deny appleevent-send)", "(deny lsopen)", "(deny iokit-open (iokit-user-client-class \"IOHIDParamUserClient\"))"]
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(rules)]
