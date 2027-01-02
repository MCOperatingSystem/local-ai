# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding AI's own computer: an Arch Linux virtual machine (QEMU). On an ARM computer
it's Debian, because Arch Linux has no ready-made ARM system.

The AI gets full (root) access inside it and nothing outside it: no shared folders, and its
network goes through passt with --no-map-gw, so it can reach the internet (to install
things) but not this computer's own services. Without passt it gets no network at all; on
Windows and Mac, which don't have passt, vm_network.py brings it the internet.
Files only come out when the person presses "Copy the AI's files here".
"""

import contextlib
import fnmatch
import hashlib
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
import urllib.request

from . import jobs, osdep, paths, vm_network

ARM = platform.machine().lower() in ("aarch64", "arm64")
if ARM:
    IMAGE = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-arm64.qcow2"
    SUMS = "https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS"
    HASH = "sha512"
    SYSTEM = "Debian"
    QEMU = "qemu-system-aarch64"
    REFRESH = "sudo apt-get update -qq"
    INSTALL = "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y"
    GITHUB_CLI = "gh"
    BUILD_TOOLS = ("build-essential git cmake ninja-build gdb python3-pip python3-venv nodejs npm ripgrep "
                   "zip unzip wget xvfb libxtst6 libxi6 libxrender1 xdotool fontconfig fonts-dejavu-core")
else:
    IMAGE = "https://geo.mirror.pkgbuild.com/images/latest/Arch-Linux-x86_64-cloudimg.qcow2"
    SUMS = IMAGE + ".SHA256"
    HASH = "sha256"
    SYSTEM = "Arch Linux"
    QEMU = "qemu-system-x86_64"
    REFRESH = "sudo pacman -Syu --noconfirm"
    INSTALL = "sudo pacman -S --noconfirm --needed"
    GITHUB_CLI = "github-cli"
    BUILD_TOOLS = "base-devel git cmake ninja gdb python python-pip nodejs npm ripgrep zip unzip wget xorg-server-xvfb libxtst libxi libxrender xdotool fontconfig ttf-dejavu"
# The start-up program (UEFI) an ARM virtual machine needs: Fedora and Arch, then Debian
ARM_FIRMWARE = ("/usr/share/edk2/aarch64/QEMU_EFI.fd", "/usr/share/qemu-efi-aarch64/QEMU_EFI.fd")
DISK_SIZE = "30G"
USER = "ai"
WORK = "/home/ai/work"
DNS = "169.254.1.1"      # where the VM asks for names (passt answers, see start())


class VmError(Exception):
    pass


class VmHangs(VmError):
    """It was started, but nobody can log in."""


# What the AI's computer needs here, by the system's package manager
PACKAGES = {
    "pacman": "pacman -S --noconfirm --needed " + (
        "qemu-system-aarch64 qemu-img edk2-aarch64" if ARM else "qemu-base") + " passt libisoburn openssh",
    "apt-get": "apt-get install -y " + ("qemu-system-arm qemu-efi-aarch64" if ARM else "qemu-system-x86")
               + " qemu-utils passt xorriso openssh-client",
    "dnf": "dnf install -y " + ("qemu-system-aarch64 edk2-aarch64" if ARM else "qemu-system-x86")
           + " qemu-img passt xorriso openssh-clients",
}


def possible():
    """Whether this computer can have one: what's missing can be installed (install_command, install_tools)."""
    return not missing_tools() or (install_command() is not None if osdep.LINUX else installable())


def install_command():
    return next((c for exe, c in PACKAGES.items() if shutil.which(exe)), None)


