"""Tests for the gateway skeleton (docs/gateway.md §4.2, §5, §6, §7).

Run with: python -m unittest discover -s tests
"""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest

from vaultgw import tokens
from vaultgw.cli import enroll_guard
from vaultgw.config import Config
from vaultgw.core import Gateway
from vaultgw.db import GatewayDB
from vaultgw.policy import tier_allows
from vaultgw.server import make_server


def make_config(tmp, **over) -> Config:
    cfg = Config(
        db_path=os.path.join(tmp, "gateway.db"),
        pepper_file=os.path.join(tmp, "pepper"),
        store_socket=os.path.join(tmp, "internal.sock"),
        store_token_file=os.path.join(tmp, "internal.token"),
        ca_dir=os.path.join(tmp, "ca"),
        admin_port=0,
    )
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


class TokenTests(unittest.TestCase):
    def test_mint_prefixes_and_entropy(self):
        ident = tokens.mint_token(tokens.IDENTITY_PREFIX)
        cap = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        self.assertTrue(ident.startswith("vct_"))
        self.assertTrue(cap.startswith("vlt_"))
        self.assertGreater(len(ident), 40)
        self.assertNotEqual(ident, tokens.mint_token(tokens.IDENTITY_PREFIX))

    def test_unknown_prefix_rejected(self):
        with self.assertRaises(ValueError):
            tokens.mint_token("xxx_")

    def test_hash_is_keyed_and_verifiable(self):
        pepper = b"a" * 32
        token = tokens.mint_token(tokens.IDENTITY_PREFIX)
        digest = tokens.token_hash(pepper, token)
        self.assertNotIn(token, digest)
        self.assertTrue(tokens.verify_token(pepper, token, digest))
        self.assertFalse(tokens.verify_token(pepper, token + "x", digest))
        # a different pepper must not verify the same token
        self.assertFalse(tokens.verify_token(b"b" * 32, token, digest))

    def test_pepper_file_created_0600_and_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "pepper")
            first = tokens.load_or_create_pepper(path)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(len(first), 32)
            self.assertEqual(tokens.load_or_create_pepper(path), first)


class PolicyTests(unittest.TestCase):
    def test_tier_ordering(self):
        self.assertTrue(tier_allows("trusted", "agent"))
        self.assertTrue(tier_allows("agent", "agent"))
        self.assertFalse(tier_allows("agent", "trusted"))
        self.assertFalse(tier_allows("service", "agent"))
        self.assertTrue(tier_allows("agent", "service"))
        self.assertFalse(tier_allows("none", "service"))

    def test_unknown_tier_denied(self):
        self.assertFalse(tier_allows("agent", "bogus"))
        self.assertFalse(tier_allows("bogus", "none"))


class DBTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = GatewayDB(os.path.join(self.tmp.name, "gw.db"))

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_principals_roundtrip_and_revoke(self):
        self.db.add_principal("t3-agent", "agent", "agent", "hash-a")
        self.db.add_principal("hermes", "service", "service", "hash-b")
        self.assertEqual(self.db.principal("t3-agent")["tier"], "agent")
        self.assertTrue(self.db.principal_active(self.db.principal("t3-agent")))
        self.assertEqual(
            self.db.principal_by_token_hash("hash-b")["id"], "hermes")

        self.assertTrue(self.db.revoke_principal("t3-agent"))
        self.assertFalse(self.db.principal_active(self.db.principal("t3-agent")))
        self.assertFalse(self.db.revoke_principal("t3-agent"))  # already revoked
        self.assertEqual(len(self.db.list_principals()), 2)

    def test_entries_mirror_upserts_and_deletes(self):
        self.db.sync_entries([
            {"name": "A", "host": "a.example", "tier_min": "agent"},
            {"name": "B", "host": "b.example", "tier_min": "service",
             "needs_approval": True},
        ])
        self.assertEqual(len(self.db.list_entries()), 2)
        self.assertTrue(self.db.get_entry("B")["needs_approval"])
        # a later sync drops vanished entries and updates the rest
        self.db.sync_entries([{"name": "A", "host": "a2.example",
                               "tier_min": "trusted"}])
        self.assertEqual([e["name"] for e in self.db.list_entries()], ["A"])
        self.assertEqual(self.db.get_entry("A")["host"], "a2.example")

    def test_capability_lifecycle(self):
        self.db.sync_entries([{"name": "A", "host": "a.example",
                               "tier_min": "agent"}])
        self.db.add_principal("p", "agent", "agent", "h")
        self.db.add_capability("vlt_x", "A", "p", int(time.time()) + 60, uses_left=2)
        row = self.db.capability("vlt_x")
        self.assertTrue(self.db.capability_valid(row))
        self.assertTrue(self.db.consume_capability("vlt_x"))
        self.assertTrue(self.db.consume_capability("vlt_x"))
        self.assertFalse(self.db.consume_capability("vlt_x"))  # exhausted
        self.assertFalse(self.db.capability_valid(self.db.capability("vlt_x")))

    def test_expired_capability_is_invalid(self):
        self.db.sync_entries([{"name": "A", "tier_min": "agent"}])
        self.db.add_principal("p", "agent", "agent", "h")
        self.db.add_capability("vlt_y", "A", "p", int(time.time()) - 1)
        self.assertFalse(self.db.capability_valid(self.db.capability("vlt_y")))


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_config(self.tmp.name)
        self.gw = Gateway(self.cfg)
        self.gw.db.sync_entries([
            {"name": "OPENROUTER_KEY", "host": "openrouter.ai", "tier_min": "agent"},
            {"name": "DANGEROUS", "host": "api.example", "tier_min": "agent",
             "needs_approval": True},
            {"name": "TRUSTED_ONLY", "host": "t.example", "tier_min": "trusted"},
        ])

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def test_enroll_then_authenticate(self):
        token = self.gw.enroll("t3-agent", kind="agent", tier="agent")
        self.assertTrue(token.startswith("vct_"))
        # the plaintext token is never stored — only its hash
        row = self.gw.db.principal("t3-agent")
        self.assertNotEqual(row["token_hash"], token)
        principal = self.gw.authenticate(f"Bearer {token}")
        self.assertEqual(principal["id"], "t3-agent")
        self.assertIsNone(self.gw.authenticate("Bearer nope"))
        self.assertIsNone(self.gw.authenticate(None))

    def test_duplicate_and_bad_enroll(self):
        self.gw.enroll("a")
        with self.assertRaises(ValueError):
            self.gw.enroll("a")
        with self.assertRaises(ValueError):
            self.gw.enroll("b", tier="bogus")
        with self.assertRaises(ValueError):
            self.gw.enroll("c", kind="robot")

    def test_revoked_identity_no_longer_authenticates(self):
        token = self.gw.enroll("t3-agent")
        self.gw.revoke("t3-agent")
        self.assertIsNone(self.gw.authenticate(f"Bearer {token}"))

    def test_mint_allowed_for_sufficient_tier(self):
        self.gw.enroll("t3-agent", kind="agent", tier="agent")
        principal = self.gw.db.principal("t3-agent")
        status, body = self.gw.mint(principal, "OPENROUTER_KEY")
        self.assertEqual(status, 200)
        self.assertTrue(body["placeholder"].startswith("vlt_"))
        self.assertEqual(body["host"], "openrouter.ai")
        self.assertTrue(self.gw.db.capability_valid(
            self.gw.db.capability(body["placeholder"])))

    def test_mint_denied_for_insufficient_tier(self):
        self.gw.enroll("guest", kind="agent", tier="service")
        principal = self.gw.db.principal("guest")
        status, body = self.gw.mint(principal, "OPENROUTER_KEY")  # needs agent
        self.assertEqual(status, 403)
        self.assertNotIn("placeholder", body)

    def test_mint_denied_for_unknown_entry(self):
        self.gw.enroll("t3-agent", tier="agent")
        principal = self.gw.db.principal("t3-agent")
        status, _ = self.gw.mint(principal, "MISSING")
        self.assertEqual(status, 404)

    def test_mint_allowed_when_approval_required(self):
        # P3: the placeholder is mintable but inert; approval is enforced at
        # use time by the proxy (see test_gateway_p3).
        self.gw.enroll("t3-agent", tier="agent")
        principal = self.gw.db.principal("t3-agent")
        status, payload = self.gw.mint(principal, "DANGEROUS")
        self.assertEqual(status, 200)
        self.assertTrue(payload["needs_approval"])

    def test_mint_denied_for_trusted_only_entry(self):
        self.gw.enroll("t3-agent", tier="agent")
        principal = self.gw.db.principal("t3-agent")
        status, _ = self.gw.mint(principal, "TRUSTED_ONLY")
        self.assertEqual(status, 403)

    def test_mint_is_audited(self):
        self.gw.enroll("t3-agent", tier="agent")
        principal = self.gw.db.principal("t3-agent")
        self.gw.mint(principal, "OPENROUTER_KEY")
        self.gw.mint(principal, "TRUSTED_ONLY")
        records = {r["reason"]: r for r in self.gw.db.recent_audit(10)}
        self.assertEqual(records["mint"]["decision"], "allow")
        self.assertEqual(records["mint"]["entry"], "OPENROUTER_KEY")
        self.assertEqual(records["tier"]["decision"], "deny")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_config(self.tmp.name)
        self.gw = Gateway(self.cfg)
        self.gw.db.sync_entries([
            {"name": "OPENROUTER_KEY", "host": "openrouter.ai", "tier_min": "agent"},
        ])
        self.token = self.gw.enroll("t3-agent", tier="agent")
        self.trusted = self.gw.enroll("operator", kind="human", tier="trusted")
        self.server = make_server(self.cfg, self.gw)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.gw.db.close()
        self.tmp.cleanup()

    def _request(self, method, path, token=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload))
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8") or "{}")
        conn.close()
        return resp.status, data

    def test_health_is_public(self):
        status, body = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertFalse(body["store_unlocked"])  # no store in this test

    def test_whoami_requires_identity(self):
        status, _ = self._request("GET", "/whoami")
        self.assertEqual(status, 401)
        status, body = self._request("GET", "/whoami", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body["principal"], "t3-agent")
        self.assertEqual(body["tier"], "agent")

    def test_mint_endpoint(self):
        status, body = self._request("POST", "/mint", token=self.token,
                                     body={"entry": "OPENROUTER_KEY"})
        self.assertEqual(status, 200)
        self.assertTrue(body["placeholder"].startswith("vlt_"))
        self.assertEqual(body["host"], "openrouter.ai")

    def test_mint_endpoint_rejects_bad_input(self):
        status, _ = self._request("POST", "/mint", token=self.token, body={})
        self.assertEqual(status, 400)
        status, _ = self._request("POST", "/mint", token=self.token,
                                  body={"entry": "MISSING"})
        self.assertEqual(status, 404)
        status, _ = self._request("POST", "/mint", body={"entry": "OPENROUTER_KEY"})
        self.assertEqual(status, 401)

    def test_principals_requires_trusted(self):
        status, _ = self._request("GET", "/principals")
        self.assertEqual(status, 401)
        status, _ = self._request("GET", "/principals", token=self.token)
        self.assertEqual(status, 403)
        status, body = self._request("GET", "/principals", token=self.trusted)
        self.assertEqual(status, 200)
        ids = {p["id"] for p in body["principals"]}
        self.assertIn("t3-agent", ids)
        self.assertIn("operator", ids)
        # The token hash must never leave the gateway.
        for p in body["principals"]:
            self.assertNotIn("token_hash", p)

    def test_revoke_requires_trusted_and_revokes(self):
        status, _ = self._request("POST", "/revoke", token=self.token,
                                  body={"name": "t3-agent"})
        self.assertEqual(status, 403)
        status, _ = self._request("POST", "/revoke", token=self.trusted, body={})
        self.assertEqual(status, 400)
        status, body = self._request("POST", "/revoke", token=self.trusted,
                                     body={"name": "t3-agent"})
        self.assertEqual(status, 200)
        self.assertTrue(body["revoked"])
        # The agent's identity no longer authenticates.
        status, _ = self._request("GET", "/whoami", token=self.token)
        self.assertEqual(status, 401)
        # Revoking an unknown principal is a clean 404.
        status, _ = self._request("POST", "/revoke", token=self.trusted,
                                  body={"name": "nobody"})
        self.assertEqual(status, 404)


