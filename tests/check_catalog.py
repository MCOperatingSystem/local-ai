#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks every model in data/catalog.json on Hugging Face (run by CI, needs internet)."""

import json
import os
import sys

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
    est = fit.estimate_size(m["params_b"], r.quant)
    print(f"ok      {m['id']}: {r.path} {r.size / GB:.2f} GB (estimate {est / GB:.2f} GB) "
          f"-> {r.ollama_name}")
sys.exit(1 if bad else 0)
