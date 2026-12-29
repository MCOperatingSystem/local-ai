# SPDX-License-Identifier: GPL-3.0-or-later
"""What's different on Windows and Mac. MCOS AI is made for Linux; everything another system does
in its own way is here, so the other files stay readable. On Linux nothing in here is used."""

import contextlib
import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
LINUX = not WINDOWS and not MAC
GB = 1024 ** 3


def _out(*argv, timeout=15):
    """What a small program prints, or "" when that doesn't work."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def system_name():
    """What the AI is told it runs on."""
    import platform
    return f"macOS {platform.mac_ver()[0]}" if MAC else \
        f"Windows {'11' if sys.getwindowsversion().build >= 22000 else '10'}"


def slashes(path):
    """A path with / between its folders, for the patterns that look for private places."""
    return path.replace("\\", "/") if WINDOWS else path


# How a path in a sentence or command starts, and what's between its folders (for patterns)
PATH_START = r"(?:[~/]|[A-Za-z]:[\\/])" if WINDOWS else r"[~/]"
SEP = r"[\\/]" if WINDOWS else "/"


def whole(path):
    """Whether a path says where it starts: at the top or in the home folder."""
    return re.match(PATH_START + (r"|\\\\" if WINDOWS else ""), path) is not None


def program():
    """How to start MCOS AI itself."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(os.path.dirname(__file__), "..", "mcos-local-ai")]


def module(name):
    """How to start one of MCOS AI's own parts as a program of its own."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "-m", "mcos_local_ai." + name]        # (see packaging/windows/runtime.py)
    return [sys.executable, os.path.join(os.path.dirname(__file__), name + ".py")]


def language():
    """The person's language, like "de_DE", or ""."""
    if MAC:
        return _out("defaults", "read", "-g", "AppleLocale")
    text = ctypes.create_unicode_buffer(85)
    return text.value if ctypes.windll.kernel32.GetUserDefaultLocaleName(text, 85) else ""


@contextlib.contextmanager
def locked(f):
    """Holds a lock file, so that two of MCOS AI's programs don't change the same thing at once."""
    if not WINDOWS:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX)
        yield                            # (closing the file lets go of it)
        return
    import msvcrt
    import time
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.05)
    try:
        yield
    finally:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def notify(title, text):
    """A message from the system, for when no window is open."""
    if MAC:
        _out("osascript", "-e", "on run a", "-e", "display notification (item 2 of a) with title (item 1 of a)",
             "-e", "end run", title, text)
        return
    _out(*POWERSHELL, "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
         "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
         f"$n.Visible = $true; $n.ShowBalloonTip(10000, {_ps(title)}, {_ps(text)}, 'Info'); Start-Sleep 11; $n.Dispose()",
         timeout=40)


# --- processes -----------------------------------------------------------------------------------------

def command_line(pid):
    """A running process's command line, or "" when there's no such process."""
    import psutil
    try:
        return " ".join(psutil.Process(pid).cmdline())
    except (psutil.Error, OSError):
        return ""


def kill(pid):
    import psutil
    try:
        psutil.Process(pid).terminate()
    except (psutil.Error, OSError):
        pass


def _family(pid):
    import psutil
    try:
        first = psutil.Process(pid)
        return [first, *first.children(recursive=True)]
    except (psutil.Error, OSError):
        return []


def used(pid):
    """(processor seconds, bytes) a process and what it started have used, for jobs.follow."""
    import psutil
    seconds = moved = 0
    for p in _family(pid):
        try:
            t = p.cpu_times()
            seconds += t.user + t.system
            if hasattr(p, "io_counters"):          # (macOS doesn't tell)
                io = p.io_counters()
                moved += io.read_bytes + io.write_bytes
        except (psutil.Error, OSError):
            pass
    return seconds, moved


def end(pid):
    """Ends a process and everything it started."""
    import psutil
    family = _family(pid)
    for how in ("terminate", "kill"):
        for p in family:
            try:
                getattr(p, how)()
            except (psutil.Error, OSError):
                pass
        family = psutil.wait_procs(family, timeout=3)[1]
        if not family:
            break