def missing_tools():
    """Programs the AI's computer needs that aren't installed (package names)."""
    if not osdep.LINUX:
        missing = [t for t in (QEMU, "qemu-img", "ssh", "ssh-keygen") if not osdep.tool(t)]
        return missing or ([] if not ARM or arm_firmware() else ["edk2-aarch64"])
    need = {QEMU: QEMU if ARM else "qemu", "qemu-img": "qemu-img", "ssh": "openssh",
            "ssh-keygen": "openssh", "xorriso": "xorriso"}
    missing = {pkg for exe, pkg in need.items() if not shutil.which(exe)}
    if ARM and not arm_firmware():
        missing.add("edk2-aarch64 (Debian: qemu-efi-aarch64)")
    return sorted(missing)


def installable():
    """Whether MCOS AI can get what's missing by itself (install_tools)."""
    return not osdep.LINUX and bool(osdep.qemu_installer()) and bool(osdep.tool("ssh"))


def install_tools(progress=lambda s: None):
    progress("Installing QEMU, which runs the AI's computer…")
    if why := osdep.install_qemu():
        raise VmError("QEMU couldn't be installed: " + why)


def arm_firmware():
    if not osdep.LINUX:
        return osdep.arm_firmware()
    return next((f for f in ARM_FIRMWARE if os.path.exists(f)), None)


def kvm():
    """Whether the AI's computer runs at full speed (Linux calls that KVM)."""
    if not osdep.LINUX:
        return osdep.fast_machines(osdep.tool(QEMU))
    return os.access("/dev/kvm", os.R_OK | os.W_OK)


def d(*p):
    return os.path.join(paths.vm(), *p)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def download_image(progress=lambda s: None):
    os.makedirs(paths.vm(), exist_ok=True)
    base = d("base.qcow2")
    if os.path.exists(base):
        return base
    tmp = base + ".part"
    req = urllib.request.Request(IMAGE, headers={"User-Agent": "mcos-local-ai"})
    h = hashlib.new(HASH)
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if total and time.time() - last > 0.5:
                last = time.time()
                progress(f"Downloading the AI's computer ({SYSTEM})… {done * 100 // total}%")
    try:
        with urllib.request.urlopen(SUMS, timeout=30) as r:
            sums = [line.split() for line in r.read().decode().splitlines() if line.strip()]
        name = os.path.basename(IMAGE)
        want = sums[0][0] if len(sums) == 1 else next((s[0] for s in sums if s[-1] == name), None)
        if want != h.hexdigest():
            os.remove(tmp)
            raise VmError("The download of the AI's computer was damaged. Try again.")
    except OSError:
        pass  # no checksum reachable: the download itself came over HTTPS
    os.replace(tmp, base)
    return base


# (time-wait-sync: without a network of its own it would wait for a time server forever, and the
# last part of the first start, runcmd, waits for that)
USER_DATA = """#cloud-config
hostname: ai-computer
users:
  - name: {user}
    gecos: AI
    shell: /bin/bash
    sudo: ALL=(ALL) NOPASSWD:ALL
    lock_passwd: true
    ssh_authorized_keys:
      - {key}
ssh_pwauth: false
bootcmd:
  - mkdir -p /etc/systemd/resolved.conf.d
  - printf '[Resolve]\\nFallbackDNS={dns}\\n' > /etc/systemd/resolved.conf.d/local-ai.conf
  - systemctl try-restart systemd-resolved || true
  - systemctl mask --now --no-block systemd-time-wait-sync.service || true
runcmd:
  - [mkdir, -p, {work}]
  - [chown, "{user}:{user}", {work}]
"""


