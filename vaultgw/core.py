"""Gateway operations — the policy decisions, separate from any transport.

The HTTP admin server (:mod:`vaultgw.server`) and the CLI (:mod:`vaultgw.cli`)
both drive this class, so the rules live in exactly one place.
"""
from __future__ import annotations

import time
from typing import Optional

from . import tokens
from .config import Config
from .db import GatewayDB
from .policy import tier_allows, valid_tier
from .store_client import StoreClient, StoreError

IDENTITY_KINDS = ("human", "agent", "service")


def _bearer(header: Optional[str]) -> str:
    if not header:
        return ""
    parts = header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


class Gateway:
    def __init__(self, config: Config, db: Optional[GatewayDB] = None):
        self.config = config
        self.db = db or GatewayDB(config.db_path)
        self.pepper = tokens.load_or_create_pepper(config.pepper_file)
        self.store = StoreClient(config.store_socket, config.store_token_file)

    # -- store mirror ------------------------------------------------------ #
    def sync_entries(self) -> int:
        """Pull the store's entry metadata into the mirror. Returns the count."""
        entries = self.store.entries()
        return self.db.sync_entries(entries)

    def store_unlocked(self) -> bool:
        return self.store.unlocked()

    # -- enrollment (human path) ------------------------------------------- #
    def enroll(self, name: str, kind: str = "agent", tier: str = "agent",
               ttl: Optional[int] = None) -> str:
        """Create a principal and return its identity token (shown once)."""
        if not name:
            raise ValueError("name is required")
        if kind not in IDENTITY_KINDS:
            raise ValueError(f"kind must be one of {IDENTITY_KINDS}")
        if not valid_tier(tier):
            raise ValueError(f"invalid tier: {tier!r}")
        if self.db.principal(name):
            raise ValueError(f"principal already exists: {name}")
        token = tokens.mint_token(tokens.IDENTITY_PREFIX)
        expires_at = int(time.time()) + ttl if ttl else None
        self.db.add_principal(name, kind, tier,
                              tokens.token_hash(self.pepper, token), expires_at)
        self.db.audit("allow", "enroll", principal=name)
        return token

    def revoke(self, name: str) -> bool:
        ok = self.db.revoke_principal(name)
        if ok:
            self.db.audit("allow", "revoke", principal=name)
        return ok

    # -- authentication ---------------------------------------------------- #
    def authenticate(self, auth_header: Optional[str]) -> Optional[dict]:
        """Resolve an ``Authorization: Bearer vct_…`` header to a principal."""
        token = _bearer(auth_header)
        if not token.startswith(tokens.IDENTITY_PREFIX):
            return None
        row = self.db.principal_by_token_hash(
            tokens.token_hash(self.pepper, token))
        return row if self.db.principal_active(row) else None

    # -- control endpoints ------------------------------------------------- #
    def whoami(self, principal: dict) -> dict:
        return {
            "principal": principal["id"],
            "kind": principal["kind"],
            "tier": principal["tier"],
        }

    def mint(self, principal: dict, entry_name: str,
             ttl: Optional[int] = None) -> tuple[int, dict]:
        """Mint a capability placeholder for ``(principal, entry)``."""
        entry = self.db.get_entry(entry_name)
        if not entry:
            self.db.audit("deny", "not_found", principal=principal["id"],
                          entry=entry_name)
            return 404, {"error": "unknown entry"}
        if not tier_allows(principal["tier"], entry["tier_min"]):
            self.db.audit("deny", "tier", principal=principal["id"],
                          entry=entry_name, host=entry["host"])
            return 403, {"error": "insufficient tier"}
        if entry["needs_approval"]:
            # Approval flow lands in P3; until then it fails closed.
            self.db.audit("deny", "needs_approval", principal=principal["id"],
                          entry=entry_name, host=entry["host"])
            return 403, {"error": "approval required"}
        placeholder = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        expires_at = int(time.time()) + (ttl or self.config.token_ttl)
        self.db.add_capability(placeholder, entry_name, principal["id"],
                               expires_at, None)
        self.db.audit("allow", "mint", principal=principal["id"],
                      entry=entry_name, host=entry["host"])
        return 200, {
            "placeholder": placeholder,
            "entry": entry_name,
            "host": entry["host"],
            "expires_at": expires_at,
        }
