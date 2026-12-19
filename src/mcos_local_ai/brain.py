# SPDX-License-Identifier: GPL-3.0-or-later
"""The Minecraft brain: a small neural network that starts empty and learns only from points.

It sees the game's "features" (a fixed list of numbers the mod sends: health, food, view
angle, nearby mobs, blocks around...) and picks one of the game's declared actions. Points
from /v1/reward tell it how it did. It learns with advantage actor-critic (the actor picks
actions, the critic guesses how many points are coming; actions that turned out better than
the guess become more likely). In watch mode it learns from what the player does, judged by
the points that follow, so getting hit after an action teaches "don't", not "copy".

Plain numpy, no GPU needed: the network is tiny (tens of thousands of numbers), so the
processor trains it faster than a graphics card would. Its size still follows the computer
(HIDDEN_FOR). Saved as one .npz file that can be exported and imported."""

import json
import os
import threading
import time

import numpy as np

from . import paths

FORMAT = "mcos-local-ai-brain"
VERSION = 1
GAMMA = 0.95          # how much later points count
LR = 3e-3
ENTROPY = 0.01        # keeps it trying new things
BATCH = 32            # learn after this many steps
EXPLORE = 0.05        # sometimes a random action, so it finds out new things


def hidden_for(ram_bytes):
    gb = ram_bytes / 1024 ** 3
    return 64 if gb < 8 else 128 if gb < 16 else 256


# --- several named brains per game -------------------------------------------------------
# training/<game>/brains.json: {"active": id, "brains": {id: {"name": ...}}}; brain id.npz is
# made when the game first sends data (until then the brain is empty).

def game_dir(game="minecraft"):
    return os.path.join(paths.root(), "training", game)


def _index_path(game):
    return os.path.join(game_dir(game), "brains.json")


def _load_index(game):
    try:
        with open(_index_path(game)) as f:
            idx = json.load(f)
        if isinstance(idx.get("brains"), dict):
            return idx
    except (OSError, ValueError):
        pass
    idx = {"active": None, "brains": {}}
    old = os.path.join(game_dir(game), "brain.npz")      # the single brain of before
    if os.path.exists(old):
        os.replace(old, os.path.join(game_dir(game), "b1.npz"))
        idx = {"active": "b1", "brains": {"b1": {"name": "My first brain"}}}
        _save_index(game, idx)
    return idx


def _save_index(game, idx):
    os.makedirs(game_dir(game), exist_ok=True)
    tmp = _index_path(game) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(idx, f, indent=1)
    os.replace(tmp, _index_path(game))


def file_of(game, bid):
    return os.path.join(game_dir(game), f"{bid}.npz")


def brains(game="minecraft"):
    """[(id, name)] in the order they were made."""
    return [(b, v.get("name") or b) for b, v in _load_index(game)["brains"].items()]


def active(game="minecraft"):
    """The brain in use (made on first use, so there is always one)."""
    idx = _load_index(game)
    if idx.get("active") not in idx["brains"]:
        if not idx["brains"]:
            return create("My first brain", game)
        idx["active"] = next(iter(idx["brains"]))
        _save_index(game, idx)
    return idx["active"]


def create(name, game="minecraft", src=None):
    """A new brain (empty, or a copy of the brain file src); it becomes the active one."""
    idx = _load_index(game)
    n = 1
    while f"b{n}" in idx["brains"] or os.path.exists(file_of(game, f"b{n}")):
        n += 1
    bid = f"b{n}"
    if src:
        os.makedirs(game_dir(game), exist_ok=True)
        import shutil
        shutil.copyfile(src, file_of(game, bid))
    idx["brains"][bid] = {"name": unique_name(name, idx)}
    idx["active"] = bid
    _save_index(game, idx)
    return bid


def unique_name(name, idx, skip=None):
    name = (name or "").strip() or "Brain"
    taken = {v.get("name") for b, v in idx["brains"].items() if b != skip}
    out, i = name, 2
    while out in taken:
        out, i = f"{name} {i}", i + 1
    return out


def rename(bid, name, game="minecraft"):
    idx = _load_index(game)
    if bid in idx["brains"]:
        idx["brains"][bid]["name"] = unique_name(name, idx, skip=bid)
        _save_index(game, idx)


def set_active(bid, game="minecraft"):
    idx = _load_index(game)
    if bid in idx["brains"]:
        idx["active"] = bid
        _save_index(game, idx)