class GuardTests(unittest.TestCase):
    """The two fail-closed guards the skeleton added on top of the spec."""

    class _Stdin:
        def __init__(self, tty):
            self._tty = tty

        def isatty(self):
            return self._tty

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def test_enroll_refused_without_tty(self):
        msg = enroll_guard(self.gw, stdin=self._Stdin(False))
        self.assertIsNotNone(msg)
        self.assertIn("TTY", msg)

    def test_enroll_refused_when_store_unreachable(self):
        # A TTY is present but no store socket answers -> fail closed.
        msg = enroll_guard(self.gw, stdin=self._Stdin(True))
        self.assertIsNotNone(msg)
        self.assertIn("locked or unreachable", msg)

    def test_enroll_allowed_with_tty_and_unlocked_store(self):
        self.gw.store_unlocked = lambda: True  # type: ignore[assignment]
        self.assertIsNone(enroll_guard(self.gw, stdin=self._Stdin(True)))

    def test_admin_server_refuses_public_bind(self):
        cfg = make_config(self.tmp.name)
        cfg.admin_host = "0.0.0.0"
        with self.assertRaises(ValueError):
            make_server(cfg, self.gw)

    def test_admin_server_public_bind_needs_optin(self):
        cfg = make_config(self.tmp.name)
        cfg.admin_host = "0.0.0.0"
        os.environ["VAULTGW_ALLOW_PUBLIC"] = "1"
        try:
            server = make_server(cfg, self.gw)
        finally:
            os.environ.pop("VAULTGW_ALLOW_PUBLIC", None)
            server.server_close()


