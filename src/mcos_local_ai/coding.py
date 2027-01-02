# SPDX-License-Identifier: GPL-3.0-or-later
"""What makes the assistant good at programming. When a chat is about code it gets rules for that, an
own AI gets a bigger memory and only the tools that help, changes to files also work when the AI
quotes a line a bit wrong, long build output keeps its errors, and it isn't done while the last
build failed."""

import copy
import difflib
import os
import re

from . import catalog, fit, localai, osdep, picker, ratings, remote, vm

ABOUT = re.compile(
    r"(?<!zip )(?<!area )(?<!dress )(?<!qr )\b(source ?code|code(?! (?:word|name|of ))|coding|codebase|"
    r"program(?:ming)|compil\w+|debug\w*|github|gitlab|git|repo(?:sitory)?|pull request|unit tests?|"
    r"python|java|javascript|typescript|kotlin|rust|golang|c\+\+|c#|html|css|sql|bash|gradle|cmake|makefile|"
    r"npm|cargo|pip|stack ?trace|traceback|segfault|syntax error)(?!\w)"
    r"|\b(?:make|write|build|create|fix|change|add|finish|port)\b.{0,50}"
    r"\b(app|game|program|software|mod|plugin|website|web ?page|bot|script|server|library|extension|emulator)s?\b",
    re.I | re.S)
FILES = re.compile(r"\.(py|js|mjs|ts|tsx|jsx|java|kt|kts|c|h|cc|cpp|hpp|cs|rs|go|rb|php|lua|sh|swift|gradle|toml|"
                   r"html|css|sql|gd|glsl)$|(?:^|/)(?:(?:GNU)?Makefile|CMakeLists\.txt|meson\.build|PKGBUILD)$", re.I)
BUILDS = ("safe_computer", "build_project", "machine_command", "run_command", "make_package")
TOOLS = ("safe_computer", "safe_computer_put", "safe_read", "safe_write", "safe_edit", "machine_command", "build_project", "make_package",
         "github_clone", "github_pull_request")
GITHUB = r"git|\bpr\b|pull|issue|merg|review|comment|releas|repo|check|\bci\b|branch|draft|label"
# An own AI's memory is small, and the description of every tool takes a part of it. These stay out of a
# chat about code, unless the newest message sounds like one of them.
ASIDE = {"country_facts": r"countr|capital|population", "wikipedia": r"wiki|who (is|was)|history",
         "mcos_store_apps": r"store|install", "mcos_store_install": r"store|install",
         "modrinth_search": r"modrinth|minecraft|\bmods?\b|modpack", "modrinth_project": r"modrinth|minecraft|\bmods?\b|modpack",
         "update_computer": r"updat|upgrad", "make_document": r"docx?\b|word|pdf|excel|xlsx|slides|pptx|document",
         "deep_research": r"research", "schedule_task": r"schedul|every|remind|daily|weekly|tomorrow|later",
         "scheduled_tasks": r"schedul|remind|tasks?\b", "save_skill": r"skill|always|from now on",
         "github_act": GITHUB, "github_search": GITHUB}
STEPS = 250                   # building something takes more steps than a question
OUTPUT = 12000                # what an own AI gets of a command's output when its memory is bigger
BIGGER = (65536, 49152, 32768, 24576)
NUDGES = 4
# they want something done about a GitHub link, not only to know something
WORK = re.compile(r"\b(fix|work on|solve|resolve|implement|repair|change|add|finish|do (this|it)|look after)\b", re.I)


def about(messages):
    """Whether a chat is about code: they said so lately, or the AI is at it already."""
    asked = [m for m in messages if m["role"] == "user"][-3:]
    return any(ABOUT.search((m.get("text") or "")[:6000]) or any(FILES.search(f.get("name") or "")
                                                                for f in m.get("files") or [])
               for m in asked) or any(c["name"] in TOOLS for m in messages for c in m.get("calls") or [])


def fewer(tools, messages):
    """The tools an own AI gets in a chat about code."""
    new = next((m.get("text") or "" for m in reversed(messages) if m["role"] == "user"), "")
    return [t for t in tools if t["name"] not in ASIDE or re.search(ASIDE[t["name"]], new, re.I)]


# (left to themselves small AIs pack a folder with tar and call it a package)
PACK = (f"{'A .deb' if vm.ARM else 'An Arch package (.pkg.tar.zst)'} is made with make_package from the project's folder. Don't write one by hand, and never use tar for it.")


