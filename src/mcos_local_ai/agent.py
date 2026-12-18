# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding helper: the AI plans, runs commands and edits files in its own computer (vm)."""

import json

from . import ollama, vm, web

SYSTEM = f"""You are a coding assistant with your own Arch Linux computer (a virtual machine).
You have full access to it: you are user "{vm.USER}" with passwordless sudo, and your work
folder is {vm.WORK}. Install anything you need with `sudo pacman -S --noconfirm --needed ...`
(run `sudo pacman -Syu --noconfirm` once first if installs fail).
You can search the web (web_search) and read pages (open_page) for docs and error messages.
Use the tools to actually do the work: write the files, run them, read the errors and fix
them until it works. Keep project files inside {vm.WORK}. When you're done, tell the person
in a few simple sentences what you made and how to use it. They can copy your work folder to
their own computer with the "Copy the AI's files here" button."""

TOOLS = [
    {"type": "function", "function": {
        "name": "run_command",
        "description": "Run a bash command in your computer's work folder and get its output.",
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string", "description": "The bash command"}}}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Create or overwrite a file (path relative to the work folder).",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a file (path relative to the work folder).",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string"}}}}},
]

HELPER_TOOL = {"type": "function", "function": {
    "name": "ask_helper",
    "description": ("Give an easy, self-contained job to your small, fast helper model "
                    "(boilerplate, a simple function, a regex, summarising text you paste in, "
                    "renaming, a commit message). It can't see files or run anything: put "
                    "everything it needs in the task. Use it to save time; do hard thinking "
                    "yourself."),
    "parameters": {"type": "object", "required": ["task"], "properties": {
        "task": {"type": "string"}}}}}

HELPER_SYSTEM = ("You are a fast helper for a bigger coding assistant. Do exactly the small "
                 "job you're given and answer with just the result (code or text), no chat.")

MAX_STEPS = 40
MAX_OUTPUT = 6000


def _clip(text):
    if len(text) <= MAX_OUTPUT:
        return text
    half = MAX_OUTPUT // 2
    return text[:half] + "\n…(cut)…\n" + text[-half:]


def run_tool(name, args):
    if name == "run_command":
        code, out = vm.run(str(args.get("command", "")))
        return f"exit code {code}\n{_clip(out)}"
    if name == "write_file":
        code, err = vm.write_file(str(args.get("path", "")), str(args.get("content", "")))
        return "saved" if code == 0 else f"failed: {err}"
    if name == "read_file":
        code, out = vm.run("cat -- " + vm._q(str(args.get("path", ""))))
        return _clip(out)
    return f"unknown tool {name}"


class Agent:
    """The coding helper in its own computer (the VM)."""
    system, tools = SYSTEM, TOOLS
    max_steps = MAX_STEPS

    def __init__(self, model, ctx=16384, helper=None):
        self.model, self.ctx, self.helper = model, ctx, helper
        # every coding helper can search the web and read pages
        self.tools = list(self.tools) + [t for t in web.TOOLS if t not in self.tools]
        if helper:
            self.tools = list(self.tools) + [HELPER_TOOL]
        self.messages = [{"role": "system", "content": self.system}]

    def ask_helper(self, task):
        chat = getattr(self, "_chat", None) or ollama.chat
        msg = chat(self.helper, [{"role": "system", "content": HELPER_SYSTEM},
                                 {"role": "user", "content": str(task)}], ctx=8192)
        return _clip(msg.get("content") or "(no answer)")

    def run_tool(self, name, args):
        return run_tool(name, args)

    def tool(self, name, args):
        if name == "ask_helper" and self.helper:
            return self.ask_helper(args.get("task", ""))
        if name in web.NAMES:
            return web.run(name, args)
        return self.run_tool(name, args)

    def ask(self, text, event=lambda kind, data: None, cancelled=lambda: False,
            chat=ollama.chat):
        """Works on the request; event("tool", "$ command") / ("output", text) /
        ("text", final answer) tell the window what's happening."""
        self._chat = chat
        self.messages.append({"role": "user", "content": text})
        for _ in range(self.max_steps):
            if cancelled():
                return
            msg = chat(self.model, self.messages, tools=self.tools, ctx=self.ctx)
            calls = msg.get("tool_calls") or []
            self.messages.append({k: v for k, v in msg.items()
                                  if k in ("role", "content", "tool_calls")} | {"role": "assistant"})
            if msg.get("content") and calls:
                event("note", msg["content"])
            if not calls:
                event("text", msg.get("content") or "(no answer)")
                return
            for c in calls:
                fn = c.get("function") or {}
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if name == "run_command":
                    event("tool", "$ " + str(args.get("command", "")))
                elif name == "ask_helper":
                    event("tool", "helper model: " + str(args.get("task", ""))[:120])
                elif name == "web_search":
                    event("tool", "🔎 " + str(args.get("query", "")))
                elif name == "open_page":
                    event("tool", "🌐 " + str(args.get("url", "")))
                elif name in ("write_file", "read_file"):
                    event("tool", f"{name.replace('_', ' ')}: {args.get('path', '')}")
                result = self.tool(name, args)
                event("output", result)
                self.messages.append({"role": "tool", "tool_name": name, "content": result})
        event("text", "I stopped after many steps. Tell me how to continue.")
