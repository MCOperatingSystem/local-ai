# SPDX-License-Identifier: GPL-3.0-or-later
"""Encrypted chats for private profiles.

The chat is stored only encrypted (AES-256-GCM) with a key made from the person's passphrase
(scrypt). Without the passphrase nobody can read it, not even Local AI: a forgotten
passphrase means the chat is gone. Without a passphrase nothing is stored at all. The model runs
on this computer, or on a server of the person's own Server Link network when they pick one."""

import base64
import hashlib
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import paths

VERSION = 1


class WrongPassphrase(Exception):
    pass


def vault_path(pid):
    return os.path.join(paths.chats(), f"{pid}.vault")


def exists(pid):
    return os.path.exists(vault_path(pid))


def derive(passphrase, salt):
    return hashlib.scrypt(passphrase.encode(), salt=salt, n=2 ** 15, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


class Vault:
    """An unlocked private chat: holds the key in memory only."""

    def __init__(self, pid, key, salt):
        self.pid, self.key, self.salt = pid, key, salt

    @classmethod
    def create(cls, pid, passphrase):
        salt = os.urandom(16)
        v = cls(pid, derive(passphrase, salt), salt)
        v.save({"messages": [], "shown": []})
        return v

    @classmethod
    def open(cls, pid, passphrase):
        """Returns (vault, data). WrongPassphrase if it doesn't fit."""
        with open(vault_path(pid)) as f:
            box = json.load(f)
        salt = base64.b64decode(box["salt"])
        v = cls(pid, derive(passphrase, salt), salt)
        return v, v._decrypt(box)

    def _decrypt(self, box):
        try:
            raw = AESGCM(self.key).decrypt(base64.b64decode(box["nonce"]),
                                           base64.b64decode(box["data"]), self.pid.encode())
        except (InvalidTag, KeyError, ValueError) as e:
            raise WrongPassphrase from e
        return json.loads(raw)

    def save(self, data):
        nonce = os.urandom(12)
        ct = AESGCM(self.key).encrypt(nonce, json.dumps(data).encode(), self.pid.encode())
        box = {"v": VERSION, "salt": base64.b64encode(self.salt).decode(),
               "nonce": base64.b64encode(nonce).decode(), "data": base64.b64encode(ct).decode()}
        os.makedirs(paths.chats(), mode=0o700, exist_ok=True)
        tmp = vault_path(self.pid) + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(box, f)
        os.replace(tmp, vault_path(self.pid))

    def lock(self):
        self.key = None


class Unsaved:
    """In place of a Vault for a private chat without a passphrase: it's only in memory."""
    pid = key = None

    def lock(self):
        pass


def forget(pid):
    """Deletes a private chat for good (e.g. when the passphrase is forgotten)."""
    try:
        os.remove(vault_path(pid))
    except FileNotFoundError:
        pass