def rules(safe):
    """What the AI is told on top in a chat about code."""
    where = f"""
- Build and run things in your safe computer. It has compilers for C and C++, Python, Node.js, git, cmake \
and ripgrep; install others with `{vm.INSTALL} ...`. Make files there with safe_write and change them with \
safe_edit, never with echo or cat. A project that's on the person's computer goes in with safe_computer_put, \
and what's finished comes out with safe_computer_copy. {PACK} The safe computer and the person's computer don't see \
each other's files: what you made with a safe_ tool is only there for safe_ tools.""" if safe else ""
    return f"""

This chat is about programming. Work like a careful programmer:{where}
- Look before you change: list the files, search with rg, read what matters. Follow how the project does things.
- Small steps: change something, build it, run it. Write whole working files, never "the rest stays the same".
- When a build fails, read the first error, look at that place in the file, fix the cause, and build again. \
If the same fix failed twice, do something different: read more of the code, or search the web for the error.
- Don't guess how a library works: look at its files or its documentation on the web.
- It's done when it builds without errors and you ran it or its tests and saw the right result. Never say that \
something works when you didn't see it work.
- In a game or a program with a window, put the rules (moving, jumping, hitting, points) in a class without a window, \
with one function for one step. Test them with a small program that plays a few hundred steps.
- Don't stop to ask what you can find out or decide yourself."""


def memory(model, ctx):
    """How much of a chat an own AI should remember for programming: as much as fits on the computer it
    runs on without making it much slower."""
    try:
        entry = ratings._entry(model, catalog.load(refresh=False))
        if not entry or not ctx:
            return ctx
        specs = copy.copy(ratings.specs())
        if not remote.active():
            specs.ram_total -= 4 * localai.hardware.GB       # the safe computer runs beside it
        size = catalog.estimated_size(entry)
        now = fit._check(entry, size, specs, ctx)
        for more in BIGGER:
            f = fit._check(entry, size, specs, more)
            if more > ctx and now.ok and f.ok and f.speed >= 0.75 * now.speed and (
                    f.where == "gpu" or more <= 32768):
                return more
    except (OSError, ValueError, AttributeError):
        pass
    return ctx


def better(model, find=picker.recommend):
    """(specs, picker.Choice) of an AI that's clearly better at code than this one and runs well where the
    own AIs run, or None."""
    models = catalog.load(refresh=False)
    entry, specs = ratings._entry(model, models), ratings.specs()
    if not entry:
        return None                   # one they picked themselves: they'll know why
    good, _ = find(models, specs, "coding", "smart", localai.CTX, want=1)
    if good and good[0].model["id"] != entry["id"] and \
            good[0].model["uses"]["coding"] >= entry["uses"].get("coding", 0) + 8:
        return specs, good[0]
    return None


# --- changing a part of a file -------------------------------------------------------------------------

def replace(text, old, new):
    """The text with old replaced by new. old may have other spaces at the ends of its lines or another
    indentation, as long as it fits only one place. ValueError tells the AI what's wrong."""
    n = text.count(old) if old else 0
    if n == 1:
        return text.replace(old, new)
    if n > 1:
        raise ValueError(f"the old text is in the file {n} times. Take more lines around it, so that it's there only once" + _which(text, old))
    have, want = text.split("\n"), old.strip("\n").split("\n")
    bare = [line.strip() for line in want]
    if any(bare):
        at = [i for i in range(len(have) - len(want) + 1)
              if [line.strip() for line in have[i:i + len(want)]] == bare]
        if len(at) == 1:
            i = at[0]
            k = next(k for k, line in enumerate(bare) if line)
            put = _indented(new.strip("\n"), _indent(want[k]), _indent(have[i + k]))
            end = "\r" if have[i].endswith("\r") else ""
            lines = [line.rstrip("\r") + end for line in put.split("\n")] if new.strip("\n") else []
            return "\n".join(have[:i] + lines + have[i + len(want):])
        if len(at) > 1:
            raise ValueError(f"the old text is in the file {len(at)} times. Take more lines around it")
    raise ValueError("the old text isn't in the file, so nothing was changed." + _near(have, bare))


def _indent(line):
    return line[:len(line) - len(line.lstrip())]


