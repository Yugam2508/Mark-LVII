"""
core/vault.py — encrypt what device sync puts in the shared copy.

WHY
    The shared copy can be a branch of a PUBLIC repository (Yugam's Mark-LVII is a fork, and
    a fork cannot be made private). Before this, only the API keys were encrypted there:
    everything Jarvis knew about you (long_term.json), the last few turns of conversation
    (handoff_*.json) and the small memory files sat on GitHub in plain text for anyone to read.

    With a sync passphrase set, every one of those files is now written encrypted, with the
    same passphrase and the same scheme as secrets.enc (PBKDF2-SHA256, 390 000 rounds, then
    Fernet: AES-128-CBC with an HMAC-SHA256). Without a passphrase nothing changes.

THE ENVELOPE
    {"v": 1, "kdf": "pbkdf2-sha256-390000", "salt": <base64>, "data": <Fernet token>}

    Deriving a key takes about a third of a second on purpose (that is what makes guessing a
    passphrase slow), so derived keys are cached in this process by (passphrase, salt), and one
    salt is reused for everything this process writes. A Fernet token still carries its own
    random IV, so two encryptions of the same text never look alike.
"""
from __future__ import annotations

import base64
import json
import os
import threading

KDF = "pbkdf2-sha256-390000"
ITERATIONS = 390_000

_keys: dict[tuple[str, bytes], object] = {}
_keys_lock = threading.Lock()
_write_salt: bytes | None = None


class WrongPassphrase(Exception):
    """The text is encrypted, but not with this passphrase."""


def available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def _fernet(passphrase: str, salt: bytes):
    with _keys_lock:
        f = _keys.get((passphrase, salt))
        if f is None:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
            f = Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8"))))
            _keys[(passphrase, salt)] = f
        return f


def is_envelope(obj) -> bool:
    return isinstance(obj, dict) and "salt" in obj and "data" in obj and obj.get("kdf") == KDF


def seal(payload, passphrase: str, salt: bytes | None = None) -> dict:
    """Encrypt any JSON-able value. Returns the envelope as a dict."""
    global _write_salt
    if salt is None:
        if _write_salt is None:
            _write_salt = os.urandom(16)
        salt = _write_salt
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    token = _fernet(passphrase, salt).encrypt(raw)
    return {"v": 1, "kdf": KDF, "salt": base64.b64encode(salt).decode(), "data": token.decode()}


def seal_text(payload, passphrase: str, salt: bytes | None = None) -> str:
    return json.dumps(seal(payload, passphrase, salt), indent=2)


def open_(envelope: dict, passphrase: str):
    """Decrypt an envelope made by seal(). Raises WrongPassphrase."""
    from cryptography.fernet import InvalidToken
    salt = base64.b64decode(envelope["salt"])
    try:
        raw = _fernet(passphrase, salt).decrypt(envelope["data"].encode())
    except InvalidToken:
        raise WrongPassphrase()
    return json.loads(raw.decode("utf-8"))


def open_text(text: str, passphrase: str):
    return open_(json.loads(text), passphrase)