def end_programs(folder):
    """Ends every program that was started from a folder."""
    import psutil
    folder = os.path.normcase(os.path.realpath(folder)) + os.sep
    for p in psutil.process_iter():
        try:
            if os.path.normcase(os.path.realpath(p.exe())).startswith(folder):
                p.kill()
                p.wait(5)
        except (psutil.Error, OSError):
            continue


class _Shared:
    """A command's output file on Windows: the command writes, we read at the same time with a place
    of our own. (Windows gives a program its copy of a file with a shared place in it.)"""

    def __init__(self, path):
        self.path = path
        self._out, self._in = open(path, "wb"), open(path, "rb")
        self.seek, self.read, self.fileno = self._in.seek, self._in.read, self._out.fileno

    def look(self, n, at):
        self._in.seek(at)
        return self._in.read(n)

    def close(self):
        self._out.close()
        self._in.close()
        with contextlib.suppress(OSError):           # (something it left running still writes)
            os.remove(self.path)


@contextlib.contextmanager
def output_file():
    """A file for a command's output that can be read while the command runs."""
    if not WINDOWS:
        with tempfile.TemporaryFile() as f:
            yield f
        return
    fd, path = tempfile.mkstemp(prefix="mcos-ai-")
    os.close(fd)
    f = _Shared(path)
    try:
        yield f
    finally:
        f.close()


def pread(f, n, at):
    return f.look(n, at) if isinstance(f, _Shared) else os.pread(f.fileno(), n, at)


# --- the computer's parts ----------------------------------------------------------------------------------

def memory():
    """(all, free) bytes of memory."""
    import psutil
    m = psutil.virtual_memory()
    return m.total, m.available