def _indented(text, was, now):
    if was == now:
        return text
    out = []
    for line in text.split("\n"):
        out.append(now + line[len(was):] if line.strip() and line.startswith(was) else line)
    return "\n".join(out)


def _which(text, old, most=4):
    """For each place of a text that's there more than once: the lines that are only there. Small AIs otherwise send
    the same again."""
    out, at = [], text.find(old)
    while at >= 0 and len(out) < most:
        start, end = text.rfind("\n", 0, at) + 1, at + len(old)
        while start > 0 and (text.count(text[start:end]) > 1 or not text[start:at].strip()):
            start = text.rfind("\n", 0, start - 1) + 1
        if text.count(text[start:end]) == 1 and end - start < 600:
            out.append(f"\nFor the one in line {text.count(chr(10), 0, at) + 1}, old is:\n{text[start:end].rstrip(chr(10))}")
        at = text.find(old, at + len(old))
    return "." + "".join(out) if out else ""


def _near(have, bare):
    first = max(bare, key=len, default="")
    hit = difflib.get_close_matches(first, [line.strip() for line in have], 1, 0.6) if first else []
    if not hit:
        return " Read the file again"
    i = next(i for i, line in enumerate(have) if line.strip() == hit[0])
    a = max(0, i - 3)
    return " This is what it has there:\n" + "\n".join(f"{n}: {line}" for n, line in enumerate(have[a:i + 5], a + 1))


# --- what a build says -----------------------------------------------------------------------------------

WRONG = re.compile(r"\berror\b|\bfailed\b|\bfatal\b|exception|undefined reference|traceback|panicked|cannot find", re.I)


def clip(text, most):
    """The start and end of a long output, and the errors in between: builds bury them."""
    if len(text) <= most:
        return text
    a, b = most // 4, most // 2
    seen, used = [], 0
    for line in text[a:-b].split("\n"):
        line = line.strip()[:300]
        if WRONG.search(line) and line not in seen:
            used += len(line) + 1
            if used > most - a - b:
                break
            seen.append(line)
    between = "\n…(cut; errors in the part that was cut:)\n" + "\n".join(seen) + "\n…\n" if seen else "\n…(cut)…\n"
    return text[:a] + between + text[-b:]


# --- not stopping halfway --------------------------------------------------------------------------------

LATER = re.compile(r"\b(i'll|i will|i'm going to|let me|let's|next,? i|now i)\b(?:[^.!?\n]|\.(?=\S)){0,200}[.:…]?\s*$", re.I)
ELSEWHERE = ("(This ran in the home folder on the person's computer. If you meant your work in the safe computer, use "
             "safe_computer: neither one sees the other's files.)")
INSTEAD = "(This ran in the safe computer, because {} is there. It doesn't see the person's files.)"
INSTALL = re.compile(r"\b(sudo|pkexec|doas|run0)\b.*\b(pacman\s+-S|(apt|apt-get|dnf|yum|zypper|snap|flatpak)\s+(-\S+\s+)*install|make install)", re.S)


def both(command, home, work, exists=os.path.exists):
    """A folder of the person's in a command that also uses the safe computer's work folder, or None. No command can see both."""
    if not re.search(re.escape(work) + r"(?![\w.-])", command):
        return None
    for m in re.finditer(r"(?<![\w/.~])(?:~|" + re.escape(home) + ")" + osdep.SEP + r"[^\s\"'`;|&)<>]+", command):
        p = m[0]
        if not p.startswith(work) and (not p.startswith("~") or exists(os.path.join(home, re.split(osdep.SEP, p[2:])[0]))):
            return p
    return None


def in_machine(messages):
    """Whether the AI used one of its machines with a screen in this answer."""
    at = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    return any(c["name"].startswith("machine_") for m in messages[at:] for c in m.get("calls") or [])


def in_safe(messages):
    """Whether the AI works in its safe computer."""
    return any(c["name"].startswith("safe_") for m in messages for c in m.get("calls") or [])


LOSSY = ("(Note from MCOS AI: where it says [lossy-conversions], the fraction is cut off every time, because the variable is an int or a long. "
         "In a game that makes things stop or never come down, like a speed that gets += 0.6 and stays 0. Make the variable a double.)")