def create(progress=lambda s: None):
    """Makes the AI's computer (once): its disk, its login key and its first-boot setup."""
    if missing_tools():
        raise VmError("Missing programs: " + ", ".join(missing_tools()))
    base = download_image(progress)
    if os.path.exists(d("disk.qcow2")):
        return
    progress("Setting up the AI's computer…")
    key = d("key")
    if not os.path.exists(key):
        subprocess.run([osdep.tool("ssh-keygen"), "-q", "-t", "ed25519", "-N", "", "-C", "local-ai",
                        "-f", key], check=True)
    seed = d("seed")
    os.makedirs(seed, exist_ok=True)
    with open(key + ".pub") as f:
        pub = f.read().strip()
    with open(os.path.join(seed, "user-data"), "w", newline="\n") as f:
        f.write(USER_DATA.format(user=USER, key=pub, work=WORK, dns=DNS))
        if not osdep.LINUX:
            f.write(vm_network.SETUP)
    with open(os.path.join(seed, "meta-data"), "w", newline="\n") as f:
        f.write("instance-id: local-ai-1\nlocal-hostname: ai-computer\n")
    if osdep.LINUX:
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-o", d("seed.iso"), "-V", "cidata",
                        "-J", "-R", seed], check=True, capture_output=True)
    else:
        osdep.seed_disc(seed, d("seed.iso"))
    subprocess.run([osdep.tool("qemu-img"), "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base,
                    d("disk.qcow2.new"), DISK_SIZE], check=True)
    os.replace(d("disk.qcow2.new"), d("disk.qcow2"))


def reset():
    """Throws the AI's computer away (the next start makes a fresh one)."""
    stop()
    for name in ("disk.qcow2", "seed.iso"):
        try:
            os.remove(d(name))
        except FileNotFoundError:
            pass


def set_aside():
    """Its disk is broken: the next start makes a fresh one. The old one is kept, once."""
    stop()
    for pid in filter(None, (_pid("qemu.pid"),)):
        os.kill(pid, signal.SIGKILL)
    if os.path.exists(d("disk.qcow2")):
        os.replace(d("disk.qcow2"), d("disk-old.qcow2"))


def _pid(name):
    try:
        with open(d(name)) as f:
            pid = int(f.read().strip())
        if not osdep.LINUX:
            return pid if name.split(".")[0] in osdep.command_line(pid) else None
        os.kill(pid, 0)
        # after a restart of this computer the number may belong to another program
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return pid if name.split(".")[0].encode() in f.read() else None
    except (OSError, ValueError):
        return None


def running():
    return _pid("qemu.pid") is not None


def port():
    try:
        with open(d("ssh-port")) as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def network_mode():
    return "internet" if not osdep.LINUX or shutil.which("passt") else "none"


def _screen_link():
    """Whether the running one has a control link (older versions started it without). On Windows and
    Mac that's a port, because Windows' Python has no such files and a Mac's name gets too long."""
    return os.path.exists(d("qmp.socket" if osdep.LINUX else "qmp-port"))


