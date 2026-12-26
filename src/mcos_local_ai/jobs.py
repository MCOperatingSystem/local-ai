# SPDX-License-Identifier: GPL-3.0-or-later
"""Commands that take a while, like building a program: what they print is passed on while they run,
and one that stops moving is ended instead of being waited for.

Moving means printing something, or its processes using the processor or reading and writing. A
build that prints nothing for half an hour but computes is fine; one that waits for an answer nobody
can type isn't. Works on this computer and in the safe computer (vm.py), where /proc is read the
same way over SSH."""

import os
import re
import time

from . import osdep

QUIET = 5 * 60          # nothing moved for this long: it's stuck
LIMIT = 30 * 60         # how long a command may take when the AI doesn't say
LONGEST = 4 * 60 * 60   # and when it does
LOOK = 20               # seconds between two looks at the processes
WORK = 3.0              # seconds of processor time in QUIET that count as moving
BYTES = 5_000_000       # the same for what was read, written or downloaded
TICKS = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def limit(minutes):
    """Seconds for the "minutes" an AI gave (or didn't, or as nonsense)."""
    try:
        m = float(minutes)
    except (TypeError, ValueError):
        return LIMIT
    return int(min(LONGEST, max(60, m * 60))) if m > 0 else LIMIT


def plain(seconds):
    m = round(seconds / 60)
    return f"{int(seconds)} seconds" if seconds < 90 else \
        f"{m} minutes" if m < 120 else f"{m / 60:.1f} hours".replace(".0 ", " ")


def tree(stats, first):
    """{process: ticks used} of a process, its session and everything below, from the texts of
    /proc/*/stat."""
    procs = {}
    for m in re.finditer(r"^(\d+) \(.*\) \S (\d+) \d+ (\d+) (.*)$", stats, re.M):
        rest = m[4].split()
        # own time, and that of its children that have ended
        procs[int(m[1])] = (int(m[2]), int(m[3]), sum(int(x) for x in rest[7:11]))
    ours = {p for p, (_, sess, _) in procs.items() if p == first or sess == first}
    more = True
    while more:
        new = {p for p, (parent, _, _) in procs.items() if parent in ours} - ours
        ours |= new
        more = bool(new)
    return {p: procs[p][2] for p in ours}


def here(first):
    """(processor seconds, bytes) a process on this computer and what it started have used."""
    if not osdep.LINUX:
        return osdep.used(first)
    stats = []
    for n in os.listdir("/proc"):
        if n.isdigit():
            try:
                with open(f"/proc/{n}/stat", errors="replace") as f:
                    stats.append(f.read().strip())
            except OSError:
                pass
    used, moved = tree("\n".join(stats), first), 0
    for p in used:
        try:
            with open(f"/proc/{p}/io") as f:
                moved += sum(int(x) for x in re.findall(r"^[rw]char: (\d+)", f.read(), re.M))
        except OSError:
            pass                      # an administrator's process
    return sum(used.values()) / TICKS, moved


class Live:
    """Passes on what a command prints, a few times a second."""

    def __init__(self, out, tell):
        self.out, self.tell, self.at, self.rest = out, tell, 0, b""

    def look(self):
        """Whether there was something new."""
        new = osdep.pread(self.out, 1 << 20, self.at)
        if not new:
            return False
        self.at += len(new)
        # not half a letter: the rest comes with the next piece
        text, cut = self.rest + new, 0
        while cut < 3 and cut < len(text) and text[-1 - cut] & 0xC0 == 0x80:
            cut += 1
        if cut < len(text) and text[-1 - cut] >= 0xC0:
            cut += 1
        else:
            cut = 0
        self.rest = text[len(text) - cut:]
        self.tell(text[:len(text) - cut].decode("utf-8", "replace").replace("\r\n", "\n"))
        return True


def ends(out, part=200_000):
    """The text in a command's output file; only its start and end when it's huge."""
    n = out.seek(0, os.SEEK_END)
    out.seek(0)
    text = out.read(part)
    if n > 2 * part:
        out.seek(-part, os.SEEK_END)
        text += b"\n...\n"
    return (text + out.read()).decode("utf-8", "replace")


def follow(p, out, used, cancelled=lambda: False, tell=lambda text: None, most=LIMIT, quiet=None):
    """Waits for a command whose output goes to the file out. None when it ended by itself, else
    why it has to be stopped: "cancelled", "stuck" or "long". used(): (processor seconds, bytes) so
    far, or None when that can't be seen now."""
    quiet = quiet or QUIET
    live = Live(out, tell)
    start = moved = looked = time.monotonic()
    base, told = None, 0.0
    while True:
        ended = p.poll() is not None
        now = time.monotonic()
        if now - told >= 0.3 or ended:
            told = now
            if live.look():
                moved, base = now, None
        if ended:
            while live.look():
                pass
            return None
        if cancelled():
            return "cancelled"
        if now - start > most:
            return "long"
        if now - max(moved, looked) >= min(LOOK, quiet / 4):
            looked = now
            see = used()
            if see is not None:
                if base is None:
                    base = see
                elif see[0] - base[0] >= WORK * quiet / QUIET or see[1] - base[1] >= BYTES:
                    moved, base = now, see
        if now - moved > quiet:
            return "stuck"
        time.sleep(0.05)


def why(reason, most, quiet=None):
    """What the AI is told about a command that was stopped."""
    quiet = quiet or QUIET
    if reason == "stuck":
        return (f"\n(Stopped: for {plain(quiet)} it printed nothing and did nothing. It was probably "
                "waiting for an answer nobody can type, for something that never came, or it's a "
                "program that keeps running, like a server. Don't run the same command again. Use "
                "options like -y or --no-daemon, start a server with & behind it, and tell the person "
                "if you can't solve it.)")
    return (f"\n(Stopped after {plain(most)}, it wasn't finished. If it was really getting on, run it "
            "again with a bigger number for minutes: most builds carry on where they were. If it "
            "was repeating itself, don't.)")


def note(reason, most, quiet=None):
    """The same for the person."""
    quiet = quiet or QUIET
    return (f"Nothing moved for {plain(quiet)}, so MCOS AI stopped this step." if reason == "stuck" else
            f"This step wasn't done after {plain(most)}, so MCOS AI stopped it.")