# a program somebody looks at and plays or works with
WINDOW = re.compile(r"\b(javax\.swing|java\.awt|javafx|lwjgl|libgdx|badlogic|pygame|tkinter|PyQt\d|PySide\d|raylib|SDL2?|SFML|arcade|pyglet|macroquad|ebiten|love\.graphics)\b")
TRIED = re.compile(r"xdotool|pytest|unittest|[a-z]Tests?\b|\bTest\w+|\btest_\w+|\w_test\b|\b(?:make|npm|mvn|gradlew?|cargo|go|dotnet)\s(?:[^\n]*\s)?test\b")
NO_TRY = re.compile(r"\s*(?:sudo\s+)?(?:javac|cat|ls|rm|mkdir|cp|mv|echo|cd|rg|grep|find|test|sed|head|tail|git|\[)\s")


# what a command says -> what helps
HINTS = ((re.compile(r"HeadlessException|No X11 DISPLAY|cannot open display|could not connect to display|no display name", re.I),
          "the safe computer has no screen. Start programs with a window with: timeout 10 xvfb-run -a …"),
         (re.compile(r"ERROR: (?:Integrity checks|A failure occurred in (?:build|package)|install file|.* is not available|Missing)|PKGBUILD (?:does not exist|contains)"),
          "make_package makes the finished Arch package from the project's folder, without a PKGBUILD."))
OWN_PKGBUILD = ("\n(Note from MCOS AI: for a finished package you don't need a PKGBUILD. Build the program, then call make_package with "
                "the project's folder. Go on with this file only if the person asked for a PKGBUILD.)")
NOBODY = ("**MCOS AI:** nobody has tried out what this program does yet, only that it builds. It may not work right.")


def hints(out):
    return "".join(f"\n(Note from MCOS AI: {text})" for what, text in HINTS if what.search(out))


def untried(messages):
    """Whether it made a program with a window in this answer and never tried what the program does: that it builds and
    starts says nothing about its rules. (A coder handed over a game whose first jump never ended.)"""
    done = {m["id"]: not m.get("error") for m in messages if m["role"] == "tool"}
    at = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    window = tried = False
    for c in (c for m in messages[at:] for c in m.get("calls") or [] if done.get(c["id"])):
        if c["name"] in ("safe_write", "write_file") and FILES.search(str(c["args"].get("path") or "")):
            if WINDOW.search(str(c["args"].get("content") or "")):
                window, tried = True, False           # written anew: what was tried is gone
        elif c["name"] in BUILDS:
            tried = tried or any(TRIED.search(part) and not NO_TRY.match(part) for part in re.split(r"&&|\|\||[;|\n]", str(c["args"].get("command") or "")))
        elif c["name"] == "machine_use":
            tried = True
    return window and not tried


def unbuilt(messages):
    """Whether it changed a program after it last built or ran something, in this answer."""
    done = {m["id"]: not m.get("error") for m in messages if m["role"] == "tool"}
    for m in reversed(messages):
        if m["role"] == "user":
            return False
        for c in reversed(m.get("calls") or []):
            if c["name"] in BUILDS and done.get(c["id"]):
                return False
            if c["name"] in ("safe_write", "safe_edit", "write_file", "edit_file") and done.get(c["id"]) and \
                    FILES.search(str(c["args"].get("path") or "")):
                return True
    return False


SEND = re.compile(r"github_pull_request with folder .*? and .*?(?=\. That commits)")       # (github_tools.copy_ahead)


CLONED = re.compile(r"Copied ([\w.-]+/[\w.-]+)(?:, pull request \d+,)? to (.+?)(?: in your safe computer|\. Commit)")
ON_GITHUB = re.compile(r"\b(github|git ?hub|repo|repos|repository|pull request|push)\b", re.I)


def clones(messages):
    """{repository: folder} of what github_clone copied in this chat, the newest place of each."""
    return {m[1]: m[2] for x in messages if x["role"] == "tool" and x.get("name") == "github_clone" and not x.get("error")
            for m in [CLONED.match(x.get("text") or "")] if m}


def unsent(messages, at):
    """Work in a copy of a repository that never left this computer, although the person spoke of GitHub."""
    have = clones(messages)
    if not have or not any(ON_GITHUB.search(m.get("text") or "") for m in messages if m["role"] == "user"):
        return None
    work, names = False, {c["id"]: c["name"] for m in messages[at:] for c in m.get("calls") or []}
    for m in messages[at:]:
        if m["role"] == "tool" and not m.get("error"):
            name = names.get(m["id"])
            if name == "github_pull_request":
                work = False
            elif name in ("safe_edit", "safe_write", "write_file", "edit_file") or name == "team_wait" and ": done. " in (m.get("text") or ""):
                work = True
    return f"Call github_pull_request with folder {list(have.values())[-1]} and a title. That commits and sends it" if work else None


