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
from .policy import host_allowed, tier_allows, valid_tier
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
        """Revoke an identity and purge everything it could still use."""
        ok = self.db.revoke_principal(name)
        if ok:
            self.db.purge_principal(name)
            self.db.audit("allow", "revoke", principal=name)
        return ok

    def revoke_capability(self, placeholder: str) -> bool:
        cap = self.db.capability(placeholder)
        ok = self.db.revoke_capability(placeholder)
        self.db.audit("allow" if ok else "deny", "revoke_token",
                      principal=(cap or {}).get("principal_id"),
                      entry=(cap or {}).get("entry_name"))
        return ok

    def purge_expired(self) -> dict:
        return self.db.purge_expired()

    # -- authentication ---------------------------------------------------- #
    def principal_by_token(self, token: Optional[str]) -> Optional[dict]:
        """Resolve a raw identity token to its active principal, or ``None``.

        The admin server takes the token from an ``Authorization: Bearer``
        header (:meth:`authenticate`); the proxy recovers the same token from
        either a Bearer or a Basic ``Proxy-Authorization`` header.
        """
        if not token or not token.startswith(tokens.IDENTITY_PREFIX):
            return None
        row = self.db.principal_by_token_hash(
            tokens.token_hash(self.pepper, token))
        return row if self.db.principal_active(row) else None

    def authenticate(self, auth_header: Optional[str]) -> Optional[dict]:
        """Resolve an ``Authorization: Bearer vct_…`` header to a principal."""
        return self.principal_by_token(_bearer(auth_header))

    # -- control endpoints ------------------------------------------------- #
    def whoami(self, principal: dict) -> dict:
        return {
            "principal": principal["id"],
            "kind": principal["kind"],
            "tier": principal["tier"],
        }

    def mint(self, principal: dict, entry_name: str,
             ttl: Optional[int] = None,
             uses: Optional[int] = None) -> tuple[int, dict]:
        """Mint a capability placeholder for ``(principal, entry)``.

        A ``needs_approval`` entry **is** mintable — the placeholder is inert
        until the proxy obtains a human approval at use time (§7). Only the
        tier gate applies here.
        """
        entry = self.db.get_entry(entry_name)
        if not entry:
            self.db.audit("deny", "not_found", principal=principal["id"],
                          entry=entry_name)
            return 404, {"error": "unknown entry"}
        if not tier_allows(principal["tier"], entry["tier_min"]):
            self.db.audit("deny", "tier", principal=principal["id"],
                          entry=entry_name, host=entry["host"])
            return 403, {"error": "insufficient tier"}
        placeholder = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        expires_at = int(time.time()) + (ttl or self.config.token_ttl)
        self.db.add_capability(placeholder, entry_name, principal["id"],
                               expires_at, uses)
        self.db.audit("allow", "mint", principal=principal["id"],
                      entry=entry_name, host=entry["host"])
        return 200, {
            "placeholder": placeholder,
            "entry": entry_name,
            "host": entry["host"],
            "expires_at": expires_at,
            "uses_left": uses,
            "needs_approval": bool(entry["needs_approval"]),
        }

    # -- use-time authorization (proxy path) ------------------------------- #
    def authorize_use(self, principal: dict, placeholder: str,
                      host: str) -> dict:
        """Decide whether ``principal`` may use ``placeholder`` toward ``host``.

        This re-implements the §7 substitution rule at *use* time — a
        placeholder minted for one host must not be replayable against another,
        and a token revoked/expired since minting must stop working. Returns
        ``{decision, reason, entry}`` with ``decision`` one of
        ``allow | deny | hold``; anything not fully satisfied is ``deny`` (fail
        closed).
        """
        cap = self.db.capability(placeholder)
        if not cap:
            return {"decision": "deny", "reason": "unknown_placeholder",
                    "entry": None}
        entry_name = cap["entry_name"]
        if cap["principal_id"] != principal["id"]:
            return {"decision": "deny", "reason": "foreign_placeholder",
                    "entry": entry_name}
        if not self.db.capability_valid(cap):
            return {"decision": "deny", "reason": "expired_placeholder",
                    "entry": entry_name}
        entry = self.db.get_entry(entry_name)
        if not entry:
            return {"decision": "deny", "reason": "unknown_entry",
                    "entry": entry_name}
        if not tier_allows(principal["tier"], entry["tier_min"]):
            return {"decision": "deny", "reason": "tier", "entry": entry_name}
        if not host_allowed(entry["host"], host):
            return {"decision": "deny", "reason": "host_mismatch",
                    "entry": entry_name}
        if entry["needs_approval"]:
            approval = self.db.active_approval(principal["id"], entry_name)
            if approval and approval["decision"] == "allow":
                return {"decision": "allow", "reason": "approved",
                        "entry": entry_name, "approval": approval["id"]}
            if approval and approval["decision"] == "deny":
                return {"decision": "deny", "reason": "approval_denied",
                        "entry": entry_name}
            # No decision yet: the caller holds the request (non-blocking) and
            # asks a human; the agent retries once an allow exists.
            return {"decision": "hold", "reason": "needs_approval",
                    "entry": entry_name}
        return {"decision": "allow", "reason": "ok", "entry": entry_name}

    # -- approvals (held requests, §7) ------------------------------------- #
    def request_approval(self, principal: dict, entry: dict, method: str,
                         host: str, path: str) -> dict:
        """Open (or reuse) a held request for a human to decide."""
        pending = self.db.open_pending(
            principal["id"], entry["name"], method, host, path,
            self.config.approval_timeout)
        self.db.audit("hold", "needs_approval", principal=principal["id"],
                      entry=entry["name"], host=host)
        return pending

    def decide_approval(self, pending_id: str, decision: str) -> tuple[int, dict]:
        """Record a human decision on a held request."""
        row = self.db.pending(pending_id)
        if not row:
            return 404, {"error": "unknown approval"}
        if not self.db.decide_pending(pending_id, decision):
            return 409, {"error": "approval already decided or expired"}
        self.db.audit(decision, f"approval_{decision}",
                      principal=row["principal_id"], entry=row["entry_name"],
                      host=row["host"])
        return 200, {"id": pending_id, "decision": decision}

    def pending_approvals(self) -> list:
        return self.db.list_open_pending()

    def materialize(self, entry_name: str,
                    request_id: Optional[str] = None
                    ) -> tuple[Optional[str], Optional[str]]:
        """Fetch the plaintext for ``entry_name``; returns ``(value, error)``.

        ``request_id`` is forwarded to the store so its ``materialize`` audit
        record correlates with the gateway's (§10). The value is returned to the
        caller and must never be logged. A locked or unreachable store yields
        ``(None, reason)`` — the caller fails closed.
        """
        try:
            status, payload = self.store.materialize(entry_name, request_id)
        except StoreError as exc:
            return None, f"store_unreachable: {exc}"
        if status == 200 and isinstance(payload.get("value"), str):
            return payload["value"], None
        return None, str(payload.get("error") or f"store_{status}")
