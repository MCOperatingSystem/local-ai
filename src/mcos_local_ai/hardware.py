# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads what this computer has: graphics memory (VRAM), memory (RAM), processor and disk."""

import glob
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from . import osdep

GB = 1024 ** 3


@dataclass
class Gpu:
    name: str
    vram: int          # bytes
    vendor: str        # nvidia / amd / intel / apple / other
    dedicated: bool    # its own memory (not shared with the processor)


@dataclass
class Specs:
    ram_total: int
    ram_available: int
    cpu_name: str
    cpu_threads: int
    cpu_flags: set = field(default_factory=set)
    gpus: list = field(default_factory=list)
    disk_free: int = 0
    kvm: bool = False

    @property
    def vram(self):
        """Graphics memory llama.cpp can use: the biggest graphics card with its own memory."""
        ded = [g.vram for g in self.gpus if g.dedicated]
        return max(ded) if ded else 0

    @property
    def gpu(self):
        ded = [g for g in self.gpus if g.dedicated]
        return max(ded, key=lambda g: g.vram) if ded else None

    def summary(self):
        lines = [f"Processor: {self.cpu_name} ({self.cpu_threads} threads)",
                 f"Memory (RAM): {self.ram_total / GB:.0f} GB"]
        g = self.gpu
        if g and g.vendor == "apple":
            lines.append(f"Graphics: {g.name}, which can use about {g.vram / GB:.0f} GB of the memory")
        elif g:
            lines.append(f"Graphics: {g.name} with {g.vram / GB:.0f} GB of its own memory (VRAM)")
        elif self.gpus:
            lines.append(f"Graphics: {self.gpus[0].name} (shares the computer's memory, "
                         "so the AI runs on the processor)")
        else:
            lines.append("Graphics: none found that the AI can use (it runs on the processor)")
        lines.append(f"Free disk space: {self.disk_free / GB:.0f} GB")
        return lines


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def meminfo(text=None):
    text = _read("/proc/meminfo") if text is None else text
    vals = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            vals[m.group(1)] = int(m.group(2)) * 1024
    total = vals.get("MemTotal", 0)
    return total, vals.get("MemAvailable", total)


def cpuinfo(text=None):
    text = _read("/proc/cpuinfo") if text is None else text
    name, flags = "", set()
    for line in text.splitlines():
        k, _, v = line.partition(":")
        k = k.strip()
        if k == "model name" and not name:
            name = v.strip()
        elif k == "flags" and not flags:
            flags = set(v.split())
    return re.sub(r"\s+", " ", name) or platform.processor() or "Unknown processor", flags


def nvidia_gpus(run=subprocess.run):
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                  capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_nvidia(out)


def parse_nvidia(out):
    gpus = []
    for line in out.strip().splitlines():
        name, _, mib = line.rpartition(",")
        try:
            gpus.append(Gpu(name.strip(), int(float(mib)) * 1024 * 1024, "nvidia", True))
        except ValueError:
            pass
    return gpus


VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}


def drm_gpus(root="/sys/class/drm"):
    """AMD and Intel cards (and NVIDIA ones when nvidia-smi isn't there) from the kernel."""
    gpus = []
    for card in sorted(glob.glob(os.path.join(root, "card[0-9]*"))):
        if "-" in os.path.basename(card):      # card0-HDMI-A-1 etc. are outputs
            continue
        dev = os.path.join(card, "device")
        vendor = VENDORS.get(_read(os.path.join(dev, "vendor")).strip(), "other")
        vram = _read(os.path.join(dev, "mem_info_vram_total")).strip()
        vram = int(vram) if vram.isdigit() else 0
        # AMD APUs report a small carve-out (e.g. 512 MB) as VRAM: that's not a real card
        dedicated = vram >= 2 * GB
        name = _pci_name(dev) or f"{vendor.upper()} graphics"
        gpus.append(Gpu(name, vram, vendor, dedicated))
    return gpus


def _pci_name(dev):
    slot = os.path.basename(os.path.realpath(dev))
    if shutil.which("lspci") and slot:
        try:
            out = subprocess.run(["lspci", "-s", slot], capture_output=True, text=True,
                                 timeout=5).stdout
            m = re.search(r":\s*(?:VGA compatible controller|3D controller|Display controller):"
                          r"\s*(.+)", out)
            if m:
                return m.group(1).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def detect_local_kvm():
    if not osdep.LINUX:
        return osdep.fast_machines(osdep.tool("qemu-img"))
    return os.access("/dev/kvm", os.R_OK | os.W_OK)


def detect(disk_path=None, local=False):
    """What the computer that runs the models has: this one, or the home server when
    Server Link runs them there (local=True: always this one)."""
    if not local:
        from . import remote
        if remote.active():
            server = remote.specs()
            if server:
                return server
    if osdep.LINUX:
        total, avail = meminfo()
        name, flags = cpuinfo()
        cards = drm_gpus()
    else:
        total, avail = osdep.memory()
        name, flags = osdep.processor() or platform.processor() or "Unknown processor", set()
        # (a processor's own graphics borrows some memory: that's not a real card)
        cards = [Gpu(n, size, vendor, size >= 2 * GB) for n, size, vendor in osdep.graphics()]
    gpus = nvidia_gpus()
    for g in cards:
        if g.vendor == "nvidia" and any(x.vendor == "nvidia" for x in gpus):
            continue
        gpus.append(g)
    path = disk_path or os.path.expanduser("~")
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return Specs(ram_total=total, ram_available=avail, cpu_name=name,
                 cpu_threads=os.cpu_count() or 1, cpu_flags=flags, gpus=gpus,
                 disk_free=shutil.disk_usage(path).free,
                 kvm=detect_local_kvm())
