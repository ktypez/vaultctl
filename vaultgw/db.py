"""Gateway state — SQLite schema and accessors (``docs/gateway.md`` §5).

Holds principals, a metadata-only mirror of the store's entries, capability
placeholders (hashed), held approvals, and an audit trail. It **never** holds a
secret value. The connection is opened with ``check_same_thread=False`` and all
access is serialized by a lock, so the admin server's worker threads can share
one instance.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import time
from typing import Iterable, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS principals (
  id          TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,              -- human | agent | service
  tier        TEXT NOT NULL,              -- trusted | agent | service | none
  token_hash  TEXT NOT NULL,              -- HMAC-SHA256(pepper, token)
  expires_at  INTEGER,                    -- NULL = no expiry
  created_at  INTEGER NOT NULL,
  revoked_at  INTEGER
);

CREATE TABLE IF NOT EXISTS entries (
  name           TEXT PRIMARY KEY,
  host           TEXT,
  tier_min       TEXT NOT NULL,
  needs_approval INTEGER NOT NULL DEFAULT 0,
  updated_at     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tokens (
  placeholder  TEXT PRIMARY KEY,
  entry_name   TEXT NOT NULL REFERENCES entries(name),
  principal_id TEXT NOT NULL REFERENCES principals(id),
  expires_at   INTEGER NOT NULL,
  uses_left    INTEGER,                   -- NULL = unlimited
  created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS pending (
  id           TEXT PRIMARY KEY,
  principal_id TEXT NOT NULL,
  entry_name   TEXT NOT NULL,
  method       TEXT, host TEXT, path TEXT,
  created_at   INTEGER NOT NULL,
  expires_at   INTEGER NOT NULL,
  decision     TEXT,                      -- NULL (waiting) | allow | deny
  decided_at   INTEGER,                   -- when a human decided
  consumed_at  INTEGER                    -- when an allow was used
);

CREATE TABLE IF NOT EXISTS envelopes (        -- v2: entries re-wrapped to the
  name        TEXT PRIMARY KEY,               -- gateway's X25519 key (§4.1)
  blob        BLOB NOT NULL,
  updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
  ts          INTEGER NOT NULL,
  request_id  TEXT,
  principal   TEXT,
  entry       TEXT,
  host        TEXT,
  decision    TEXT,                       -- allow | deny | hold
  reason      TEXT
);

CREATE INDEX IF NOT EXISTS idx_tokens_principal ON tokens(principal_id);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
"""


def _now() -> int:
    return int(time.time())


