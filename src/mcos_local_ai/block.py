# SPDX-License-Identifier: GPL-3.0-or-later
"""Local AI doesn't do "AI art". Asking for it uninstalls the app and blocks it from coming back.

Only Local AI's own things are touched: its package (removed by the root helper
mcos-local-ai-block, which also writes the block marker), its background service and, if the
person agrees, its own folder of downloaded models."""

import os
import shutil
import subprocess

from . import config, ollama, osdep, paths, vm

HELPER = os.path.join(paths.LIB, "mcos-local-ai-block")


def blocked():
    return os.path.exists(paths.block_marker())


def data_size():
    total = 0
    for dirpath, _, files in os.walk(paths.root()):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def uninstall(delete_data=True):
    """Returns (ok, message)."""
    if delete_data and ollama.running():
        for name in config.load().get("pulled", []):
            try:
                ollama.delete(name)
            except ollama.OllamaError:
                pass
    try:
        vm.stop()
    except Exception:  # noqa: BLE001 — never stop the uninstall over this
        pass
    if not osdep.LINUX:
        return _uninstall_elsewhere(delete_data)
    subprocess.run(["systemctl", "--user", "stop", "mcos-local-ai-bridge.service"],
                   capture_output=True)
    own = os.path.join(ollama.own_dir(), "bin", "ollama")
    if os.path.exists(own):
        subprocess.run(["pkill", "-f", "^" + own + " serve"], capture_output=True)
    if not os.path.exists(HELPER):
        return False, "Local AI isn't installed as a package here, so there's nothing to remove."
    r = subprocess.run(["pkexec", HELPER], capture_output=True, text=True)
    if r.returncode in (126, 127) and not blocked():
        return False, "Uninstalling was cancelled."
    if delete_data:
        shutil.rmtree(paths.root(), ignore_errors=True)
    return True, "Local AI has been uninstalled and can't be installed on this computer again."


def _uninstall_elsewhere(delete_data):
    """The same on Windows and Mac, where the app is the person's own and needs no password."""
    import psutil
    own = ollama.binary()
    for p in psutil.process_iter(["exe"]):
        # Ollama, and the games' bridge (this program too, but not the window that's open)
        if p.info["exe"] and p.pid != os.getpid() and p.info["exe"] in (own, os.path.realpath(osdep.program()[0])):
            osdep.end(p.pid)
    if not osdep.remove_app():
        return False, "MCOS AI isn't installed as an app here, so there's nothing to remove."
    os.makedirs(paths.BLOCK_DIR, exist_ok=True)
    with open(paths.block_marker(), "w") as f:
        f.write("AI art was asked for\n")
    if delete_data:
        shutil.rmtree(paths.root(), ignore_errors=True)
    return True, "Local AI has been uninstalled and can't be installed on this computer again."
