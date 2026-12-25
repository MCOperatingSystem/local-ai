"""What the computers' own rule picks for this much graphics memory and memory (in GB)."""
import json
import os
import sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../..")
sys.path.insert(0, os.path.join(root, "src"))
from mcos_local_ai import hardware, picker  # noqa: E402

vram, ram = (int(x) * hardware.GB for x in sys.argv[1:])
specs = hardware.Specs(ram_total=ram, ram_available=ram, cpu_name="", cpu_threads=8, cpu_flags=set(), disk_free=500 * hardware.GB, kvm=False,
                       gpus=[hardware.Gpu(name="x", vram=vram, vendor="nvidia", dedicated=True)] if vram else [])
with open(os.path.join(root, "data/catalog.json")) as f:
    good, _ = picker.rank(json.load(f)["models"], specs, "chat", ctx=16384)
print(next((c.model["name"] for c in good if c.model.get("tools")), "none"))