def delete(bid, game="minecraft"):
    idx = _load_index(game)
    idx["brains"].pop(bid, None)
    if idx.get("active") == bid:
        idx["active"] = next(iter(idx["brains"]), None)
    _save_index(game, idx)
    try:
        os.remove(file_of(game, bid))
    except FileNotFoundError:
        pass
    import shutil
    shutil.rmtree(bots_dir(file_of(game, bid)), ignore_errors=True)


def bots_dir(path):
    """Folder of the smaller bots (fight, farm...) that belong to the brain file path."""
    return path[:-4] + ".bots"


def leader_on(game="minecraft"):
    """Whether a ready-made model (Qwen) leads the bots; on unless turned off."""
    return _load_index(game).get("leader", True) is not False


def set_leader(on, game="minecraft"):
    idx = _load_index(game)
    idx["leader"] = bool(on)
    _save_index(game, idx)


def export_brain(bid, dest, game="minecraft"):
    """Writes the brain and all its bots into one .zip file."""
    import zipfile
    path = file_of(game, bid)
    tmp = dest + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        if os.path.exists(path):
            z.write(path, "brain.npz")
        d = bots_dir(path)
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.endswith(".npz") and not f.endswith(".tmp.npz") and "-old-" not in f:
                    z.write(os.path.join(d, f), "bots/" + f)
    os.replace(tmp, dest)


def _unzip_brain(src, tmp):
    """(general brain file or None, {bot file name: file}) from an exported .zip."""
    import shutil
    import zipfile
    general, bots = None, {}
    try:
        with zipfile.ZipFile(src) as z:
            for n in z.namelist():
                base = n.rsplit("/", 1)[-1]
                ok_bot = (n.startswith("bots/") and n.count("/") == 1 and base.endswith(".npz")
                          and all(c.isalnum() or c in "-_." for c in base))
                if n != "brain.npz" and not ok_bot:
                    continue
                out = os.path.join(tmp, "general.npz" if n == "brain.npz" else "bot-" + base)
                with z.open(n) as fi, open(out, "wb") as fo:
                    shutil.copyfileobj(fi, fo, 1 << 20)
                if n == "brain.npz":
                    general = out
                else:
                    bots[base] = out
    except (zipfile.BadZipFile, EOFError) as e:
        raise BadBrain("This file is damaged.") from e
    if general is None and not bots:
        raise BadBrain("This file isn't a Local AI brain.")
    return general, bots


def import_brain(src, name, game="minecraft"):
    """A new brain from an exported .zip (brain + bots) or a single .npz; checks every file.
    Raises BadBrain when something isn't right."""
    import shutil
    import tempfile
    import zipfile
    with tempfile.TemporaryDirectory() as tmp:
        if zipfile.is_zipfile(src):
            general, bots = _unzip_brain(src, tmp)
        else:
            general, bots = src, {}
        for f in ([general] if general else []) + list(bots.values()):
            Brain.load(f)
        bid = create(name, game, src=general)
        if bots:
            d = bots_dir(file_of(game, bid))
            os.makedirs(d, exist_ok=True)
            for base, f in bots.items():
                shutil.copyfile(f, os.path.join(d, base))
        return bid


def brain_path(game="minecraft"):
    """The file of the brain in use."""
    return file_of(game, active(game))


def last_seen(game="minecraft"):
    """Seconds since the game last sent data to a brain, or None if never."""
    try:
        return max(0.0, time.time() - os.path.getmtime(os.path.join(game_dir(game), "live")))
    except OSError:
        return None


class BadBrain(Exception):
    pass


