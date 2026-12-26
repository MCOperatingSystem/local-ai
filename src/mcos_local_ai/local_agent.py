# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding helper on this computer itself (no VM).

Rules (the person's own):
* it may read any file and list any folder without asking;
* every file it wants to write is shown first and needs a yes;
* every command is shown complete and needs a yes; once allowed, that exact command may run
  again for the next 30 minutes without asking.
Commands starting with "sudo " run through pkexec, which asks for the password itself."""

import os
import shlex
import subprocess
import time

from . import agent, osdep

ALLOW_FOR = 30 * 60
MAX_READ = 20000

TOOLS = [
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read any file on this computer (no permission needed).",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List a folder on this computer (no permission needed).",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Create or overwrite a file. The person must approve every write.",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": ("Ask to run one complete bash command (e.g. "
                        "'sudo pacman -U ./mcos-store-0.1.6-1-any.pkg.tar.zst'). The person sees "
                        "the exact command and must approve it; an approved command can be "
                        "run again for 30 minutes without asking."),
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string"}}}}},
]


def system_prompt(folder):
    return f"""You are a coding assistant working directly on the person's own Linux computer.
The current folder is {folder}. You may read any file and list any folder freely, and search
the web (web_search) and read web pages (open_page) for docs and error messages.
You can NOT change anything by yourself: every file you write and every command you run is
shown to the person first and only happens if they say yes. So:
- read and understand first, then propose the smallest change that does the job;
- always give complete, exact commands (full paths, all arguments), one per run_command call;
- explain in one short sentence why you need each command or write;
- if the person says no, don't ask for the same thing again: find another way or ask them.
Commands that start with "sudo " ask the person for their password.
When you're done, tell them in a few simple sentences what changed."""


class LocalAgent(agent.Agent):
    tools = TOOLS

    def __init__(self, model, ctx=16384, folder=None, approve=None, clock=time.monotonic,
                 helper=None):
        self.folder = os.path.abspath(folder or os.path.expanduser("~"))
        self.system = system_prompt(self.folder)
        super().__init__(model, ctx, helper)
        # approve(kind, detail) -> bool, asked on the window's side
        self.approve = approve or (lambda kind, detail: False)
        self.allowed = {}           # command -> time its 30 minutes end
        self.clock = clock

    def _path(self, p):
        return os.path.normpath(os.path.join(self.folder, os.path.expanduser(str(p or "."))))

    def command_allowed(self, command):
        until = self.allowed.get(command)
        return until is not None and self.clock() < until

    def run_tool(self, name, args):
        if name == "read_file":
            p = self._path(args.get("path"))
            try:
                with open(p, errors="replace") as f:
                    text = f.read(MAX_READ + 1)
            except OSError as e:
                return f"can't read {p}: {e.strerror}"
            return text if len(text) <= MAX_READ else text[:MAX_READ] + "\n…(cut)…"
        if name == "list_dir":
            p = self._path(args.get("path"))
            try:
                names = sorted(os.listdir(p))
            except OSError as e:
                return f"can't list {p}: {e.strerror}"
            return "\n".join(n + ("/" if os.path.isdir(os.path.join(p, n)) else "")
                             for n in names[:500])
        if name == "write_file":
            p = self._path(args.get("path"))
            content = str(args.get("content", ""))
            if not self.approve("write", (p, content)):
                return "The person said no to this write. Don't ask for it again."
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write(content)
            except OSError as e:
                return f"writing failed: {e.strerror}"
            return f"saved {p}"
        if name == "run_command":
            command = str(args.get("command", "")).strip()
            if not command:
                return "empty command"
            if not self.command_allowed(command):
                if not self.approve("command", command):
                    return "The person said no to this command. Don't ask for it again."
                self.allowed[command] = self.clock() + ALLOW_FOR
            return run(command, self.folder)
        return f"unknown tool {name}"


def run(command, folder, timeout=600):
    if not osdep.LINUX:
        argv = osdep.shell(command)
    elif command.startswith("sudo "):
        argv = ["pkexec", "/bin/bash", "-c", f"cd {shlex.quote(folder)} && {command[5:]}"]
    else:
        argv = ["/bin/bash", "-c", command]
    try:
        r = subprocess.run(argv, cwd=folder, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"stopped after {timeout} seconds"
    return f"exit code {r.returncode}\n" + agent._clip(r.stdout + r.stderr)
