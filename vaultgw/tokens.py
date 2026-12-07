"""Token minting and hashing.

Two token kinds, deliberately distinct (``docs/gateway.md`` §6):

* identity token ``vct_…``  — authentication ("who is this caller?")
* capability placeholder ``vlt_…`` — authorization for one ``(principal, entry)``

Both are opaque, ≥128-bit random and individually revocable. Only the *hash*
is ever stored: ``token_hash = HMAC-SHA256(pepper, token)``. Stealing the
gateway database therefore yields no live token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets

IDENTITY_PREFIX = "vct_"
CAPABILITY_PREFIX = "vlt_"
_TOKEN_BYTES = 32          # 32 bytes -> ~43 urlsafe chars, ~256 bits
_PEPPER_BYTES = 32

# token_urlsafe(32) is 43 chars of [A-Za-z0-9_-]; require >=20 so a scan cannot
# match a short accidental string, without pinning the exact mint length.
_TOKEN_RES = {
    IDENTITY_PREFIX: re.compile(rb"vct_[A-Za-z0-9_\-]{20,}"),
    CAPABILITY_PREFIX: re.compile(rb"vlt_[A-Za-z0-9_\-]{20,}"),
}

__all__ = [
    "IDENTITY_PREFIX", "CAPABILITY_PREFIX",
    "mint_token", "token_hash", "verify_token", "load_or_create_pepper",
    "find_tokens", "token_from_proxy_auth",
]


def token_from_proxy_auth(header) -> str | None:
    """Recover a token from a ``Proxy-Authorization`` header value.

    Accepts ``Bearer <token>`` and the ``Basic base64(<token>:)`` form that
    curl and most HTTP clients send for a proxy userinfo URL
    (``http://vct_…@127.0.0.1:8789``). Returns ``None`` if nothing parses.
    """
    if not header:
        return None
    scheme, _, rest = str(header).partition(" ")
    rest = rest.strip()
    if scheme.lower() == "bearer":
        return rest or None
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(rest + "===").decode("utf-8", "replace")
        except Exception:
            return None
        return decoded.split(":", 1)[0] or None
    return None


def find_tokens(data, prefix: str = CAPABILITY_PREFIX) -> set:
    """Return every token of ``prefix`` appearing in ``data``.

    ``data`` may be ``bytes`` or ``str``. Used by the gateway to discover
    placeholders in a request without a per-entry map.
    """
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogateescape")
    rx = _TOKEN_RES.get(prefix)
    if rx is None:
        raise ValueError(f"unknown token prefix: {prefix!r}")
    return {m.group(0).decode("ascii") for m in rx.finditer(data)}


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
