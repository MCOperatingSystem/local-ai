# SPDX-License-Identifier: GPL-3.0-or-later
"""The models Local AI can pick from, and their real files on Hugging Face."""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import fit, paths

REMOTE = ("https://raw.githubusercontent.com/MCOperatingSystem/local-ai/main/data/catalog.json")
HF = "https://huggingface.co"
UA = "mcos-local-ai"

# Never offered, whatever a catalog or Hugging Face says.
IMAGE_TAGS = {"text-to-image", "image-to-image", "unconditional-image-generation",
              "text-to-video", "image-to-video", "image-text-to-image"}
IMAGE_WORDS = re.compile(r"diffusion|sdxl|\bflux\b|stable-?cascade|kandinsky|dall-?e|midjourney"
                         r"|pixart|playground-v|hunyuan-?(image|dit)|qwen-image|imagen|wan2",
                         re.I)


def is_image_model(repo, tags=()):
    return bool(IMAGE_WORDS.search(repo)) or bool(IMAGE_TAGS & set(tags or ()))


def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _valid(data):
    return (isinstance(data, dict) and isinstance(data.get("models"), list)
            and all(isinstance(m, dict) and m.get("repo") and m.get("params_b")
                    for m in data["models"]))


def load(refresh=True):
    """The newest catalog: from GitHub (saved for offline use), else the saved or shipped one."""
    if refresh:
        try:
            data = http_json(REMOTE, timeout=8)
            if _valid(data):
                os.makedirs(paths.root(), exist_ok=True)
                with open(paths.catalog_cache(), "w") as f:
                    json.dump(data, f)
                return clean(data["models"])
        except (OSError, ValueError):
            pass
    for p in (paths.catalog_cache(), paths.bundled("catalog.json")):
        try:
            with open(p) as f:
                data = json.load(f)
            if _valid(data):
                return clean(data["models"])
        except (OSError, ValueError, TypeError):
            pass
    return []


def clean(models):
    return [m for m in models if not is_image_model(m["repo"], m.get("tags"))]


# --- Hugging Face ------------------------------------------------------------------------

_tree_cache = {}


def repo_files(repo):
    """[(path, size)] of every file in a Hugging Face model repository."""
    if repo in _tree_cache and time.time() - _tree_cache[repo][0] < 3600:
        return _tree_cache[repo][1]
    url = f"{HF}/api/models/{urllib.parse.quote(repo)}/tree/main?recursive=true"
    files = [(f["path"], int(f.get("lfs", {}).get("size") or f.get("size") or 0))
             for f in http_json(url) if f.get("type") == "file"]
    _tree_cache[repo] = (time.time(), files)
    return files


def repo_info(repo):
    return http_json(f"{HF}/api/models/{urllib.parse.quote(repo)}")


SPLIT = re.compile(r"-\d{5}-of-\d{5}\.gguf$", re.I)


def pick_file(files, quants):
    """The model file for the first quantization in `quants` that has one single .gguf file
    (Ollama can't load split files). Returns (quant, path, size) or None."""
    ggufs = [(p, s) for p, s in files
             if p.lower().endswith(".gguf") and "mmproj" not in p.lower() and not SPLIT.search(p)]
    for q in quants:
        pat = re.compile(r"(^|[-_./])" + re.escape(q) + r"\.gguf$", re.I)
        hits = [(p, s) for p, s in ggufs if pat.search(os.path.basename(p))]
        if q.upper().startswith("Q") and not q.upper().startswith("UD-"):
            # "Q4_K_M" must not pick "UD-Q4_K_M" when the plain one exists
            plain = [(p, s) for p, s in hits if "ud-" not in os.path.basename(p).lower()]
            hits = plain or hits
        if hits:
            p, s = min(hits, key=lambda h: len(h[0]))
            # Ollama's tag is the quant as the file names it ("UD-Q4_K_M" when only that exists)
            m = re.search(r"((?:UD-)?" + re.escape(q.upper().replace("UD-", "")) + r")\.gguf$",
                          os.path.basename(p), re.I)
            return (m.group(1) if m else q), p, s
    return None


class Resolved:
    """A catalog model with its real file on Hugging Face."""

    def __init__(self, model, quant, path, size):
        self.model, self.quant, self.path, self.size = model, quant, path, size

    @property
    def ollama_name(self):
        return f"hf.co/{self.model['repo']}:{self.quant}"

    @property
    def url(self):
        return f"{HF}/{self.model['repo']}/resolve/main/{urllib.parse.quote(self.path)}"


def resolve(model):
    """Looks the model up on Hugging Face. None if it's gone, gated or an image model."""
    try:
        info = repo_info(model["repo"])
        if info.get("gated") or info.get("disabled") or info.get("private"):
            return None
        if is_image_model(model["repo"], [info.get("pipeline_tag")] + (info.get("tags") or [])):
            return None
        hit = pick_file(repo_files(model["repo"]), model.get("quants") or ["Q4_K_M"])
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return None
    return Resolved(model, *hit) if hit else None


def estimated_size(model):
    return fit.estimate_size(model["params_b"], (model.get("quants") or ["Q4_K_M"])[0])
