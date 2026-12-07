"""Gateway configuration, resolved from the environment.

Every path can be overridden with a ``VAULTGW_*`` variable (see
``vaultctl/docs/gateway.md`` §15). Defaults follow the XDG-ish layout used by
the store so a single ``deploy.sh`` keeps both in one service root.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

HOME = os.path.expanduser("~")
_DATA = os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share"))
_CONFIG = os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config"))
_VAULT_DATA = os.environ.get(
    "VAULT_DATA_DIR", os.path.join(HOME, ".local", "share", "vaultctl", "data"))


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Config:
    db_path: str
    pepper_file: str
    store_socket: str
    store_token_file: str
    ca_dir: str
    admin_host: str = "127.0.0.1"
    admin_port: int = 8790
    agent_host: str = "127.0.0.1"
    agent_port: int = 8789
    token_ttl: int = 3600
    approval_timeout: int = 180
    allow_hosts: str = ""          # extra proxy egress hosts (comma list, globs)
    envelope_key_file: str = ""    # X25519 private key for v2 envelopes (§4.1)
    envelope_prefer: bool = True   # use a local envelope before the store

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            db_path=_env("VAULTGW_DB", os.path.join(_DATA, "vaultgw", "gateway.db")),
            pepper_file=_env("VAULTGW_PEPPER_FILE",
                             os.path.join(_CONFIG, "vaultgw", "pepper")),
            store_socket=_env("VAULTGW_STORE_SOCKET",
                              os.path.join(_VAULT_DATA, "internal.sock")),
            store_token_file=_env("VAULTGW_STORE_TOKEN_FILE",
                                  os.path.join(_VAULT_DATA, "internal.token")),
            ca_dir=_env("VAULTGW_CA_DIR", os.path.join(_DATA, "vaultgw", "ca")),
            admin_host=_env("VAULTGW_ADMIN_HOST", "127.0.0.1"),
            admin_port=int(_env("VAULTGW_ADMIN_PORT", "8790")),
            agent_host=_env("VAULTGW_AGENT_HOST", "127.0.0.1"),
            agent_port=int(_env("VAULTGW_AGENT_PORT", "8789")),
            token_ttl=int(_env("VAULTGW_TOKEN_TTL", "3600")),
            approval_timeout=int(_env("VAULTGW_APPROVAL_TIMEOUT", "180")),
            allow_hosts=_env("VAULTGW_ALLOW_HOSTS", ""),
            envelope_key_file=_env(
                "VAULTGW_ENVELOPE_KEY_FILE",
                os.path.join(_CONFIG, "vaultgw", "envelope.key")),
            envelope_prefer=_env("VAULTGW_ENVELOPE_PREFER", "1").lower()
            in ("1", "true", "yes"),
        )