class Brain:
    def __init__(self, n_in, actions, hidden=128, seed=None):
        rng = np.random.default_rng(seed)
        self.rng = rng
        self.n_in, self.hidden = n_in, hidden
        self.actions = list(actions)
        a = len(self.actions)
        s1, s2 = 1 / np.sqrt(n_in), 1 / np.sqrt(hidden)
        self.p = {
            "W1": rng.normal(0, s1, (n_in, hidden)), "b1": np.zeros(hidden),
            "W2": rng.normal(0, s2, (hidden, hidden)), "b2": np.zeros(hidden),
            "Wp": rng.normal(0, s2 * 0.1, (hidden, a)), "bp": np.zeros(a),
            "Wv": rng.normal(0, s2 * 0.1, (hidden, 1)), "bv": np.zeros(1),
        }
        self.m = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.v = {k: np.zeros_like(v) for k, v in self.p.items()}
        self.t = 0
        self.stats = {"steps": 0, "updates": 0, "points": 0.0, "watched": 0,
                      "created": time.time()}
        self.lock = threading.Lock()

    # --- actions the game declares can grow over time -----------------------------------
    def add_actions(self, names):
        new = [n for n in names if n not in self.actions]
        if not new:
            return
        h = self.hidden
        self.p["Wp"] = np.hstack([self.p["Wp"], self.rng.normal(0, 0.01 / np.sqrt(h), (h, len(new)))])
        self.p["bp"] = np.concatenate([self.p["bp"], np.zeros(len(new))])
        for d in (self.m, self.v):
            d["Wp"] = np.hstack([d["Wp"], np.zeros((h, len(new)))])
            d["bp"] = np.concatenate([d["bp"], np.zeros(len(new))])
        self.actions += new

    # --- thinking ----------------------------------------------------------------------
    def forward(self, x):
        p = self.p
        h1 = np.tanh(x @ p["W1"] + p["b1"])
        h2 = np.tanh(h1 @ p["W2"] + p["b2"])
        logits = h2 @ p["Wp"] + p["bp"]
        value = (h2 @ p["Wv"] + p["bv"])[..., 0]
        return h1, h2, logits, value

    def probs(self, x, allowed):
        _, _, logits, _ = self.forward(x)
        mask = np.full(len(self.actions), -1e9)
        mask[allowed] = 0
        z = logits + mask
        z = z - z.max()
        e = np.exp(z)
        return e / e.sum()

    def choose(self, x, allowed):
        """Index of the action to take (from the allowed indexes)."""
        with self.lock:
            if self.rng.random() < EXPLORE:
                return int(self.rng.choice(allowed))
            pr = self.probs(x, allowed)
            return int(self.rng.choice(len(pr), p=pr))

    # --- learning ----------------------------------------------------------------------
    def learn(self, xs, acts, rewards, masks):
        """One update from a run of steps: xs (n, n_in), acts (n,), rewards (n,), masks (n, A)."""
        n = len(acts)
        if n == 0:
            return
        returns = np.zeros(n)
        g = 0.0
        for i in range(n - 1, -1, -1):
            g = rewards[i] + GAMMA * g
            returns[i] = g
        with self.lock:
            p = self.p
            h1, h2, logits, value = self.forward(xs)
            z = logits + np.where(masks, 0, -1e9)
            z = z - z.max(axis=1, keepdims=True)
            e = np.exp(z)
            pr = e / e.sum(axis=1, keepdims=True)
            adv = np.clip(returns - value, -5, 5)
            onehot = np.zeros_like(pr)
            onehot[np.arange(n), acts] = 1
            # policy gradient (minimise -log p(a) * adv - entropy) and value regression
            logp = np.log(pr + 1e-12)
            entropy = -(pr * logp).sum(axis=1, keepdims=True)
            ent_grad = pr * (logp + entropy)      # d(-entropy)/dlogits
            dlogits = (pr - onehot) * adv[:, None] / n + ENTROPY * ent_grad * masks / n
            dvalue = (value - returns)[:, None] / n
            grads = {"Wp": h2.T @ dlogits, "bp": dlogits.sum(0),
                     "Wv": h2.T @ dvalue, "bv": dvalue.sum(0)}
            dh2 = (dlogits @ p["Wp"].T + dvalue @ p["Wv"].T) * (1 - h2 ** 2)
            grads["W2"], grads["b2"] = h1.T @ dh2, dh2.sum(0)
            dh1 = (dh2 @ p["W2"].T) * (1 - h1 ** 2)
            grads["W1"], grads["b1"] = xs.T @ dh1, dh1.sum(0)
            self._adam(grads)
            self.stats["updates"] += 1

    def _adam(self, grads, b1=0.9, b2=0.999):
        self.t += 1
        for k, g in grads.items():
            g = np.clip(g, -5, 5)
            self.m[k] = b1 * self.m[k] + (1 - b1) * g
            self.v[k] = b2 * self.v[k] + (1 - b2) * g * g
            mh = self.m[k] / (1 - b1 ** self.t)
            vh = self.v[k] / (1 - b2 ** self.t)
            self.p[k] -= LR * mh / (np.sqrt(vh) + 1e-8)

    # --- files -------------------------------------------------------------------------
    def save(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        meta = {"format": FORMAT, "version": VERSION, "n_in": self.n_in, "hidden": self.hidden,
                "actions": self.actions, "stats": self.stats, "t": self.t}
        tmp = path + ".tmp.npz"
        with self.lock:
            np.savez(tmp, meta=np.array(json.dumps(meta)),
                     **{f"p_{k}": v for k, v in self.p.items()},
                     **{f"m_{k}": v for k, v in self.m.items()},
                     **{f"v_{k}": v for k, v in self.v.items()})
        os.replace(tmp, path)

    @classmethod
    def load(cls, path):
        try:
            with np.load(path, allow_pickle=False) as f:
                meta = json.loads(str(f["meta"]))
                if meta.get("format") != FORMAT:
                    raise BadBrain("This file isn't a Local AI brain.")
                if meta.get("version", 0) > VERSION:
                    raise BadBrain("This brain was made by a newer Local AI. Update first.")
                b = cls(int(meta["n_in"]), meta["actions"], int(meta["hidden"]))
                for k in b.p:
                    arr = f[f"p_{k}"]
                    if arr.shape != b.p[k].shape or not np.all(np.isfinite(arr)):
                        raise BadBrain("This brain file is damaged.")
                    b.p[k] = arr.astype(float)
                    b.m[k] = f[f"m_{k}"].astype(float) if f"m_{k}" in f else np.zeros_like(arr)
                    b.v[k] = f[f"v_{k}"].astype(float) if f"v_{k}" in f else np.zeros_like(arr)
                b.t = int(meta.get("t", 0))
                b.stats.update(meta.get("stats") or {})
                return b
        except BadBrain:
            raise
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise BadBrain(f"Couldn't read this brain file ({e}).") from e


def info(path):
    """The saved brain's stats (for the window), or None."""
    try:
        with np.load(path, allow_pickle=False) as f:
            meta = json.loads(str(f["meta"]))
        return {**meta.get("stats", {}), "actions": len(meta.get("actions", [])),
                "hidden": meta.get("hidden")}
    except (OSError, ValueError, KeyError):
        return None


class Trainer:
    """Steps of one game session, turned into learning every BATCH steps."""

    def __init__(self, brain, names, path):
        self.brain, self.path = brain, path
        brain.add_actions(names)
        self.allowed = [brain.actions.index(n) for n in names]
        self.xs, self.acts, self.rewards = [], [], []
        self._live = 0.0

    def _x(self, features):
        x = np.asarray(features, float).ravel()
        if x.size != self.brain.n_in or not np.all(np.isfinite(x)):
            raise ValueError(f"features must be {self.brain.n_in} numbers")
        return np.clip(x, -5, 5)

    def act(self, features):
        x = self._x(features)
        i = self.brain.choose(x, self.allowed)
        self._step(x, i)
        return self.brain.actions[i]

    def observe(self, features, name):
        """Watch mode: the player did `name`."""
        if name not in self.brain.actions or self.brain.actions.index(name) not in self.allowed:
            return
        self._step(self._x(features), self.brain.actions.index(name))
        self.brain.stats["watched"] += 1

    def _step(self, x, i):
        now = time.time()
        if now - self._live > 2:          # tells the window that the game is connected
            self._live = now
            try:
                d = os.path.dirname(self.path)
                if d.endswith(".bots"):          # a bot (fight, farm...) of a brain
                    d = os.path.dirname(d)
                live = os.path.join(d, "live")
                with open(live, "a"):
                    pass
                os.utime(live)
            except OSError:
                pass
        self.xs.append(x)
        self.acts.append(i)
        self.rewards.append(0.0)
        self.brain.stats["steps"] += 1
        if len(self.acts) >= BATCH:
            self.flush(keep_last=True)

    def reward(self, points):
        self.brain.stats["points"] += points
        if self.rewards:
            self.rewards[-1] += points

    def flush(self, keep_last=False):
        """Learns from the collected steps (the last one stays when rewards may still come)."""
        n = len(self.acts) - (1 if keep_last else 0)
        if n <= 0:
            return
        mask = np.zeros(len(self.brain.actions), bool)
        mask[self.allowed] = True
        m = np.tile(mask, (n, 1))
        self.brain.learn(np.array(self.xs[:n]), np.array(self.acts[:n]),
                         np.array(self.rewards[:n]), m)
        del self.xs[:n], self.acts[:n], self.rewards[:n]
        self.brain.save(self.path)
