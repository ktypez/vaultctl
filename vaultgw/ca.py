"""MITM certificate authority for the forward proxy (``docs/gateway.md`` §11).

The CA private key is a gateway secret (0600, inside a 0700 directory); the
public certificate is distributed **into an agent sandbox's trust store only** —
never host-wide. This module creates the CA on demand and exposes the public
cert for export. It needs mitmproxy, like the proxy itself, and imports it
lazily so the rest of the package works without it.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

CA_BASENAME = "mitmproxy"
CA_KEY_FILE = f"{CA_BASENAME}-ca.pem"        # key + cert, 0600
CA_CERT_FILE = f"{CA_BASENAME}-ca-cert.pem"  # public cert only
CA_KEY_SIZE = 2048

__all__ = ["ensure_ca", "cert_path", "cert_pem"]


def ensure_ca(ca_dir: str, key_size: int = CA_KEY_SIZE) -> str:
    """Create the CA under ``ca_dir`` if absent; return the cert path.

    The directory is forced to 0700 and both the key bundle and the public
    certificate get tight modes (0600 / 0644) so the private key is never
    group- or world-readable.
    """
    from mitmproxy import certs

    path = Path(ca_dir)
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass

    key_file = path / CA_KEY_FILE
    if not key_file.exists():
        certs.CertStore.create_store(path, CA_BASENAME, key_size=key_size,
                                     organization="vaultgw", cn="vaultgw proxy CA")
    for name, mode in ((CA_KEY_FILE, 0o600), (CA_CERT_FILE, 0o644)):
        try:
            os.chmod(path / name, mode)
        except OSError:
            pass
    return str(path / CA_CERT_FILE)


def cert_path(ca_dir: str) -> Optional[str]:
    """Return the public cert path if the CA exists, else ``None``."""
    candidate = os.path.join(ca_dir, CA_CERT_FILE)
    return candidate if os.path.exists(candidate) else None


def cert_pem(ca_dir: str) -> Optional[bytes]:
    """Return the public certificate PEM bytes, or ``None`` if no CA yet."""
    candidate = cert_path(ca_dir)
    if not candidate:
        return None
    with open(candidate, "rb") as f:
        return f.read()
