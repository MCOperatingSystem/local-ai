#!/usr/bin/bash
# Packs the extension.  Usage: build.sh FILE.xpi [VERSION]
set -euo pipefail
out=$(realpath -m "${1:-mcos-ai-link.xpi}")
cd "$(dirname "$0")"
mkdir -p "$(dirname "$out")"
python3 - "$out" "${2:-}" <<'PY'
import json, sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("manifest.json", "icon.svg", "shared.js", "background.js", "popup.html", "popup.css", "popup.js"):
        with open(name, encoding="utf-8") as f:
            text = f.read()
        if name == "manifest.json" and sys.argv[2]:
            text = json.dumps({**json.loads(text), "version": sys.argv[2]}, indent=2)
        info = zipfile.ZipInfo(name)            # (the same files always make the same .xpi)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, text)
PY
echo "$out"
