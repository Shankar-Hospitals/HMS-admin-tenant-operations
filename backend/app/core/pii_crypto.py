"""A-21: field encryption for Aadhaar numbers.

Uses the integration master key (``INTEGRATION_MASTER_KEY_FILE`` or ``INTEGRATION_MASTER_KEY``, the same key the
provider secret store uses) and derives two separate keys from it:

- an AES-256-GCM key: the number is stored as ``v1:<base64(nonce || ciphertext)>``, readable only with the key;
- an HMAC-SHA256 key: a keyed hash of the 12 digits, so duplicates and full-number searches can be matched
  without decrypting every row. The hash is useless without the key (a plain hash of 10^12 values would not be).

The last four digits are kept separately in clear (``aadhaar_last4``) for display and search, as UIDAI masking
allows. Fails closed: without a configured key, nothing is encrypted or decrypted.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
from functools import lru_cache

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = "v1"
_AAD = b"hms:aadhaar:v1"
_DIGITS = re.compile(r"\D")


class AadhaarKeyMissing(RuntimeError):
    """The integration master key is not configured, so Aadhaar cannot be stored or read."""


def _master_key_bytes() -> bytes:
    from app.core.config import settings

    path = getattr(settings, "INTEGRATION_MASTER_KEY_FILE", None) or os.environ.get("INTEGRATION_MASTER_KEY_FILE")
    if path:
        try:
            with open(path, "rb") as handle:
                raw = handle.read().strip()
        except FileNotFoundError as exc:
            raise AadhaarKeyMissing("Integration master key file is missing") from exc
    else:
        raw = (getattr(settings, "INTEGRATION_MASTER_KEY", None) or os.environ.get("INTEGRATION_MASTER_KEY") or "").strip().encode()
    if len(raw) < 32:
        raise AadhaarKeyMissing("Integration master key is not configured; Aadhaar cannot be stored")
    return raw


@lru_cache(maxsize=1)
def _keys() -> tuple[bytes, bytes]:
    raw = _master_key_bytes()
    return (hashlib.sha256(b"hms:aadhaar:enc:" + raw).digest(),
            hashlib.sha256(b"hms:aadhaar:mac:" + raw).digest())


def reset_key_cache() -> None:
    _keys.cache_clear()


def normalise(number: str) -> str:
    """Digits only. Callers validate the length (12) where the input comes from a person."""
    return _DIGITS.sub("", number or "")


def encrypt(number: str) -> str:
    digits = normalise(number)
    nonce = os.urandom(12)
    sealed = AESGCM(_keys()[0]).encrypt(nonce, digits.encode(), _AAD)
    return f"{_VERSION}:{base64.b64encode(nonce + sealed).decode('ascii')}"


def decrypt(token: str) -> str:
    version, _, body = (token or "").partition(":")
    if version != _VERSION or not body:
        raise ValueError("Unknown Aadhaar ciphertext format")
    blob = base64.b64decode(body)
    return AESGCM(_keys()[0]).decrypt(blob[:12], blob[12:], _AAD).decode()


def lookup_hash(number: str) -> str:
    return hmac.new(_keys()[1], normalise(number).encode(), hashlib.sha256).hexdigest()


def last4(number: str) -> str | None:
    digits = normalise(number)
    return digits[-4:] if len(digits) >= 4 else None