class StoreIntegrationTests(unittest.TestCase):
    """P0 (store internal surface) ↔ P1 (gateway store client)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from vaultctl import app as vault
        self.vault = vault
        self.old = {
            "DATA_DIR": vault.DATA_DIR,
            "VAULT_PATH": vault.VAULT_PATH,
            "SESSIONS_FILE": vault.SESSIONS_FILE,
            "AUDIT_PATH": vault.AUDIT_PATH,
            "ITERATIONS": vault.ITERATIONS,
            "INTERNAL_SOCKET": vault.INTERNAL_SOCKET,
            "INTERNAL_TOKEN_FILE": vault.INTERNAL_TOKEN_FILE,
            "INTERNAL_SCOPE": vault.INTERNAL_SCOPE,
        }
        vault.DATA_DIR = self.tmp.name
        vault.VAULT_PATH = os.path.join(self.tmp.name, "credentials.enc")
        vault.SESSIONS_FILE = os.path.join(self.tmp.name, "sessions.json")
        vault.AUDIT_PATH = os.path.join(self.tmp.name, "audit.jsonl")
        vault.ITERATIONS = 1_000
        vault.INTERNAL_SOCKET = os.path.join(self.tmp.name, "internal.sock")
        vault.INTERNAL_TOKEN_FILE = os.path.join(self.tmp.name, "internal.token")
        vault.INTERNAL_SCOPE = []
        vault._sessions.clear()
        vault.stop_internal_api()

        client = vault.app.test_client()
        resp = client.post("/api/setup", json={
            "password": "correct horse battery staple",
            "confirm": "correct horse battery staple"})
        csrf = resp.get_json()["csrf"]
        client.post("/api/entries", headers={"X-CSRF-Token": csrf}, json={
            "name": "OPENROUTER_KEY", "value": "sk-live-xyz",
            "host": "openrouter.ai", "tier_min": "agent"})
        vault.start_internal_api()

        self.cfg = make_config(
            self.tmp.name,
            store_socket=vault.INTERNAL_SOCKET,
            store_token_file=vault.INTERNAL_TOKEN_FILE)
        self.gw = Gateway(self.cfg)

    def tearDown(self):
        self.vault.stop_internal_api()
        self.vault._sessions.clear()
        self.gw.db.close()
        for name, value in self.old.items():
            setattr(self.vault, name, value)
        self.tmp.cleanup()

    def test_gateway_sees_store_health_and_unlocked(self):
        self.assertTrue(self.gw.store_unlocked())

    def test_sync_mirrors_store_metadata(self):
        count = self.gw.sync_entries()
        self.assertEqual(count, 1)
        entry = self.gw.db.get_entry("OPENROUTER_KEY")
        self.assertEqual(entry["host"], "openrouter.ai")
        self.assertEqual(entry["tier_min"], "agent")

    def test_end_to_end_enroll_sync_mint(self):
        self.gw.sync_entries()
        token = self.gw.enroll("t3-agent", tier="agent")
        principal = self.gw.authenticate(f"Bearer {token}")
        status, body = self.gw.mint(principal, "OPENROUTER_KEY")
        self.assertEqual(status, 200)
        # and the gateway can pull the real value on demand (P2 will use this)
        status, payload = self.gw.store.materialize("OPENROUTER_KEY")
        self.assertEqual(status, 200)
        self.assertEqual(payload["value"], "sk-live-xyz")


if __name__ == "__main__":
    unittest.main()
