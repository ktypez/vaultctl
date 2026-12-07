"""Tests for P3: approval flow, TTL/revocation, audit correlation and the
trusted-only approval endpoints (docs/gateway.md §7, §8, §10, §14).

Transport-independent; the live proxy approval path is exercised in
``test_gateway_proxy.py``.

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
from vaultgw.config import Config
from vaultgw.core import Gateway
from vaultgw.server import make_server

ENTRY = "DANGER"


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


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))
        self.gw.db.sync_entries([
            {"name": "OK", "host": "a.example", "tier_min": "agent"},
            {"name": ENTRY, "host": "a.example", "tier_min": "agent",
             "needs_approval": True},
        ])
        self.token = self.gw.enroll("t3-agent", tier="agent")
        self.p = self.gw.db.principal("t3-agent")

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def _cap(self, entry="OK", ttl=60):
        ph = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        self.gw.db.add_capability(ph, entry, "t3-agent", int(time.time()) + ttl)
        return ph

    def _entry(self, name=ENTRY):
        return self.gw.db.get_entry(name)


class ApprovalFlowTests(_Base):
    def _open(self):
        ph = self._cap(ENTRY)
        decision = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(decision["decision"], "hold")
        pending = self.gw.request_approval(
            self.p, self._entry(), "POST", "a.example", "/v1/action")
        return ph, pending

    def test_hold_opens_a_pending_row(self):
        _ph, pending = self._open()
        self.assertEqual(pending["decision"], None)
        self.assertEqual(pending["entry_name"], ENTRY)
        self.assertEqual([r["id"] for r in self.gw.pending_approvals()],
                         [pending["id"]])

    def test_allow_then_use_is_single_shot(self):
        ph, pending = self._open()
        status, body = self.gw.decide_approval(pending["id"], "allow")
        self.assertEqual(status, 200)
        self.assertEqual(body["decision"], "allow")

        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual((d["decision"], d["reason"]), ("allow", "approved"))
        self.assertTrue(self.gw.db.consume_approval(self.p["id"], ENTRY))
        # a second use needs a fresh approval
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["decision"], "hold")

    def test_deny_blocks_use(self):
        ph, pending = self._open()
        self.gw.decide_approval(pending["id"], "deny")
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual((d["decision"], d["reason"]), ("deny", "approval_denied"))

    def test_retry_reuses_the_open_pending(self):
        _ph, first = self._open()
        again = self.gw.request_approval(
            self.p, self._entry(), "POST", "a.example", "/v1/action")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.gw.pending_approvals()), 1)

    def test_expired_approval_falls_back_to_hold(self):
        ph, pending = self._open()
        # Force the row to expire.
        self.gw.db._exec("UPDATE pending SET expires_at = ? WHERE id = ?",
                         (int(time.time()) - 1, pending["id"]))
        self.gw.decide_approval(pending["id"], "allow")  # rejected: expired
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["decision"], "hold")

    def test_unknown_or_double_decision(self):
        _ph, pending = self._open()
        self.assertEqual(self.gw.decide_approval("nope", "allow")[0], 404)
        self.assertEqual(self.gw.decide_approval(pending["id"], "allow")[0], 200)
        self.assertEqual(self.gw.decide_approval(pending["id"], "deny")[0], 409)

    def test_approval_does_not_grant_a_different_principal(self):
        ph, pending = self._open()
        self.gw.decide_approval(pending["id"], "allow")
        self.gw.db.add_principal("mallory", "agent", "agent", "h")
        mallory = self.gw.db.principal("mallory")
        d = self.gw.authorize_use(mallory, ph, "a.example")
        # placeholder belongs to t3-agent, so it is foreign regardless
        self.assertEqual(d["reason"], "foreign_placeholder")


class TtlRevocationTests(_Base):
    def test_mint_carries_uses_and_needs_approval(self):
        status, body = self.gw.mint(self.p, ENTRY, uses=3)
        self.assertEqual(status, 200)
        self.assertEqual(body["uses_left"], 3)
        self.assertTrue(body["needs_approval"])

    def test_uses_limited_capability_exhausts(self):
        ph = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        self.gw.db.add_capability(ph, "OK", "t3-agent",
                                  int(time.time()) + 60, uses_left=1)
        self.assertTrue(self.gw.db.consume_capability(ph))
        self.assertFalse(self.gw.db.consume_capability(ph))
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["reason"], "expired_placeholder")

    def test_revoking_a_principal_purges_its_capabilities_and_approvals(self):
        ph = self._cap("OK")
        self.gw.request_approval(self.p, self._entry(), "POST", "a.example", "/x")
        self.assertTrue(self.gw.revoke("t3-agent"))
        self.assertIsNone(self.gw.db.capability(ph))
        self.assertEqual(self.gw.db.list_pending(active_only=False), [])
        self.assertIsNone(self.gw.principal_by_token(self.token))

    def test_revoke_single_capability(self):
        ph = self._cap("OK")
        self.assertTrue(self.gw.revoke_capability(ph))
        self.assertIsNone(self.gw.db.capability(ph))
        self.assertFalse(self.gw.revoke_capability(ph))

    def test_purge_expired_drops_old_rows(self):
        dead = self._cap("OK", ttl=-1)
        live = self._cap("OK", ttl=60)
        self.gw.request_approval(self.p, self._entry(), "POST", "a.example", "/x")
        self.gw.db._exec("UPDATE pending SET expires_at = ?", (int(time.time()) - 1,))
        counts = self.gw.purge_expired()
        self.assertEqual(counts["capabilities"], 1)
        self.assertEqual(counts["pending"], 1)
        self.assertIsNone(self.gw.db.capability(dead))
        self.assertIsNotNone(self.gw.db.capability(live))


class AuditCorrelationTests(_Base):
    def test_materialize_forwards_the_request_id_to_the_store(self):
        seen = []

        def fake_materialize(name, request_id=None):
            seen.append((name, request_id))
            return 200, {"name": name, "value": "x"}

        self.gw.store.materialize = fake_materialize  # type: ignore[assignment]
        value, err = self.gw.materialize("OK", request_id="flow-123")
        self.assertEqual(value, "x")
        self.assertIsNone(err)
        self.assertEqual(seen, [("OK", "flow-123")])

    def test_approval_decision_is_audited_without_values(self):
        _ph, pending = self._open_approval()
        self.gw.decide_approval(pending["id"], "allow")
        reasons = {r["reason"] for r in self.gw.db.recent_audit(20)}
        self.assertIn("approval_allow", reasons)

    def _open_approval(self):
        self._cap(ENTRY)
        pending = self.gw.request_approval(
            self.p, self._entry(), "POST", "a.example", "/x")
        return None, pending


class ApprovalServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_config(self.tmp.name)
        self.gw = Gateway(self.cfg)
        self.gw.db.sync_entries([
            {"name": ENTRY, "host": "a.example", "tier_min": "agent",
             "needs_approval": True},
        ])
        self.agent_token = self.gw.enroll("t3-agent", tier="agent")
        self.admin_token = self.gw.enroll("ops", kind="human", tier="trusted")
        self.agent = self.gw.db.principal("t3-agent")
        self.pending = self.gw.request_approval(
            self.agent, self.gw.db.get_entry(ENTRY), "POST", "a.example", "/x")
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

    def test_pending_requires_trusted(self):
        status, _ = self._request("GET", "/pending", token=self.agent_token)
        self.assertEqual(status, 403)
        status, body = self._request("GET", "/pending", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual([p["id"] for p in body["pending"]], [self.pending["id"]])

    def test_agent_cannot_approve(self):
        status, _ = self._request("POST", "/approve", token=self.agent_token,
                                  body={"id": self.pending["id"]})
        self.assertEqual(status, 403)

    def test_trusted_can_approve(self):
        status, body = self._request("POST", "/approve", token=self.admin_token,
                                     body={"id": self.pending["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(body["decision"], "allow")
        # the operator's awaiting list is now empty
        status, body = self._request("GET", "/pending", token=self.admin_token)
        self.assertEqual(body["pending"], [])

    def test_trusted_can_deny(self):
        status, _ = self._request("POST", "/deny", token=self.admin_token,
                                  body={"id": self.pending["id"]})
        self.assertEqual(status, 200)
        row = self.gw.db.pending(self.pending["id"])
        self.assertEqual(row["decision"], "deny")

    def test_approve_requires_an_id(self):
        status, _ = self._request("POST", "/approve", token=self.admin_token,
                                  body={})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()