def owes(messages):
    """What still has to be sent to GitHub, when they asked for work there. None when it's sent, or they didn't."""
    at = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    new = messages[at] if messages else {}
    if not (send := SEND.search(new.get("note") or "")):
        return unsent(messages, at)
    sent = {c["id"] for m in messages[at:] for c in m.get("calls") or [] if c["name"] == "github_pull_request"}
    if any(m["role"] == "tool" and m["id"] in sent and not m.get("error") for m in messages[at:]):
        return None
    changed = any(m["role"] == "tool" and m.get("name") in ("safe_edit", "safe_write") and not m.get("error") for m in messages[at:])
    return ("Change the files in the copy with safe_edit, then call " if not changed else
            "You changed files already. Check them once more, then call ") + send[0]


def did(messages):
    """What an AI's steps show, when it doesn't say it itself."""
    names = {c["id"]: c for m in messages for c in m.get("calls") or []}
    done = [(names[m["id"]], m) for m in messages if m["role"] == "tool" and m["id"] in names]
    wrote = list(dict.fromkeys(str(c["args"].get("path")) for c, m in done if c["name"] in (
        "safe_write", "safe_edit", "write_file", "edit_file") and not m.get("error")))
    last = next(((c, m) for c, m in reversed(done) if c["name"] in BUILDS), None)
    return (f"Files it changed: {', '.join(wrote[-15:]) or 'none'}." + (
        f" Its last command {'failed' if last[1].get('error') else 'ran'}: {str(last[0]['args'].get('command') or last[0]['args'].get('path') or '')[:300]}\n"
        f"{last[1]['text'][-500:]}" if last else ""))


FIXED = re.compile(r"\b(fixed|corrected|repaired|changed|replaced|added)\b", re.I)
CHANGES = re.compile(r"\b(sed|patch|tee|perl|python3?|git|mv|cp)\b|>")


def only_says(messages):
    """Whether it says it changed something in this answer, although no tool did."""
    at = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    calls = [c for m in messages[at:] for c in m.get("calls") or []]
    return bool(FIXED.search(messages[-1].get("text") or "")) and any(c["name"] == "safe_computer_put" for c in calls) and not any(
        c["name"] in ("safe_write", "safe_edit", "write_file", "edit_file") or
        c["name"] in BUILDS and CHANGES.search(re.sub(r"\bcp -\w+ \S+ \S+", "", str(c["args"].get("command")))) for c in calls)


def unreadable(messages):
    """What to tell an own AI whose tool call got lost."""
    said = (messages[-1].get("text") or "").strip()
    return ("(Note from MCOS AI: " + (f"after this you wrote a tool call:\n{said[-600:]}\nBut it" if said else "you wrote a tool call, but it") +
            " couldn't be read, so nothing was done. Do it again now, and keep it short: change a part of a file instead of writing all of it. Use only the tools you have, with exactly their names, "
            "and write valid JSON: in a text, a new line is \\n and a quotation mark is \\\".)")


PATH = re.compile(r"(?<![\w/.:])" + osdep.PATH_START + r"[^\s\"'`,;:!?*)]+")
PUT = re.compile(r"\b(copied|saved|created|written|placed|put)\b", re.I)


WANTED = re.compile(r"\b(?:copy|save|put|write|export)\b[^.\n]*?\b(?:to|in|into|as|at)\s+[`\"']?$", re.I)


def not_there(messages):
    """A place where the person wanted something, or where it says it put something, although nothing is there."""
    said = messages[-1].get("text") or ""
    asked = next((m.get("text") or "" for m in reversed(messages) if m["role"] == "user"), "")
    for m in PATH.finditer(asked):
        p = m[0].rstrip("./")
        if osdep.slashes(p).count("/") > 1 and not os.path.exists(os.path.expanduser(p)) and (
                WANTED.search(asked[:m.start()]) or p in said and PUT.search(said)):
            return p
    return None


BLOCK = re.compile(r"```(\w*)[^\n]*\n(.*?)(?:```|\Z)", re.S)
SHELL = ("bash", "sh", "shell", "console", "zsh")