def processor():
    if MAC:
        return _out("sysctl", "-n", "machdep.cpu.brand_string")
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return re.sub(r"\s+", " ", winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except OSError:
        return ""


def graphics():
    """[(name, bytes of memory, vendor)] of the graphics cards."""
    if MAC:
        import platform
        if platform.machine() == "arm64":
            # Apple's own chips: the processor's memory is also the graphics card's, and macOS lets
            # it use about two thirds
            return [(processor() or "Apple graphics", memory()[0] * 2 // 3, "apple")]
        return []                    # Ollama only uses the graphics card of Apple's own chips
    import winreg
    out, cards = [], r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        top = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cards)
    except OSError:
        return out
    with top:
        for i in range(winreg.QueryInfoKey(top)[0]):
            try:
                with winreg.OpenKey(top, winreg.EnumKey(top, i)) as k:
                    def value(name, k=k):
                        try:
                            return winreg.QueryValueEx(k, name)[0]
                        except OSError:
                            return None
                    name, ident = value("DriverDesc"), str(value("MatchingDeviceId") or "").lower()
                    size = value("HardwareInformation.qwMemorySize") or value("HardwareInformation.MemorySize")
            except OSError:
                continue
            if isinstance(size, bytes):
                size = int.from_bytes(size[:8], "little")
            m = re.search(r"ven_(\w{4})", ident)
            if name and m:                       # (not the driver of a remote or virtual screen)
                vendor = {"10de": "nvidia", "1002": "amd", "8086": "intel"}.get(m[1], "other")
                out.append((name, int(size or 0), vendor))
    return out


# --- virtual machines ------------------------------------------------------------------------------------------

def _pe_machine(path):
    """Which processor a Windows program is made for."""
    try:
        with open(path, "rb") as f:
            f.seek(0x3C)
            f.seek(struct.unpack("<I", f.read(4))[0] + 4)
            return struct.unpack("<H", f.read(2))[0]
    except (OSError, struct.error):
        return 0


def fast_machines(qemu):
    """Whether virtual machines run at full speed here (Windows Hypervisor Platform, Apple's hvf)."""
    if MAC:
        return _out("sysctl", "-n", "kern.hv_support") == "1"
    import platform
    if platform.machine() == "ARM64" and _pe_machine(qemu or "") != 0xAA64:
        return False                             # QEMU for Intel and AMD can't use it
    try:
        there, size = ctypes.c_int(0), ctypes.c_uint32(0)
        dll = ctypes.WinDLL("WinHvPlatform.dll")
        return dll.WHvGetCapability(0, ctypes.byref(there), 4, ctypes.byref(size)) == 0 and bool(there.value)
    except (OSError, AttributeError):
        return False


def tool(name):
    """Where a program is, also when it's not on the list of places to look (QEMU's installer
    doesn't put it there, and an app on a Mac doesn't get Homebrew's)."""
    if found := shutil.which(name):
        return found
    if WINDOWS:
        places = [os.path.join(os.environ.get(v) or "?", "qemu") for v in ("ProgramFiles", "ProgramW6432",
                                                                           "ProgramFiles(x86)")]
        places.append(os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "OpenSSH"))
        name += ".exe"
    else:
        places = ["/opt/homebrew/bin", "/usr/local/bin"]
    return next((p for p in (os.path.join(d, name) for d in places) if os.path.isfile(p)), None)


def arm_firmware():
    exe = tool("qemu-system-aarch64")
    if not exe:
        return None
    here = os.path.dirname(os.path.realpath(exe))
    return next((p for p in (os.path.join(here, "share", "edk2-aarch64-code.fd"),
                             os.path.join(here, "..", "share", "qemu", "edk2-aarch64-code.fd"))
                 if os.path.isfile(p)), None)


def qemu_installer():
    """The command that installs QEMU, or None when the system has nothing that does it."""
    if WINDOWS:
        exe = shutil.which("winget")
        return exe and [exe, "install", "--id", "SoftwareFreedomConservancy.QEMU", "--exact", "--silent",
                        "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
    import platform
    if platform.machine() != "arm64":
        return None                              # no ready-made QEMU for Intel Macs: Homebrew compiles for hours
    exe = tool("brew")
    return exe and [exe, "install", "qemu"]


def install_qemu():
    """Installs it. None when that worked, else what went wrong."""
    argv = qemu_installer()
    if not argv:
        return "There's nothing on this computer that can install QEMU."
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=3600,
                           stdin=subprocess.DEVNULL, env=dict(os.environ, HOMEBREW_NO_AUTO_UPDATE="1"))
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return None if tool("qemu-img") else (r.stderr or r.stdout).strip()[-500:] or "QEMU's installer failed."


def seed_disc(folder, dest):
    """Makes a small CD (.iso) with a folder's files, with the name a new Linux looks for."""
    import pycdlib
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="cidata")
    for i, name in enumerate(sorted(os.listdir(folder))):
        iso.add_file(os.path.join(folder, name), f"/FILE{i}.;1", rr_name=name, joliet_path="/" + name)
    iso.write(dest)
    iso.close()


# --- files, apps and commands -----------------------------------------------------------------------------------

def trash(path):
    """Moves a file or folder to the trash. Whether that worked."""
    from PyQt6.QtCore import QFile
    return bool(QFile(path).moveToTrash())


STARTS_SOMETHING = re.compile(r"\.(exe|com|bat|cmd|msi|msix|appx\w*|ps1|psm1|vbs?|vbe|jse?|wsf|wsh|hta|lnk|pif|"
                              r"scr|cpl|reg|jar|msc|inf|application|appref-ms|chm|settingcontent-ms|py|pyw|sh|"
                              r"app|command|tool|workflow|action|pkg|mpkg|dmg|terminal|scpt|applescript|"
                              r"mobileconfig|webloc|inetloc|fileloc|iso|img|vhdx?)$", re.I)


def opens_with(path):
    """The program that opens a file: its path or name, or "" when that isn't known."""
    if MAC:
        try:
            from AppKit import NSWorkspace
            from Foundation import NSURL
            url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.fileURLWithPath_(path))
            return str(url.path()) if url else ""
        except ImportError:
            return ""
    if os.path.isdir(path):
        return "explorer.exe"
    size = ctypes.c_uint32(1024)
    text = ctypes.create_unicode_buffer(size.value)
    # 0x1000: tell it when nothing is set, instead of the "how do you want to open this" window
    found = ctypes.windll.shlwapi.AssocQueryStringW(0x1000, 2, os.path.splitext(path)[1] or ".", None, text,
                                                    ctypes.byref(size))
    return text.value if found == 0 else ""


