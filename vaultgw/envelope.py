"""v2 envelope re-wrap codec (``docs/gateway.md`` §4.1).

In v1 the gateway pulls a plaintext from the store on every use, so the store
must stay unlocked and reachable. In v2 the store re-encrypts each entry under
the **gateway's** public key while a human has it open, and the store can then
be relocked or taken offline; the gateway alone can open the envelopes.

This module is the gateway half of the codec: it owns the X25519 keypair and
*unwraps*. The store half (``vaultctl/app.py``) only ever sees the **public**
key and *wraps*, so a compromise of the store after re-wrap cannot decrypt the
envelopes.

Blob layout (all big-endian-free raw bytes)::

    version(1) || ephemeral_pub(32) || nonce(12) || AES-256-GCM ciphertext

The ECDH shared secret is run through HKDF-SHA256 with a fixed ``info`` string;
the ephemeral public key is authenticated as the GCM AAD. A fresh ephemeral key
per envelope means the recipient's static key is never used directly as an
encryption key.
"""
from __future__ import annotations

import os
import secrets
from typing import Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = 0x01
INFO = b"vaultgw-envelope-v1"
NONCE_LEN = 12
KEY_LEN = 32
_HDR = 1 + 32 + NONCE_LEN  # version + ephemeral pub + nonce

__all__ = [
    "generate_keypair", "public_from_private", "load_or_create_keypair",
    "wrap", "unwrap", "VERSION",
]


def generate_keypair() -> tuple[bytes, bytes]:
    """Return ``(private_raw32, public_raw32)`` for a fresh X25519 key."""
    priv = X25519PrivateKey.generate()
    return _priv_bytes(priv), _pub_bytes(priv.public_key())


def public_from_private(private_raw: bytes) -> bytes:
    return _pub_bytes(X25519PrivateKey.from_private_bytes(private_raw).public_key())


def load_or_create_keypair(path: str) -> tuple[bytes, bytes]:
    """Load the gateway envelope private key, creating it ``0600`` if missing."""
    try:
        with open(path, "rb") as f:
            private = f.read()
        if len(private) == 32:
            return private, public_from_private(private)
        # Wrong length: refuse rather than silently rotate (would strand
        # existing envelopes under a key we no longer have).
        raise ValueError(f"envelope key {path!r} is not 32 bytes")
    except FileNotFoundError:
        pass
    private, public = generate_keypair()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, private)
    finally:
        os.close(fd)
    return private, public


def _priv_bytes(priv: X25519PrivateKey) -> bytes:
    return priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption())


def _pub_bytes(pub: X25519PublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw,
                            serialization.PublicFormat.Raw)


def _derive(shared: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=None,
                info=INFO).derive(shared)


def wrap(public_raw: bytes, plaintext: bytes) -> bytes:
    """Encrypt ``plaintext`` to ``public_raw``. Used by the store (and tests)."""
    ephemeral = X25519PrivateKey.generate()
    ephemeral_pub = _pub_bytes(ephemeral.public_key())
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(public_raw))
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = AESGCM(_derive(shared)).encrypt(nonce, plaintext, ephemeral_pub)
    return bytes([VERSION]) + ephemeral_pub + nonce + ct


def unwrap(private_raw: bytes, blob: bytes) -> bytes:
    """Decrypt an envelope produced by :func:`wrap`. Raises on tampering."""
    if not blob or blob[0] != VERSION:
        raise ValueError("bad envelope version")
    if len(blob) < _HDR:
        raise ValueError("truncated envelope")
    ephemeral_pub = blob[1:33]
    nonce = blob[33:33 + NONCE_LEN]
    ct = blob[33 + NONCE_LEN:]
    shared = X25519PrivateKey.from_private_bytes(private_raw).exchange(
        X25519PublicKey.from_public_bytes(ephemeral_pub))
    return AESGCM(_derive(shared)).decrypt(nonce, ct, ephemeral_pub)