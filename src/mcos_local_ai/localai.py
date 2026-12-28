# SPDX-License-Identifier: GPL-3.0-or-later
"""Setting up an AI on this computer (or the home PC): finds the best model it runs well and
downloads it, without questions. It gets two: a quick one and the smartest one that runs well."""

import re

from . import catalog, config, connections, fit, hardware, ollama, paths, picker, ratings, remote

CTX = 16384
MORE = 32768                  # how much of a chat it remembers when the graphics card has room for it


def find(use="chat", ctx=CTX, prefer="smart", talk=False):
    """(specs, models that run well with the best first, models that don't). talk: only those for
    talking with, unless none of them runs well."""
    specs = hardware.detect(paths.root())
    models = catalog.load()
    if not models:
        raise RuntimeError("Couldn't load the list of AI models. Check the internet.")
    good, bad = [], []
    if talk:
        good, _ = picker.recommend(_talkers(models), specs, use, prefer, ctx)
    if not good:
        good, bad = picker.recommend(models, specs, use, prefer, ctx)
    if not good and not bad:
        raise RuntimeError("Couldn't reach Hugging Face, where the AI models are. Check the "
                           "internet.")
    return specs, good, bad


def _talkers(models):
    return [m for m in models if connections.talks(m["id"])]


def pair(ctx=CTX):
    """(specs, [(choice, "fast" or "smart")]): the two to download, the quick one first so the
    person can start sooner. Only one when no other is quicker, or the disk is too full."""
    specs, good, _ = find(ctx=ctx, talk=True)
    if not good:
        return specs, []
    smart = good[0]
    models = catalog.load(refresh=False)
    if connections.talks(smart.model["id"]):
        models = _talkers(models)
    fast, _ = picker.recommend(models, specs, "chat", "fast", ctx, want=3)
    quick = next((c for c in fast if c.model["id"] != smart.model["id"]
                  and c.fit.speed > smart.fit.speed * 1.2), None)
    if quick and quick.size + smart.size + 5 * hardware.GB <= specs.disk_free:
        return specs, [(quick, "fast"), (smart, "smart")]
    return specs, [(smart, "smart")]


def offline(ctx=CTX):
    """(specs, [(choice, "fast")]): a quick one for when the online AI can't answer. Nothing when
    none runs well, or when it would fill the disk."""
    specs, good, _ = find(ctx=ctx, prefer="fast", talk=True)
    return specs, [(c, "fast") for c in good
                   if c.size + 10 * hardware.GB <= specs.disk_free][:1]


def named(name):
    """Any model by its name (advanced)."""
    name = name.strip()
    if not re.fullmatch(r"[\w./:@+-]+", name):
        raise ValueError("That doesn't look like a model name. Use an Ollama name like "
                         "qwen3:14b, or hf.co/user/repo:Q4_K_M.")
    if ollama.is_cloud(name):
        raise ValueError("That one runs on Ollama's servers, not here.")
    if catalog.is_image_model(name):
        raise ValueError('MCOS AI doesn\'t run "AI art" models.')
    return picker.Choice({"id": "custom:" + name, "name": name, "ollama": name}, None, 0)


def roomy(model, size, specs, ctx=CTX):
    """A bigger memory for long chats, projects and files, when the AI still runs fully on the graphics
    card with it and there's room left for a small one that oversees it."""
    if ctx >= MORE or not specs or not specs.gpu:
        return ctx
    f = fit.check(model, size, specs, MORE)
    return MORE if f.ok and f.where == "gpu" and f.need_vram + 2.5 * hardware.GB <= specs.vram else ctx


def widen():
    """The same for AIs that were set up before there was this."""
    if remote.active() or config.load().get("widened"):
        return
    specs, now = hardware.detect(paths.root(), local=True), config.load().get("active")
    for p in config.visible():
        entry = ratings._entry(p.get("ollama_name") or "", catalog.load(refresh=False))
        if entry and p.get("use") == "chat" and p.get("ctx") == CTX and not p.get("home"):
            ctx = roomy(entry, catalog.estimated_size(entry), specs)
            if ctx != CTX:
                config.save_profile({"ctx": ctx}, p["id"])
                config.set_active(now)
    config.update(widened=True)


def get(choice, use="chat", prefer=None, ctx=CTX, specs=None, progress=lambda text, part: None,
        cancelled=lambda: False):
    """Downloads the model and remembers it. Returns its profile, or None when cancelled."""
    name = choice.model.get("ollama") or choice.resolved.ollama_name
    title = choice.model["name"]
    ollama.start(lambda s: progress(s, None),
                 amd=bool(specs and specs.gpu and specs.gpu.vendor == "amd"))

    def show(done, total, status):
        if total:
            progress(f"Downloading AI model: {done / hardware.GB:.1f} of "
                     f"{total / hardware.GB:.1f} GB", done / total)
    if not ollama.pull(name, show, cancelled):
        return None
    config.remember_model(name)
    config.touch_model(name)
    away = bool(remote.active())
    if use == "chat" and choice.model.get("params_b"):
        ctx = roomy(choice.model, choice.size, specs, ctx)
    old = next((p for p in config.visible() if p.get("ollama_name") == name
                and p.get("home", away) == away and p.get("use") == use), None)
    return config.save_profile({"use": use, "prefer": prefer, "ctx": ctx, "home": away,
                                "model_id": choice.model["id"], "ollama_name": name,
                                "model_label": title}, old and old["id"])
