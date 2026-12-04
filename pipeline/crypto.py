"""Passphrase encryption compatible with the browser's Web Crypto API.

Format (JSON): {"v": 1, "kdf": "PBKDF2-SHA256", "iter": N, "salt": b64, "iv": b64, "ct": b64}
`ct` is AES-256-GCM ciphertext with the 16-byte tag appended, which is exactly
what `crypto.subtle.decrypt({name: "AES-GCM"})` expects.
"""

from __future__ import annotations

import base64
import json
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 250_000


def _key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_json(obj, passphrase: str) -> str:
    salt = os.urandom(16)
    iv = os.urandom(12)
    plaintext = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ct = AESGCM(_key(passphrase, salt, ITERATIONS)).encrypt(iv, plaintext, None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return json.dumps(
        {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}
    )


def decrypt_json(blob: str, passphrase: str):
    env = json.loads(blob)
    salt = base64.b64decode(env["salt"])
    iv = base64.b64decode(env["iv"])
    ct = base64.b64decode(env["ct"])
    plaintext = AESGCM(_key(passphrase, salt, int(env["iter"]))).decrypt(iv, ct, None)
    return json.loads(plaintext.decode("utf-8"))