class GatewayDB:
    def __init__(self, path: str):
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Additive migrations for databases created by an earlier phase."""
        cols = {r["name"] for r in self._conn.execute(
            "PRAGMA table_info(pending)").fetchall()}
        for name, ddl in (("decided_at", "INTEGER"), ("consumed_at", "INTEGER")):
            if name not in cols:
                self._conn.execute(f"ALTER TABLE pending ADD COLUMN {name} {ddl}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- low level --------------------------------------------------------- #
    def _exec(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cur

    def _one(self, sql: str, params: Iterable = ()) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, params: Iterable = ()) -> list:
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    # -- principals -------------------------------------------------------- #
    def add_principal(self, name: str, kind: str, tier: str, token_hash: str,
                      expires_at: Optional[int] = None) -> None:
        self._exec(
            "INSERT INTO principals (id, kind, tier, token_hash, expires_at, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (name, kind, tier, token_hash, expires_at, _now()),
        )

    def principal(self, name: str) -> Optional[dict]:
        return self._one("SELECT * FROM principals WHERE id = ?", (name,))

    def principal_by_token_hash(self, token_hash: str) -> Optional[dict]:
        return self._one("SELECT * FROM principals WHERE token_hash = ?",
                         (token_hash,))

    def list_principals(self) -> list:
        return self._all("SELECT * FROM principals ORDER BY id")

    def revoke_principal(self, name: str) -> bool:
        cur = self._exec(
            "UPDATE principals SET revoked_at = ?"
            " WHERE id = ? AND revoked_at IS NULL",
            (_now(), name),
        )
        return cur.rowcount > 0

    def principal_active(self, row: Optional[dict]) -> bool:
        if not row or row.get("revoked_at"):
            return False
        exp = row.get("expires_at")
        return exp is None or exp > _now()

    # -- entries (metadata mirror) ----------------------------------------- #
    def upsert_entry(self, name: str, host: Optional[str], tier_min: str,
                     needs_approval: bool = False) -> None:
        self._exec(
            "INSERT INTO entries (name, host, tier_min, needs_approval, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(name) DO UPDATE SET"
            " host=excluded.host, tier_min=excluded.tier_min,"
            " needs_approval=excluded.needs_approval, updated_at=excluded.updated_at",
            (name, host, tier_min, 1 if needs_approval else 0, _now()),
        )

    def sync_entries(self, entries: Iterable[dict]) -> int:
        """Mirror the store's entry list exactly (upsert + delete vanished)."""
        names = []
        for e in entries:
            self.upsert_entry(
                e["name"], e.get("host"), e.get("tier_min") or "agent",
                bool(e.get("needs_approval")),
            )
            names.append(e["name"])
        with self._lock:
            if names:
                placeholders = ",".join("?" * len(names))
                cur = self._conn.execute(
                    f"DELETE FROM entries WHERE name NOT IN ({placeholders})",
                    tuple(names))
            else:
                cur = self._conn.execute("DELETE FROM entries")
            self._conn.commit()
        return len(names)

    def get_entry(self, name: str) -> Optional[dict]:
        return self._one("SELECT * FROM entries WHERE name = ?", (name,))

    def list_entries(self) -> list:
        return self._all("SELECT * FROM entries ORDER BY name")

    # -- capability placeholders ------------------------------------------- #
    def add_capability(self, placeholder: str, entry_name: str, principal_id: str,
                       expires_at: int, uses_left: Optional[int] = None) -> None:
        self._exec(
            "INSERT INTO tokens (placeholder, entry_name, principal_id,"
            " expires_at, uses_left, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (placeholder, entry_name, principal_id, expires_at, uses_left, _now()),
        )

    def capability(self, placeholder: str) -> Optional[dict]:
        return self._one("SELECT * FROM tokens WHERE placeholder = ?",
                         (placeholder,))

    def list_capabilities(self, principal_id: Optional[str] = None) -> list:
        if principal_id:
            return self._all(
                "SELECT * FROM tokens WHERE principal_id = ? ORDER BY created_at",
                (principal_id,))
        return self._all("SELECT * FROM tokens ORDER BY created_at")

    def revoke_capability(self, placeholder: str) -> bool:
        cur = self._exec("DELETE FROM tokens WHERE placeholder = ?", (placeholder,))
        return cur.rowcount > 0

    def capability_valid(self, row: Optional[dict]) -> bool:
        if not row:
            return False
        if row["expires_at"] <= _now():
            return False
        uses = row.get("uses_left")
        return uses is None or uses > 0

    def consume_capability(self, placeholder: str) -> bool:
        """Decrement a limited capability. Returns False if exhausted."""
        with self._lock:
            row = self._conn.execute(
                "SELECT uses_left FROM tokens WHERE placeholder = ?",
                (placeholder,)).fetchone()
            if not row:
                return False
            uses = row["uses_left"]
            if uses is None:
                return True
            if uses <= 0:
                return False
            self._conn.execute(
                "UPDATE tokens SET uses_left = uses_left - 1 WHERE placeholder = ?",
                (placeholder,))
            self._conn.commit()
            return True

    def purge_principal(self, principal_id: str) -> None:
        """Delete a revoked principal's capabilities and pending approvals."""
        with self._lock:
            self._conn.execute("DELETE FROM tokens WHERE principal_id = ?",
                               (principal_id,))
            self._conn.execute("DELETE FROM pending WHERE principal_id = ?",
                               (principal_id,))
            self._conn.commit()

    def purge_expired(self) -> dict:
        """Drop expired capabilities and stale approvals. Returns counts."""
        now = _now()
        with self._lock:
            caps = self._conn.execute(
                "DELETE FROM tokens WHERE expires_at <= ?", (now,)).rowcount
            pend = self._conn.execute(
                "DELETE FROM pending WHERE expires_at <= ?", (now,)).rowcount
            self._conn.commit()
        return {"capabilities": caps, "pending": pend}

    # -- v2 envelopes (offline store) -------------------------------------- #
    def put_envelope(self, name: str, blob: bytes) -> None:
        self._exec(
            "INSERT INTO envelopes (name, blob, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(name) DO UPDATE SET"
            " blob=excluded.blob, updated_at=excluded.updated_at",
            (name, sqlite3.Binary(blob), _now()))

    def get_envelope(self, name: str) -> Optional[dict]:
        return self._one("SELECT * FROM envelopes WHERE name = ?", (name,))

    def list_envelopes(self) -> list:
        """Metadata only — the blob stays out of listings/logs."""
        return self._all(
            "SELECT name, updated_at, length(blob) AS size"
            " FROM envelopes ORDER BY name")

    def drop_envelope(self, name: str) -> bool:
        cur = self._exec("DELETE FROM envelopes WHERE name = ?", (name,))
        return cur.rowcount > 0

    def clear_envelopes(self) -> int:
        cur = self._exec("DELETE FROM envelopes", ())
        return cur.rowcount

    # -- approvals (held requests) ----------------------------------------- #
    def open_pending(self, principal_id: str, entry_name: str, method: str,
                     host: str, path: str, ttl: int) -> dict:
        """Return the open approval for this pair, creating one if needed.

        A previously-decided, unconsumed row is returned as-is (so a retry sees
        an allow/deny); otherwise an undecided row is reused, so an agent that
        retries while waiting does not spawn duplicates.
        """
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pending WHERE principal_id = ? AND entry_name = ?"
                " AND consumed_at IS NULL AND expires_at > ?"
                " ORDER BY created_at DESC LIMIT 1",
                (principal_id, entry_name, now)).fetchone()
            if row:
                return dict(row)
            pid = secrets.token_hex(8)
            self._conn.execute(
                "INSERT INTO pending (id, principal_id, entry_name, method, host,"
                " path, created_at, expires_at, decision, decided_at, consumed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL)",
                (pid, principal_id, entry_name, method, host, path, now,
                 now + max(1, int(ttl))))
            self._conn.commit()
            return dict(self._conn.execute(
                "SELECT * FROM pending WHERE id = ?", (pid,)).fetchone())

    def pending(self, pending_id: str) -> Optional[dict]:
        return self._one("SELECT * FROM pending WHERE id = ?", (pending_id,))

    def list_pending(self, active_only: bool = True) -> list:
        if active_only:
            return self._all(
                "SELECT * FROM pending WHERE consumed_at IS NULL"
                " AND expires_at > ? ORDER BY created_at DESC", (_now(),))
        return self._all(
            "SELECT * FROM pending ORDER BY created_at DESC")

    def list_open_pending(self) -> list:
        """Awaiting a human: undecided, unused and unexpired."""
        return self._all(
            "SELECT * FROM pending WHERE decision IS NULL"
            " AND consumed_at IS NULL AND expires_at > ?"
            " ORDER BY created_at DESC", (_now(),))

    def decide_pending(self, pending_id: str, decision: str) -> bool:
        """Record a human decision on an open, unexpired approval."""
        if decision not in ("allow", "deny"):
            raise ValueError("decision must be allow or deny")
        now = _now()
        cur = self._exec(
            "UPDATE pending SET decision = ?, decided_at = ?"
            " WHERE id = ? AND decision IS NULL AND consumed_at IS NULL"
            " AND expires_at > ?",
            (decision, now, pending_id, now))
        return cur.rowcount > 0

    def active_approval(self, principal_id: str, entry_name: str) -> Optional[dict]:
        """The latest decided, unconsumed, unexpired approval for a pair."""
        return self._one(
            "SELECT * FROM pending WHERE principal_id = ? AND entry_name = ?"
            " AND decision IS NOT NULL AND consumed_at IS NULL AND expires_at > ?"
            " ORDER BY created_at DESC LIMIT 1",
            (principal_id, entry_name, _now()))

    def consume_approval(self, principal_id: str, entry_name: str) -> bool:
        """Mark an allow as used so a single approval authorizes one request."""
        cur = self._exec(
            "UPDATE pending SET consumed_at = ?"
            " WHERE principal_id = ? AND entry_name = ? AND decision = 'allow'"
            " AND consumed_at IS NULL AND expires_at > ?",
            (_now(), principal_id, entry_name, _now()))
        return cur.rowcount > 0

    # -- audit ------------------------------------------------------------- #
    def audit(self, decision: str, reason: str, principal: Optional[str] = None,
              entry: Optional[str] = None, host: Optional[str] = None,
              request_id: Optional[str] = None) -> None:
        self._exec(
            "INSERT INTO audit (ts, request_id, principal, entry, host, decision, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_now(), request_id, principal, entry, host, decision, reason),
        )

    def recent_audit(self, limit: int = 100) -> list:
        return self._all(
            "SELECT * FROM audit ORDER BY ts DESC, rowid DESC LIMIT ?", (limit,))
