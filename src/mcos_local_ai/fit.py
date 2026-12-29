# SPDX-License-Identifier: GPL-3.0-or-later
"""Will a model run well on this computer?

An AI model has to sit in memory while it runs, and every word it writes reads all of its
(active) weights once. So two things decide it:

* memory: the model file (its size already includes the quantization, e.g. Q4 = ~4.8 bits per
  weight) + the conversation memory (KV cache, grows with the context length) + some working
  space must fit into graphics memory (fast) and/or normal memory (slower);
* speed: words per second ~= memory bandwidth / bytes read per word. Graphics memory is about
  ten times faster than normal memory, so whatever doesn't fit on the graphics card slows it
  down a lot.

Models below MIN_SPEED words per second, or that don't fit at all, are refused.
"""

from dataclasses import dataclass

from .hardware import GB

# Bits per weight of common llama.cpp quantizations (incl. the scales stored with them).
QUANT_BITS = {
    "Q2_K": 3.0, "Q3_K_S": 3.5, "Q3_K_M": 3.9, "Q3_K_L": 4.3, "IQ4_XS": 4.3, "IQ4_NL": 4.5,
    "Q4_0": 4.55, "Q4_K_S": 4.6, "Q4_K_M": 4.85, "Q4_K_XL": 5.0, "MXFP4": 4.25,
    "Q5_K_S": 5.55, "Q5_K_M": 5.7, "Q6_K": 6.6, "Q8_0": 8.5, "F16": 16.0, "BF16": 16.0,
}

GPU_BANDWIDTH = {"nvidia": 300e9, "amd": 250e9, "intel": 180e9, "other": 150e9,
                 "apple": 100e9}
CPU_BANDWIDTH = 25e9      # dual-channel DDR4/DDR5, what most PCs really get
EFFICIENCY = 0.6          # real llama.cpp speed vs. the bandwidth limit
OVERHEAD = 0.7 * GB       # llama.cpp's working buffers
VRAM_RESERVED = 0.6 * GB  # the desktop needs some graphics memory too
RAM_RESERVED = 3.0 * GB   # the system, the browser and this app need some memory too
DISK_SPARE = 2 * GB

MIN_SPEED = 6.0           # words (tokens) per second; slower than this feels broken


def quant_bits(quant):
    q = quant.upper().replace("UD-", "")
    if q in QUANT_BITS:
        return QUANT_BITS[q]
    for k, v in QUANT_BITS.items():
        if k in q:
            return v
    return 5.0


def estimate_size(params_b, quant):
    """Model file size in bytes before we know the real one."""
    return int(params_b * 1e9 * quant_bits(quant) / 8)


def kv_cache(model, ctx):
    """Conversation memory for ctx tokens (llama.cpp's default f16 cache)."""
    per8k = model.get("kv_gb_8k") or (0.35 + 0.06 * model["params_b"])
    return int(per8k * GB * ctx / 8192)


@dataclass
class Fit:
    ok: bool
    speed: float          # estimated tokens per second
    where: str            # "gpu", "split" or "cpu"
    gpu_fraction: float   # share of the model on the graphics card
    need_ram: int
    need_vram: int
    reason: str           # why it's refused, or a short "how it runs" line


def check(model, size, specs, ctx=8192):
    """How model (a catalog entry) with a file of `size` bytes runs on specs."""
    f = _check(model, size, specs, ctx)
    if f.ok and specs.disk_free < size + DISK_SPARE:
        f.ok = False
        f.reason = (f"Needs {size / GB:.1f} GB of disk space, only "
                    f"{specs.disk_free / GB:.1f} GB is free")
    return f


def _check(model, size, specs, ctx):
    active = model.get("active_b") or model["params_b"]
    read_per_token = size * min(1.0, active / model["params_b"])
    kv = kv_cache(model, ctx)
    gpu = specs.gpu
    vram_budget = max(0, specs.vram - VRAM_RESERVED) if gpu else 0
    ram_budget = max(0, specs.ram_total - RAM_RESERVED)

    gpu_bw = GPU_BANDWIDTH.get(gpu.vendor, GPU_BANDWIDTH["other"]) if gpu else 0
    total = size + kv + OVERHEAD
    if gpu and total <= vram_budget:
        speed = EFFICIENCY * gpu_bw / read_per_token
        return _done(Fit(True, speed, "gpu", 1.0, 1 * GB, total,
                         "Runs fully on the graphics card"))

    # (Apple's chips have one memory for both, so there's nothing to add up)
    if gpu and gpu.vendor != "apple" and vram_budget > kv + OVERHEAD + 0.5 * GB:
        on_gpu = vram_budget - kv - OVERHEAD
        frac = min(1.0, on_gpu / size)
        on_cpu = size - on_gpu
        if on_cpu + 1 * GB > ram_budget:
            return _too_big(size, kv, specs)
        t = (frac * read_per_token) / gpu_bw + ((1 - frac) * read_per_token) / CPU_BANDWIDTH
        return _done(Fit(True, EFFICIENCY / t, "split", frac, on_cpu + 1 * GB,
                         vram_budget, f"{frac:.0%} on the graphics card, the rest in memory"))

    if total > ram_budget:
        return _too_big(size, kv, specs)
    speed = EFFICIENCY * CPU_BANDWIDTH / read_per_token
    return _done(Fit(True, speed, "cpu", 0.0, total, 0, "Runs on the processor"))


def slots(model, size, specs, ctx, most=16):
    """How many answers at a time an AI can write there without getting slow. Each needs a conversation
    memory of its own, while the AI itself is in memory once."""
    one = _check(model, size, specs, ctx)
    if not one.ok:
        return 1
    for n in (16, 12, 8, 6, 4, 3, 2):
        if n > most or one.where == "cpu" and n > 4 or one.where == "split":
            continue
        f = _check(model, size, specs, ctx * n)
        # (the small one that oversees them needs a place on the card, too)
        if f.ok and f.where == one.where and (f.where == "cpu" or f.need_vram + 2.5 * GB <= specs.vram):
            return n
    return 1


def together(ais, specs, ctx):
    """slots() for several AIs, [(entry, size)], that work at the same time: normal memory has to hold all of
    them at once. (On a graphics card the runner swaps them.)"""
    n = min(slots(e, size, specs, ctx) for e, size in ais)
    while n > 1 and sum(_check(e, size, specs, ctx * n).need_ram for e, size in ais) > specs.ram_total - RAM_RESERVED:
        n -= 1
    return n


def beside(model, size, ctx, others, specs, free):
    """Whether an AI can answer on the processor while others, [(entry, size, their ctx)], are at work. free: memory
    that's free now."""
    need = size + kv_cache(model, ctx) + OVERHEAD
    return need + 1 * GB <= free and need + sum(_check(e, s, specs, c).need_ram for e, s, c in others) <= specs.ram_total - RAM_RESERVED


def _too_big(size, kv, specs):
    need = (size + kv + OVERHEAD) / GB
    own = 0 if specs.gpu and specs.gpu.vendor == "apple" else specs.vram
    have = (max(0, own - VRAM_RESERVED) + max(0, specs.ram_total - RAM_RESERVED)) / GB
    return Fit(False, 0, "cpu", 0, int(need * GB), 0,
               f"Needs about {need:.0f} GB of memory, this computer has about {have:.0f} GB "
               "to spare")


def _done(f):
    if f.speed < MIN_SPEED:
        f.ok = False
        f.reason = (f"Would only write about {f.speed:.0f} words per second here "
                    f"(it needs at least {MIN_SPEED:.0f} to feel usable)")
    return f
