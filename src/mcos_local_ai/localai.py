# SPDX-License-Identifier: GPL-3.0-or-later
"""Setting up an AI on this computer (or the home PC): finds the best model it runs well and
downloads it, without questions. It gets two: a quick one and the smartest one that runs well."""

import re

from . import catalog, config, hardware, ollama, paths, picker, remote

CTX = 16384


def find(use="chat", ctx=CTX, prefer="smart"):
    """(specs, models that run well with the best first, models that don't)."""
    specs = hardware.detect(paths.root())
    models = catalog.load()
    if not models:
        raise RuntimeError("Couldn't load the list of AI models. Check the internet.")
    good, bad = picker.recommend(models, specs, use, prefer, ctx)
    if not good and not bad:
        raise RuntimeError("Couldn't reach Hugging Face, where the AI models are. Check the "
                           "internet.")
    return specs, good, bad


def pair(ctx=CTX):
    """(specs, [(choice, "fast" or "smart")]): the two to download, the quick one first so the
    person can start sooner. Only one when no other is quicker, or the disk is too full."""
    specs, good, _ = find(ctx=ctx)
    if not good:
        return specs, []
    smart = good[0]
    fast, _ = picker.recommend(catalog.load(refresh=False), specs, "chat", "fast", ctx, want=3)
    quick = next((c for c in fast if c.model["id"] != smart.model["id"]
                  and c.fit.speed > smart.fit.speed * 1.2), None)
    if quick and quick.size + smart.size + 5 * hardware.GB <= specs.disk_free:
        return specs, [(quick, "fast"), (smart, "smart")]
    return specs, [(smart, "smart")]


def offline(ctx=CTX):
    """(specs, [(choice, "fast")]): a quick one for when the online AI can't answer. Nothing when
    none runs well, or when it would fill the disk."""
    specs, good, _ = find(ctx=ctx, prefer="fast")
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
    old = next((p for p in config.visible() if p.get("ollama_name") == name
                and p.get("home", away) == away and p.get("use") == use), None)
    return config.save_profile({"use": use, "prefer": prefer, "ctx": ctx, "home": away,
                                "model_id": choice.model["id"], "ollama_name": name,
                                "model_label": title}, old and old["id"])
