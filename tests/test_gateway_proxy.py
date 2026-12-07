"""End-to-end test of the forward proxy (docs/gateway.md §7, §8, §11).

Drives a real ``mitmdump`` process (``python -m vaultgw proxy``) against a real
store internal socket and a throwaway upstream, and asserts the value is
host-pinned and never lands in the request the agent sent.

Skipped where mitmproxy is not installed (e.g. the base CI venv), so the rest of
the suite still runs. Install it to exercise this path:
``pip install mitmproxy``.

Run with: python -m unittest discover -s tests
"""
import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import mitmproxy  # noqa: F401
    HAS_MITM = True
except Exception:  # pragma: no cover - depends on environment
    HAS_MITM = False

from vaultgw.config import Config
from vaultgw.core import Gateway

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY = "UPSTREAM_KEY"
VALUE = "sk-live-xyz"
DANGER = "DANGER_KEY"
DANGER_VALUE = "sk-danger-xyz"


class _Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    received = []

    def log_message(self, *args):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        _Upstream.received.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": body.decode("utf-8", "replace"),
        })
        payload = json.dumps(_Upstream.received[-1]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle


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


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@unittest.skipUnless(HAS_MITM, "mitmproxy not installed")
class ProxyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()

        from vaultctl import app as vault
        cls.vault = vault
        cls.old = {
            "DATA_DIR": vault.DATA_DIR,
            "VAULT_PATH": vault.VAULT_PATH,
            "SESSIONS_FILE": vault.SESSIONS_FILE,
            "AUDIT_PATH": vault.AUDIT_PATH,
            "ITERATIONS": vault.ITERATIONS,
            "INTERNAL_SOCKET": vault.INTERNAL_SOCKET,
            "INTERNAL_TOKEN_FILE": vault.INTERNAL_TOKEN_FILE,
            "INTERNAL_SCOPE": vault.INTERNAL_SCOPE,
        }
        vault.DATA_DIR = cls.tmp.name
        vault.VAULT_PATH = os.path.join(cls.tmp.name, "credentials.enc")
        vault.SESSIONS_FILE = os.path.join(cls.tmp.name, "sessions.json")
        vault.AUDIT_PATH = os.path.join(cls.tmp.name, "audit.jsonl")
        vault.ITERATIONS = 1_000
        vault.INTERNAL_SOCKET = os.path.join(cls.tmp.name, "internal.sock")
        vault.INTERNAL_TOKEN_FILE = os.path.join(cls.tmp.name, "internal.token")
        vault.INTERNAL_SCOPE = []
        vault._sessions.clear()
        vault.stop_internal_api()

        client = vault.app.test_client()
        resp = client.post("/api/setup", json={
            "password": "correct horse battery staple",
            "confirm": "correct horse battery staple"})
        csrf = resp.get_json()["csrf"]
        client.post("/api/entries", headers={"X-CSRF-Token": csrf}, json={
            "name": ENTRY, "value": VALUE,
            "host": "127.0.0.1", "tier_min": "agent"})
        # A human-in-the-loop entry: minting yields an inert placeholder; the
        # value only flows once the operator approves each use (§7).
        client.post("/api/entries", headers={"X-CSRF-Token": csrf}, json={
            "name": DANGER, "value": DANGER_VALUE,
            "host": "127.0.0.1", "tier_min": "agent", "needs_approval": True})
        vault.start_internal_api()

        cls.cfg = make_config(
            cls.tmp.name,
            store_socket=vault.INTERNAL_SOCKET,
            store_token_file=vault.INTERNAL_TOKEN_FILE)
        cls.gw = Gateway(cls.cfg)
        cls.gw.sync_entries()
        # a second entry pinned elsewhere, to prove host pinning denies reuse
        cls.gw.db.upsert_entry("OTHER_HOST", "example.com", "agent", False)
        cls.id_token = cls.gw.enroll("t3-agent", tier="agent")
        cls.principal = cls.gw.db.principal("t3-agent")

        _Upstream.received = []
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
        cls.up_port = cls.upstream.server_address[1]
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()

        cls.proxy_port = _free_port()
        env = dict(os.environ)
        env.update({
            "PYTHONPATH": ROOT,
            "VAULTGW_DB": cls.cfg.db_path,
            "VAULTGW_PEPPER_FILE": cls.cfg.pepper_file,
            "VAULTGW_STORE_SOCKET": vault.INTERNAL_SOCKET,
            "VAULTGW_STORE_TOKEN_FILE": vault.INTERNAL_TOKEN_FILE,
            "VAULTGW_AGENT_HOST": "127.0.0.1",
            "VAULTGW_AGENT_PORT": str(cls.proxy_port),
        })
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "vaultgw", "proxy"],
            cwd=ROOT, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls._wait_port(cls.proxy_port)

    @classmethod
    def _wait_port(cls, port):
        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                _, err = cls.proc.communicate(timeout=5)
                raise RuntimeError(
                    f"proxy exited early ({cls.proc.returncode}): "
                    f"{err.decode('utf-8', 'replace')[-2000:]}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("proxy did not start listening in time")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        finally:
            for stream in (cls.proc.stdout, cls.proc.stderr):
                if stream:
                    stream.close()
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.vault.stop_internal_api()
        cls.vault._sessions.clear()
        cls.gw.db.close()
        for name, value in cls.old.items():
            setattr(cls.vault, name, value)
        cls.tmp.cleanup()

    def setUp(self):
        _Upstream.received = []
        # Approval rows are keyed by (principal, entry) and a deny is sticky for
        # its TTL, so start each test with a clean holding area.
        self.gw.db._exec("DELETE FROM pending")

    # -- helpers ----------------------------------------------------------- #
    def _mint(self, entry=ENTRY, principal=None):
        status, body = self.gw.mint(principal or self.principal, entry)
        self.assertEqual(status, 200, body)
        return body["placeholder"]

    def _basic(self, token):
        return "Basic " + base64.b64encode((token + ":").encode()).decode()

    def _request(self, method, url, identity=None, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy_port, timeout=15)
        hdrs = dict(headers or {})
        if identity is not None:
            hdrs["Proxy-Authorization"] = self._basic(identity)
        payload = body
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if payload is not None:
            hdrs["Content-Length"] = str(len(payload))
        conn.request(method, url, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def _url(self, path="/echo"):
        return f"http://127.0.0.1:{self.up_port}{path}"

    # -- tests ------------------------------------------------------------- #
    def test_substitutes_header_and_body_only_at_the_edge(self):
        ph = self._mint()
        status, _ = self._request(
            "POST", self._url(),
            identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"},
            body=f"key={ph}")
        self.assertEqual(status, 200)
        got = _Upstream.received[-1]
        self.assertEqual(got["auth"], f"Bearer {VALUE}")      # value reached upstream
        self.assertIn(VALUE, got["body"])
        self.assertNotIn(ph, got["body"])                     # placeholder is gone

    def test_request_without_placeholder_passes_through(self):
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": "Bearer not-a-placeholder"})
        self.assertEqual(status, 200)
        self.assertEqual(_Upstream.received[-1]["auth"], "Bearer not-a-placeholder")

    def test_missing_identity_is_rejected(self):
        status, _ = self._request("GET", self._url())
        self.assertEqual(status, 407)

    def test_unknown_placeholder_is_denied(self):
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": "Bearer vlt_" + "z" * 40})
        self.assertEqual(status, 403)
        self.assertEqual(_Upstream.received, [])  # nothing was sent upstream

    def test_host_pinning_denies_reuse_elsewhere(self):
        ph = self._mint("OTHER_HOST")  # pinned to example.com
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 403)
        self.assertEqual(_Upstream.received, [])

    def test_foreign_placeholder_is_denied(self):
        self.gw.db.add_principal("mallory", "agent", "agent", "h")
        mallory = self.gw.db.principal("mallory")
        ph = self._mint(ENTRY, principal=mallory)
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 403)
        self.assertEqual(_Upstream.received, [])

    def test_unbound_host_is_refused(self):
        status, _ = self._request(
            "GET", "http://blocked.example/", identity=self.id_token)
        self.assertEqual(status, 403)
        self.assertEqual(_Upstream.received, [])

    def test_connect_to_unbound_host_is_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy_port, timeout=15)
        conn.set_tunnel("blocked.example", 443,
                        headers={"Proxy-Authorization": self._basic(self.id_token)})
        with self.assertRaises(OSError) as cm:
            conn.connect()
        self.assertIn("403", str(cm.exception))
        conn.close()

    def test_materialize_is_audited_without_the_value(self):
        ph = self._mint()
        self._request("GET", self._url(), identity=self.id_token,
                      headers={"Authorization": f"Bearer {ph}"})
        rows = self.gw.db.recent_audit(20)
        subs = [r for r in rows if r["reason"] == "substitute"]
        self.assertTrue(subs)
        self.assertEqual(subs[0]["principal"], "t3-agent")
        self.assertEqual(subs[0]["entry"], ENTRY)
        blob = json.dumps(rows)
        self.assertNotIn(VALUE, blob)  # the value never reaches the audit log

    # -- human-in-the-loop approvals -------------------------------------- #
    def test_approval_required_request_is_held_then_allowed(self):
        ph = self._mint(DANGER)
        status, data = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 428)                       # held, not forwarded
        self.assertEqual(_Upstream.received, [])
        pending = self.gw.pending_approvals()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["entry_name"], DANGER)

        status, _ = self.gw.decide_approval(pending[0]["id"], "allow")
        self.assertEqual(status, 200)

        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 200)
        self.assertEqual(_Upstream.received[-1]["auth"], f"Bearer {DANGER_VALUE}")
        self.assertNotIn(DANGER_VALUE, json.dumps(self.gw.db.recent_audit(20)))
        # single-shot: the approval is consumed, so a third try holds again
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 428)

    def test_approval_denied_blocks_the_use(self):
        ph = self._mint(DANGER)
        self._request("GET", self._url(), identity=self.id_token,
                      headers={"Authorization": f"Bearer {ph}"})
        pending = self.gw.pending_approvals()
        self.gw.decide_approval(pending[0]["id"], "deny")
        status, _ = self._request(
            "GET", self._url(), identity=self.id_token,
            headers={"Authorization": f"Bearer {ph}"})
        self.assertEqual(status, 403)
        self.assertEqual(_Upstream.received, [])


if __name__ == "__main__":
    unittest.main()
