"""Token minting and hashing.

Two token kinds, deliberately distinct (``docs/gateway.md`` §6):

* identity token ``vct_…``  — authentication ("who is this caller?")
* capability placeholder ``vlt_…`` — authorization for one ``(principal, entry)``

Both are opaque, ≥128-bit random and individually revocable. Only the *hash*
is ever stored: ``token_hash = HMAC-SHA256(pepper, token)``. Stealing the
gateway database therefore yields no live token.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

IDENTITY_PREFIX = "vct_"
CAPABILITY_PREFIX = "vlt_"
_TOKEN_BYTES = 32          # 32 bytes -> ~43 urlsafe chars, ~256 bits
_PEPPER_BYTES = 32

__all__ = [
    "IDENTITY_PREFIX", "CAPABILITY_PREFIX",
    "mint_token", "token_hash", "verify_token", "load_or_create_pepper",
]


def mint_token(prefix: str) -> str:
    """Return a fresh opaque token, e.g. ``vct_ab12…``."""
    if prefix not in (IDENTITY_PREFIX, CAPABILITY_PREFIX):
        raise ValueError(f"unknown token prefix: {prefix!r}")
    return prefix + secrets.token_urlsafe(_TOKEN_BYTES)


def token_hash(pepper: bytes, token: str) -> str:
    """HMAC-SHA256(pepper, token) as hex — the only form we persist."""
    return hmac.new(pepper, token.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_token(pepper: bytes, token: str, expected_hash: str) -> bool:
    """Constant-time check of a presented token against a stored hash."""
    if not token or not expected_hash:
        return False
    return hmac.compare_digest(token_hash(pepper, token), expected_hash)


def load_or_create_pepper(path: str) -> bytes:
    """Return the 32-byte HMAC pepper, creating a 0600 hex file if missing."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        if raw:
            pepper = bytes.fromhex(raw)
            if len(pepper) >= 16:
                return pepper
    except (OSError, ValueError):
        pass
    pepper = secrets.token_bytes(_PEPPER_BYTES)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(pepper.hex() + "\n")
    return pepper
