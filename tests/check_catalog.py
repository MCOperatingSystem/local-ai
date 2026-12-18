#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks every model in data/catalog.json on Hugging Face (run by CI, needs internet)."""

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import catalog, fit  # noqa: E402
from mcos_local_ai.hardware import GB  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "..", "data", "catalog.json")) as f:
    models = json.load(f)["models"]

bad = 0
for m in models:
    r = catalog.resolve(m)
    if r is None:
        bad += 1
        try:
            files = [p for p, _ in catalog.repo_files(m["repo"]) if p.endswith(".gguf")]
        except Exception as e:  # noqa: BLE001
            files = [f"(can't list: {e})"]
        print(f"MISSING {m['id']}: {m['repo']} {m['quants']}\n   files: {files[:30]}")
        continue
    if m.get("ollama"):
        # a model from Ollama's own library: its manifest must exist
        repo, _, tag = m["ollama"].partition(":")
        req = urllib.request.Request(
            f"https://registry.ollama.ai/v2/library/{repo}/manifests/{tag or 'latest'}",
            headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                print(f"        Ollama library ok: {m['ollama']} "
                      f"({len(json.load(resp).get('layers', []))} layers)")
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"BAD OLLAMA NAME {m['id']}: {m['ollama']}: {e}")
    # what Ollama asks Hugging Face for when it pulls hf.co/<repo>:<tag>
    if not m.get("ollama"):
        req = urllib.request.Request(f"https://huggingface.co/v2/{m['repo']}/manifests/{r.quant}",
                                     headers={"Accept": "application/vnd.docker.distribution"
                                                        ".manifest.v2+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                layers = json.load(resp).get("layers", [])
            print(f"        Ollama manifest ok ({len(layers)} layers)")
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"BAD TAG {m['id']}: Ollama can't pull {r.ollama_name}: {e}")
    est = fit.estimate_size(m["params_b"], r.quant)
    print(f"ok      {m['id']}: {r.path} {r.size / GB:.2f} GB (estimate {est / GB:.2f} GB) "
          f"-> {r.ollama_name}")
sys.exit(1 if bad else 0)