def start(memory_mb=4096, cpus=2, progress=lambda s: None):
    if running() and ready():
        if _screen_link():
            return
        stop()      # started by an older version without a screen link: restart once
    elif running():
        # still starting, or so busy that it doesn't answer. A second one can't use its disk
        try:
            return wait_ready(120 if kvm() else 1200, progress)
        except VmError:
            progress("The AI's computer hangs. Restarting it…")
            stop()
    create(progress)
    progress("Starting the AI's computer…")
    p = _free_port()
    with open(d("ssh-port"), "w") as f:
        f.write(str(p))
    if osdep.LINUX and network_mode() == "internet":
        sock = d("passt.socket")
        if os.path.exists(sock):
            os.remove(sock)
        # --no-map-gw: the VM can't reach this computer's own services through the gateway
        # --dns-forward: most systems look names up through a service of their own (127.0.0.53),
        # which the VM can't reach either, so passt hands its questions on
        subprocess.run(["passt", "--no-map-gw", "--dns-forward", DNS, "-q", "-s", sock, "-P", d("passt.pid"),
                        "-t", f"127.0.0.1/{p}:22", "-u", "none", "-1"], check=True,
                       capture_output=True)
        for _ in range(50):
            if os.path.exists(sock):
                break
            time.sleep(0.1)
        net = ["-netdev", f"stream,id=n0,server=off,addr.type=unix,addr.path={sock}"]
    else:
        # restrict=on: no network at all, only our port into the VM's SSH
        net = ["-netdev", f"user,id=n0,restrict=on,hostfwd=tcp:127.0.0.1:{p}-:22"]
    if os.path.exists(d("qmp.socket")):
        os.remove(d("qmp.socket"))
    fast = ["-enable-kvm"] if osdep.LINUX else ["-accel", "hvf"] if osdep.MAC else \
        ["-accel", "whpx,kernel-irqchip=off", "-accel", "tcg"]
    fast += ["-cpu", "host"] if not osdep.WINDOWS else []
    accel = fast if kvm() else ["-accel", "tcg"]
    if ARM:
        accel = ["-machine", "virt,gic-version=max", "-bios", arm_firmware() or "", *accel]
        if not kvm():
            # "max" also imitates pointer signing, which makes everything several times slower
            accel += ["-cpu", "cortex-a72"]
        screen = ["-device", "virtio-gpu-pci", "-device", "qemu-xhci", "-device", "usb-kbd"]
    else:
        screen = ["-vga", "std", "-device", "qemu-xhci"]
    link, back = f"unix:{d('qmp.socket')}", ["-daemonize"]
    if not osdep.LINUX:
        q, back = _free_port(), []
        link = f"tcp:127.0.0.1:{q}"
        with open(d("qmp-port"), "w") as f:
            f.write(str(q))
    cmd = [QEMU if osdep.LINUX else osdep.tool(QEMU), *accel, "-m", str(memory_mb), "-smp", str(cpus),
           "-name", "Local AI computer", "-display", "none", *back,
           "-pidfile", d("qemu.pid"), "-serial", f"file:{d('console.log')}",
           "-drive", f"file={d('disk.qcow2')},if=virtio,format=qcow2",
           "-drive", f"file={d('seed.iso')},if=virtio,format=raw,media=cdrom,readonly=on",
           *net, "-device", "virtio-net-pci,netdev=n0",
           "-device", "virtio-rng-pci",
           # its screen and a mouse that goes exactly where it's told (for "use a computer")
           *screen, "-device", "usb-tablet",
           "-qmp", f"{link},server=on,wait=off"]
    why = _launch(cmd)
    if why is not None:
        raise VmError("The AI's computer didn't start: " + (why.strip() or "unknown"))
    wait_ready(600 if kvm() else 1200, progress)


def _launch(cmd):
    """Starts QEMU in the background. None when it runs, else what it says is wrong."""
    if osdep.LINUX:
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.stderr if r.returncode else None
    # (elsewhere it can't go into the background by itself)
    with contextlib.suppress(FileNotFoundError):
        os.remove(d("qemu.pid"))
    with open(d("qemu.log"), "wb") as log:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(150):
        if p.poll() is not None or os.path.exists(d("qemu.pid")):
            break
        time.sleep(0.1)
    time.sleep(1)
    if p.poll() is None:
        return None
    with open(d("qemu.log"), errors="replace") as f:
        return f.read()[-1000:]


def login_time():
    """Seconds one login may take. Without KVM the computer is imitated, and logging in is slow."""
    return 5 if kvm() else 60


def ssh_cmd(*extra):
    # (-F: the person's own settings for ssh aren't meant for this one)
    return ["ssh" if osdep.LINUX else osdep.tool("ssh"), "-F", os.devnull, "-i", d("key"), "-p", str(port()),
            "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={os.devnull}", "-o", "LogLevel=ERROR",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=8",
            "-o", f"ConnectTimeout={login_time()}", "-o", "BatchMode=yes", *extra, f"{USER}@127.0.0.1"]