def apps():
    """{name in small letters: what to open} of the installed apps."""
    out = {}
    if MAC:
        for d in ("/System/Applications", "/System/Applications/Utilities", "/Applications",
                  os.path.expanduser("~/Applications")):
            for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
                if n.endswith(".app"):
                    out[n[:-4].lower()] = os.path.join(d, n)
        return out
    for v in ("ProgramData", "APPDATA"):
        top = os.path.join(os.environ.get(v) or "?", "Microsoft", "Windows", "Start Menu", "Programs")
        for folder, _, files in os.walk(top):
            for n in files:
                if n.lower().endswith(".lnk"):
                    out[n[:-4].lower()] = os.path.join(folder, n)
    return out


def open_file(path):
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


POWERSHELL = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"]
UTF8 = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $OutputEncoding=[Text.Encoding]::UTF8; "


def shell(command):
    """The command line for one command of the AI, without administrator rights."""
    if not WINDOWS:
        return ["/bin/bash", "-c", command]
    # (its exit code is that of the last program, like in bash)
    return [*POWERSHELL, UTF8 + command + "\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }"]


@contextlib.contextmanager
def admin_shell(command):
    """The command line that runs one command as the administrator: the system asks for the yes or
    the password itself, in its own window."""
    if MAC:
        inner = "cd ~ && " + command
        yield ["osascript", "-e", "on run a", "-e",
               "do shell script (item 1 of a) with administrator privileges", "-e", "end run",
               f"/bin/bash -c {_quote(inner)} 2>&1"]
        return
    # Windows can't pass on what an administrator's command prints, so that goes through a file
    folder = tempfile.mkdtemp(prefix="mcos-ai-")
    script, text = os.path.join(folder, "command.ps1"), os.path.join(folder, "output.txt")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(UTF8 + "Set-Location $HOME\n& {\n" + command + f"\n}} *>&1 | Out-File -Encoding utf8 {_ps(text)}\n"
                "if ($LASTEXITCODE) { exit $LASTEXITCODE }\n")
    inner = ("-NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + '"' + script + '"')
    try:
        yield [*POWERSHELL, UTF8 + "$ErrorActionPreference='Stop'; try { $p = Start-Process powershell.exe -Verb RunAs "
               f"-WindowStyle Hidden -Wait -PassThru -ArgumentList {_ps(inner)} }} catch {{ "
               "'The person said no, or nobody answered.'; exit 126 }; "
               f"if (Test-Path {_ps(text)}) {{ Get-Content -Raw -Encoding utf8 {_ps(text)} }}; exit $p.ExitCode"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def _ps(s):
    return "'" + s.replace("'", "''") + "'"


# --- the games' bridge, from login on ------------------------------------------------------------------------------

AGENT = "io.github.mcoperatingsystem.mcos-ai.bridge"


def bridge_at_login():
    """Mac: starts the games' bridge now and at every login (Windows' installer does it there)."""
    if not MAC or not getattr(sys, "frozen", False) or not sys.executable.startswith("/Applications/"):
        return
    import plistlib
    path = os.path.expanduser(f"~/Library/LaunchAgents/{AGENT}.plist")
    want = {"Label": AGENT, "ProgramArguments": [sys.executable, "--bridge"], "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False}, "ProcessType": "Background"}
    try:
        with open(path, "rb") as f:
            if plistlib.load(f) == want:
                return
    except (OSError, ValueError):
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump(want, f)
    except OSError:
        return
    _out("launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}")
    _out("launchctl", "bootstrap", f"gui/{os.getuid()}", path)


def remove_app():
    """Uninstalls MCOS AI. Whether there was something to uninstall."""
    if not getattr(sys, "frozen", False):
        return False
    if MAC:
        app = sys.executable.split(".app/")[0] + ".app"
        _out("launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}")
        with contextlib.suppress(OSError):
            os.remove(os.path.expanduser(f"~/Library/LaunchAgents/{AGENT}.plist"))
        return trash(app)
    exe = os.path.join(os.path.dirname(sys.executable), "unins000.exe")
    if not os.path.exists(exe):
        return False
    subprocess.Popen([exe, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"])
    return True