def written(said, messages):
    """What to tell a small AI that writes its change or command into its message, instead of calling a tool with it."""
    blocks = [(kind.lower(), text.strip("\n")) for kind, text in BLOCK.findall(said) if text.strip()]
    code = [text for kind, text in blocks if kind and kind not in SHELL]
    paths = [str(c["args"].get("path") or "") for m in messages for c in m.get("calls") or [] if c["name"] in ("safe_edit", "safe_read", "safe_write")]
    if code and paths and in_safe(messages):
        path = next((p for p in reversed(paths) if FILES.search(p)), paths[-1])
        return (f"code in a message changes no file. Call safe_edit now, for example with path {path}, old: the lines as they are in the file now, "
                f"new: the right lines. You wrote:\n{code[-1][:600]}\n")
    if blocks and in_safe(messages):
        return f"a command in a message isn't run. Call safe_computer now, with command: {blocks[-1][1][:400]}\n"
    return None


MAKE = re.compile(r"\b(make|create|write|build|develop)\b", re.I)
CANT = re.compile(r"\b(?:I|we) (?:can(?:no|')?t|can’t|am (?:not able|unable)|'?m (?:not able|unable)|won't be able)\b|\b(?:not possible|impossible) (?:for me )?to\b", re.I)


def gave_up(messages):
    """What to tell an own AI that says it can't make a program and never tried. (A small one wrote a page about why a
    game can't be made, with everything there that it takes.)"""
    at = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    if any(m.get("calls") for m in messages[at:]) or not MAKE.search(messages[at].get("text") or "") or \
            not CANT.search(messages[-1].get("text") or ""):
        return None
    return ("(Note from MCOS AI: you didn't try. You can do this: you have a safe computer with compilers and the internet, where you may "
            "install anything. Begin with a simple version of what the person asked for: write the first file with safe_write now, then compile and run it. "
            "Don't ask them for something else instead.)")


def unfinished(messages):
    """What to tell an own AI that ended its answer too early, or None. Small ones say what they'd do next
    instead of doing it, or give up at the first failed build."""
    said = (messages[-1].get("text") or "").strip()
    if said.endswith("?"):
        return None
    if owed := owes(messages):
        return (f"(Note from MCOS AI: nothing was sent to GitHub yet, so this isn't done. {owed}. If it really can't be done, "
                "ask the person one question that ends with a question mark.)")
    if not said:
        return ("(Note from MCOS AI: you stopped without saying anything. If something the person asked for isn't done yet, do "
                "it now with your tools. When it's all done, say what you did.)")
    if LATER.search(said[-300:]):
        if do := written(said, messages):
            return f"(Note from MCOS AI: {do} Answer only with the tool call.)"
        return ("(Note from MCOS AI: you only said what you'd do, but didn't do it:\n" + said[-600:] +
                "\nDo it now: answer with the tool call, without announcing it again.)")
    last = next((m for m in reversed(messages[:-1]) if m["role"] in ("tool", "user")), {})
    if last.get("role") == "tool" and last.get("error") and last.get("name") in BUILDS:
        return ("(Note from MCOS AI: the last command failed, so this isn't done. Find the cause and fix it "
                "with your tools. If it really can't be done here, say plainly what doesn't work and why.)")
    if only_says(messages):
        return ("(Note from MCOS AI: you say something was changed, but none of your tools changed a file. Change it now with "
                "safe_edit, run it, and copy it again if the person wanted a copy.)")
    if p := not_there(messages):
        return (f"(Note from MCOS AI: there's nothing at {p}. Do it now with your tools. What's in the safe computer gets there with "
                f"safe_computer_copy, folder {p}.)")
    if unbuilt(messages[:-1]):
        return ("(Note from MCOS AI: you changed the program after you last ran it. Build and run it now with your "
                "tools, and look at what it really prints. Then answer.)")
    if untried(messages[:-1]):
        return ("(Note from MCOS AI: this isn't done, and don't describe it again. You only know that it builds, not that it does the right thing. "
                "Answer only with a tool call: safe_write, for a small test program with Test in its name that works without a window and plays the program step by step, a few hundred steps: what does each key do, does a jump come "
                "down again, does a collision end the game, does a new round start fresh? Let it stop with an error when something is "
                "wrong. Then run it, fix what it finds in the program, and make the finished files again when something changed.)")
    return None