def ready():
    if not port():
        return False
    try:
        return subprocess.run(ssh_cmd() + ["test -d " + WORK], capture_output=True,
                              timeout=login_time() + 10).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def wait_ready(timeout, progress=lambda s: None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not running():
            raise VmHangs("The AI's computer stopped while starting. See " + d("console.log"))
        if ready():
            if not osdep.LINUX:
                vm_network.ensure(ssh_cmd)
            return
        progress(f"Starting the AI's computer… ({int(time.time() - t0)} s)")
        time.sleep(3)
    raise VmHangs("The AI's computer took too long to start.")


# Runs a command as a session of its own. Its output goes through a file, so that something it
# leaves running in the background (a server to try out) doesn't keep us waiting.
JOB = """. /etc/profile >/dev/null 2>&1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH" PIP_BREAK_SYSTEM_PACKAGES=1 DEBIAN_FRONTEND=noninteractive
{java}cd {work} 2>/dev/null
L=$(mktemp -p /var/tmp) || exit 1
setsid bash -c {command} </dev/null >"$L" 2>&1 &
P=$!
echo "mcos-job $P" >&2
tail -n +1 -s 0.2 -f --pid=$P "$L" &
T=$!
wait $P; C=$?
wait $T
rm -f "$L"
exit $C"""


# javac says nothing when "speed += 0.6" loses its fraction in an int: a game's jump never ended that way. Only
# newer ones know the option, and older ones fail with it.
LOSSY = """J=$(readlink -f "$(command -v javac)") && grep -qE '^JAVA_VERSION="(2[1-9]|[3-9][0-9])' "${J%/bin/javac}/release" 2>/dev/null &&
  export JDK_JAVAC_OPTIONS=-Xlint:lossy-conversions
"""


def _quick(script, most=15):
    """The output of a small helper script, or None when the computer doesn't answer."""
    try:
        r = subprocess.run(ssh_cmd() + [script], capture_output=True, text=True, errors="replace",
                           timeout=login_time() + most, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None
    return r.stdout if r.returncode != 255 else None


def _used(first):
    """What a command in the AI's computer has used so far (see jobs.follow)."""
    text = first and _quick("cat /proc/[0-9]*/stat 2>/dev/null; echo; cat /proc/net/dev")
    if not text:
        return None
    net = sum(int(n) for n in re.findall(r"^\s*(?!lo:)\S+:\s*(\d+)", text, re.M))
    return sum(jobs.tree(text, first).values()) / 100, net


def _end(first):
    """Ends a command with everything it started. Left alone it would go on in there, and the next
    build would wait for its lock."""
    text = first and _quick("cat /proc/[0-9]*/stat 2>/dev/null")
    if not text:
        return
    pids = " ".join(str(p) for p in jobs.tree(text, first))
    if pids:
        _quick(f"sudo kill -TERM {pids}; for i in 1 2 3 4 5 6; do sleep 0.5; "
               f"sudo kill -0 {pids} || break; done; sudo kill -KILL {pids}; "
               "pgrep -x pacman || sudo rm -f /var/lib/pacman/db.lck")


def run(command, timeout=300, quiet=None, cancelled=lambda: False, tell=lambda text: None,
        stopped=lambda reason: None):
    """Runs a shell command in the AI's computer (in its work folder). Returns (code, output).
    tell(text) gets the output while it runs. quiet: seconds without any sign of life after which
    it's ended. stopped(reason): it was ended, see jobs.follow."""
    script = JOB.format(work=WORK, command=_q(command), java=LOSSY if re.search(r"(?<![\w/])javac\b", command) and "jvm" not in command else "")
    if not osdep.LINUX:
        vm_network.ensure(ssh_cmd)
    quiet = quiet or timeout + 1
    with osdep.output_file() as out, osdep.output_file() as err:
        p = subprocess.Popen(ssh_cmd() + [script], stdout=out, stderr=err, stdin=subprocess.DEVNULL)

        def first():
            m = re.search(rb"mcos-job (\d+)", osdep.pread(err, 65536, 0))
            return int(m[1]) if m else None
        reason = jobs.follow(p, out, lambda: _used(first()), cancelled, tell, timeout, quiet)
        if reason:
            _end(first())
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            stopped(reason)
        text = jobs.ends(out)
        if p.returncode == 255 and not reason:
            err.seek(0)
            text += re.sub(r"mcos-job \d+\n", "", err.read().decode("utf-8", "replace"))
    if reason:
        return 124, text + (jobs.why(reason, timeout, quiet) if reason != "cancelled" else "")
    return p.returncode, text


# The compilers are there from the start: small AIs often don't get any further than installing them.
# (Not the kernel: the running one would lose its drivers. The keys have to be new, or nothing installs.)
PREPARE = ("""set -e
sudo cloud-init status --wait >/dev/null 2>&1 || true
""" + (f"""sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq {BUILD_TOOLS}
""" if ARM else f"""sudo systemctl start pacman-init >/dev/null 2>&1 || true
pgrep -x pacman >/dev/null || sudo rm -f /var/lib/pacman/db.lck
sudo pacman -Sy --noconfirm --needed archlinux-keyring
sudo pacman -Su --noconfirm --needed --ignore linux {BUILD_TOOLS}
""") + "sudo touch /var/lib/mcos-tools-3")


def prepare(cancelled=lambda: False, tell=lambda text: None):
    """Installs what programs are built with, once. None when it's all there, else why not."""
    if _quick("test -e /var/lib/mcos-tools-3 && echo yes") == "yes\n":
        return None
    code, out = run(PREPARE, jobs.LIMIT, jobs.QUIET, cancelled, tell)
    return None if code == 0 else out[-600:].strip() or "no answer"


def inside(path):
    """A path in the AI's computer, as its tools need it."""
    path = str(path).strip() or "."
    return "/home/ai" + path[1:] if path == "~" or path.startswith("~/") else path


def read_file(path, most=2_000_000):
    r = subprocess.run(ssh_cmd() + [f"cd {WORK} && head -c {most} -- {_q(inside(path))}"],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=55 + login_time())
    if r.returncode:
        raise VmError(r.stderr.decode("utf-8", "replace").strip() or "it can't be read")
    if b"\0" in r.stdout[:8000]:
        raise VmError("this isn't a text file")
    return r.stdout.decode("utf-8", "replace")


# Whether a file that was just written can be read by its own language
CHECKS = {
    ".py": "python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' {}",
    ".json": "python3 -m json.tool {} /dev/null", ".sh": "bash -n {}", ".js": "node --check {}",
    ".mjs": "node --check {}", ".cjs": "node --check {}",
}


def mistakes(path):
    """What's wrong with the way a file is written, or ""."""
    check = CHECKS.get(os.path.splitext(path)[1].lower())
    if not check:
        return ""
    check = check.replace("{}", _q(inside(path)))
    out = _quick(f"cd {WORK}; command -v {check.split()[0]} >/dev/null || exit 0; "
                 f"timeout 10 {check} 2>&1 >/dev/null || true")
    return "\n".join((out or "").strip().splitlines()[-6:])[:1500]


def exists(path):
    return _quick(f"cd {WORK} && test -e {_q(inside(path))} && echo yes") == "yes\n"


MADE = ("node_modules", "__pycache__", ".gradle", ".venv", "venv")


def copy_in(path, skip=MADE, into="."):
    """Copies a file or folder of this computer into the work folder (or a folder in it), without what a build makes again."""
    if not osdep.LINUX:
        return _copy_in(path, skip, f"tar -C {_q(f'{WORK}/{into}')} -xf - --no-same-owner")
    ssh = " ".join(_q(a) for a in ssh_cmd())
    r = subprocess.run(["bash", "-c", "set -o pipefail; tar " + " ".join(f"--exclude={s}" for s in skip)
                        + f" -C {_q(os.path.dirname(path))} -cf - -- {_q(os.path.basename(path))} | "
                        f"{ssh} {_q(f'tar -C {WORK}/{into} -xf - --no-same-owner')}"],
                       capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise VmError("Copying failed: " + r.stderr.strip()[-500:])


def _copy_in(path, skip, command):
    """(Windows and Mac: a tar program can't be counted on there.)"""
    def one(m):
        if any(fnmatch.fnmatchcase(part, s) for part in m.name.split("/")[1:] or [m.name] for s in skip):
            return None
        m.uid = m.gid = 1000
        m.uname = m.gname = ""
        if osdep.WINDOWS and m.isfile():
            m.mode = 0o755               # Windows doesn't know which files are programs
        return m
    with subprocess.Popen(ssh_cmd() + [command], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE) as p:
        ends = threading.Timer(1800, p.kill)
        ends.start()
        why = None
        try:
            with tarfile.open(fileobj=p.stdin, mode="w|", format=tarfile.GNU_FORMAT) as t:
                t.add(path, os.path.basename(path), filter=one)
            p.stdin.close()
        except (tarfile.TarError, OSError) as e:
            why = e
            with contextlib.suppress(OSError):
                p.stdin.close()
        said = p.stderr.read().decode("utf-8", "replace").strip()
        code = p.wait()
        ends.cancel()
    if code or why:
        raise VmError("Copying failed: " + (said[-500:] or str(why or code)))


def write_file(path, content):
    path = inside(path)
    r = subprocess.run(ssh_cmd() + [f"cd {WORK} && mkdir -p \"$(dirname -- {_q(path)})\" && "
                                    f"cat > {_q(path)}"],
                       input=content.encode(), capture_output=True, timeout=55 + login_time())
    return r.returncode, r.stderr.decode("utf-8", "replace")


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def copy_out(dest, path=".", skip=()):
    """Copies the AI's work folder, or a file or folder in it, to the folder dest on this computer."""
    path = inside(path)
    if path != ".":
        kind = _quick(f"cd {WORK}; test -d {_q(path)} && echo folder || {{ test -e {_q(path)} && echo file; }}")
        if not (kind or "").strip():
            raise VmError(f"There's no {path} in the safe computer.")
        source, what = (path, ".") if kind.strip() == "folder" else (os.path.dirname(path) or ".",
                                                                      os.path.basename(path))
    else:
        source, what = WORK, "."
    os.makedirs(dest, exist_ok=True)
    pack = f"cd {WORK} && tar {' '.join('--exclude=' + _q(s) for s in skip)} -C {_q(source)} -cf - -- {_q(what)}"
    if not osdep.LINUX:
        return _copy_out(dest, pack)
    ssh = " ".join(_q(a) for a in ssh_cmd()[:-1])
    r = subprocess.run(["bash", "-c", f"set -o pipefail; {ssh} {USER}@127.0.0.1 {_q(pack)} | "
                        f"tar -C {_q(dest)} -xf - --no-same-owner"],
                       capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise VmError("Copying failed: " + r.stderr.strip())


def _copy_out(dest, pack):
    with subprocess.Popen(ssh_cmd() + [pack], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            with tarfile.open(fileobj=p.stdout, mode="r|") as t:
                t.extractall(dest, filter="data")
        except (tarfile.TarError, OSError) as e:
            p.kill()
            raise VmError(f"Copying failed: {e}") from e
        p.stdout.read()


def terminal_command():
    """A terminal window logged into the AI's computer (for curious people)."""
    ssh = ssh_cmd()
    for term, args in (("konsole", ["-e"]), ("gnome-terminal", ["--"]), ("kgx", ["--"]),
                       ("xfce4-terminal", ["-x"]), ("alacritty", ["-e"]), ("kitty", []),
                       ("xterm", ["-e"])):
        if shutil.which(term):
            return [term, *args, *ssh]
    return None


def stop():
    if not osdep.LINUX:
        vm_network.stop()
    if port() and running():
        try:
            subprocess.run(ssh_cmd() + ["sudo poweroff"], capture_output=True, timeout=15 + login_time())
        except subprocess.TimeoutExpired:
            pass
        for _ in range(40 if kvm() else 240):
            if not running():
                break
            time.sleep(0.5)
    for name in ("qemu.pid", "passt.pid"):
        pid = _pid(name)
        if pid and not osdep.LINUX:
            osdep.kill(pid)
        elif pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
