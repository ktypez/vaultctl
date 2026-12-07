"""Tests for the store's internal gateway surface (docs/gateway.md §4.1).

Run with: python -m unittest discover -s tests
"""
import http.client
import json
import os
import socket
import tempfile
import unittest
from unittest import mock

from vaultctl import app as vault


class _UnixHTTPConnection(http.client.HTTPConnection):
    """Minimal HTTP client over a unix-domain socket."""

    def __init__(self, socket_path):
        super().__init__("localhost")
        self._socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(self._socket_path)
        self.sock = sock


class InternalApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = {
            "DATA_DIR": vault.DATA_DIR,
            "VAULT_PATH": vault.VAULT_PATH,
            "SESSIONS_FILE": vault.SESSIONS_FILE,
            "AUDIT_PATH": vault.AUDIT_PATH,
            "ITERATIONS": vault.ITERATIONS,
            "COOKIE_SECURE": vault.COOKIE_SECURE,
            "INTERNAL_SOCKET": vault.INTERNAL_SOCKET,
            "INTERNAL_TOKEN_FILE": vault.INTERNAL_TOKEN_FILE,
            "INTERNAL_SCOPE": vault.INTERNAL_SCOPE,
            "INTERNAL_SOCKET_MODE": vault.INTERNAL_SOCKET_MODE,
            "INTERNAL_SOCKET_GROUP": vault.INTERNAL_SOCKET_GROUP,
            "INTERNAL_TOKEN_MODE": vault.INTERNAL_TOKEN_MODE,
            "UNLOCK_CREDENTIAL": vault.UNLOCK_CREDENTIAL,
            "_service_key": vault._service_key,
        }
        vault.DATA_DIR = self.tmp.name
        vault.VAULT_PATH = os.path.join(self.tmp.name, "credentials.enc")
        vault.SESSIONS_FILE = os.path.join(self.tmp.name, "sessions.json")
        vault.AUDIT_PATH = os.path.join(self.tmp.name, "audit.jsonl")
        vault.ITERATIONS = 1_000
        vault.COOKIE_SECURE = False
        vault.INTERNAL_SOCKET = os.path.join(self.tmp.name, "internal.sock")
        vault.INTERNAL_TOKEN_FILE = os.path.join(self.tmp.name, "internal.token")
        vault.INTERNAL_SCOPE = []
        vault.INTERNAL_SOCKET_MODE = 0o600
        vault.INTERNAL_SOCKET_GROUP = ""
        vault.INTERNAL_TOKEN_MODE = 0o600
        vault.UNLOCK_CREDENTIAL = ""
        vault._service_key = None
        vault._sessions.clear()
        vault.stop_internal_api()
        self.client = vault.app.test_client()

        # Initialize + unlock the vault so materialize can decrypt.
        resp = self.client.post(
            "/api/setup",
            json={"password": "correct horse battery staple",
                  "confirm": "correct horse battery staple"},
        )
        self.csrf = resp.get_json()["csrf"]
        self.token = None

    def tearDown(self):
        vault.stop_internal_api()
        vault._sessions.clear()
        for name, value in self.old.items():
            setattr(vault, name, value)
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------- #
    def _read_token(self):
        with open(vault.INTERNAL_TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()

    def _start(self):
        vault.start_internal_api()
        self.token = self._read_token()

    def _get(self, path, token=None):
        conn = _UnixHTTPConnection(vault.INTERNAL_SOCKET)
        headers = {}
        if token is not None:
            headers["X-Store-Token"] = token
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, body

    def _add_entry(self, name, value, **extra):
        payload = {"name": name, "value": value}
        payload.update(extra)
        return self.client.post("/api/entries",
                                headers={"X-CSRF-Token": self.csrf}, json=payload)

    # -- tests ------------------------------------------------------------- #
    def test_socket_is_created_with_restrictive_permissions(self):
        self._start()
        mode = os.stat(vault.INTERNAL_SOCKET).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        token_mode = os.stat(vault.INTERNAL_TOKEN_FILE).st_mode & 0o777
        self.assertEqual(token_mode, 0o600)

    def test_missing_token_is_rejected(self):
        self._start()
        status, body = self._get("/internal/health")
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "unauthorized"})

    def test_wrong_token_is_rejected(self):
        self._start()
        status, _ = self._get("/internal/entries", token="nope")
        self.assertEqual(status, 401)

    def test_health_reports_lock_state(self):
        self._start()
        status, body = self._get("/internal/health", token=self.token)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["unlocked"])
        vault._sessions.clear()
        status, body = self._get("/internal/health", token=self.token)
        self.assertFalse(body["unlocked"])

    def test_entries_returns_metadata_only(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret",
                        host="openrouter.ai", tier_min="agent")
        self._start()
        status, body = self._get("/internal/entries", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["entries"]), 1)
        entry = body["entries"][0]
        self.assertEqual(entry["name"], "OPENROUTER_KEY")
        self.assertEqual(entry["host"], "openrouter.ai")
        self.assertEqual(entry["tier_min"], "agent")
        self.assertFalse(entry["needs_approval"])
        # The metadata response must never carry the value.
        self.assertNotIn("sk-secret", json.dumps(body))

    def test_materialize_returns_value_when_unlocked(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret")
        self._start()
        status, body = self._get(
            "/internal/materialize?entry=OPENROUTER_KEY", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body, {"name": "OPENROUTER_KEY", "value": "sk-secret"})

    def test_materialize_is_locked_after_relock(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret")
        self._start()
        vault._sessions.clear()
        status, body = self._get(
            "/internal/materialize?entry=OPENROUTER_KEY", token=self.token)
        self.assertEqual(status, 423)
        self.assertEqual(body, {"error": "locked"})

    def test_materialize_unknown_entry_is_404(self):
        self._start()
        status, body = self._get(
            "/internal/materialize?entry=NOPE", token=self.token)
        self.assertEqual(status, 404)

    def test_scope_allowlist_denies_out_of_scope(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret")
        self._add_entry("OTHER_KEY", "nope")
        vault.INTERNAL_SCOPE = ["OPENROUTER_*"]
        self._start()
        status, _ = self._get(
            "/internal/materialize?entry=OPENROUTER_KEY", token=self.token)
        self.assertEqual(status, 200)
        status, body = self._get(
            "/internal/materialize?entry=OTHER_KEY", token=self.token)
        self.assertEqual(status, 403)
        self.assertEqual(body, {"error": "out of scope"})

    def test_materialize_is_audited_without_the_value(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret")
        self._start()
        self._get("/internal/materialize?entry=OPENROUTER_KEY", token=self.token)
        with open(vault.AUDIT_PATH, encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]
        mat = [r for r in records if r["action"] == "materialize"]
        self.assertEqual(len(mat), 1)
        self.assertEqual(mat[0]["name"], "OPENROUTER_KEY")
        self.assertEqual(mat[0]["decision"], "allow")
        self.assertEqual(mat[0]["detail"]["consumer"], "gateway")
        self.assertNotIn("sk-secret", json.dumps(records))

    def test_materialize_audit_carries_the_request_id(self):
        self._add_entry("OPENROUTER_KEY", "sk-secret")
        self._start()
        self._get("/internal/materialize?entry=OPENROUTER_KEY&request_id=flow-9",
                  token=self.token)
        with open(vault.AUDIT_PATH, encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]
        mat = [r for r in records if r["action"] == "materialize"]
        self.assertEqual(mat[0]["detail"]["request_id"], "flow-9")

    # -- service unlock (P3) ---------------------------------------------- #
    def _credential(self, password, mode=0o400):
        path = os.path.join(self.tmp.name, "master_password")
        with open(path, "w", encoding="utf-8") as f:
            f.write(password + "\n")
        os.chmod(path, mode)
        return path

    def test_service_unlock_outlives_browser_sessions(self):
        vault.UNLOCK_CREDENTIAL = self._credential(
            "correct horse battery staple")
        self.assertTrue(vault.try_service_unlock())
        vault._sessions.clear()  # a browser session expiring must not relock
        self.assertIsNotNone(vault.live_key())

    def test_service_unlock_refuses_a_readable_credential(self):
        vault.UNLOCK_CREDENTIAL = self._credential(
            "correct horse battery staple", mode=0o644)
        self.assertFalse(vault.try_service_unlock())
        self.assertIsNone(vault._service_key)

    def test_service_unlock_accepts_a_systemd_credential(self):
        # systemd delivers LoadCredential= files at mode 0440 inside a private
        # 0700 tmpfs (with an ACL for the service user only), so the group-read
        # bit must not be treated as a leak.
        cred_dir = os.path.join(self.tmp.name, "credentials")
        os.makedirs(cred_dir)
        path = os.path.join(cred_dir, "master_password")
        with open(path, "w", encoding="utf-8") as f:
            f.write("correct horse battery staple\n")
        os.chmod(path, 0o440)
        vault.UNLOCK_CREDENTIAL = path
        with mock.patch.dict(
                os.environ, {"CREDENTIALS_DIRECTORY": cred_dir}):
            self.assertTrue(vault.try_service_unlock())
        self.assertIsNotNone(vault._service_key)

    def test_service_unlock_refuses_a_readable_credential(self):
        vault.UNLOCK_CREDENTIAL = self._credential("not the password")
        self.assertFalse(vault.try_service_unlock())
        self.assertIsNone(vault._service_key)

    def test_service_unlock_refuses_a_missing_credential(self):
        vault.UNLOCK_CREDENTIAL = os.path.join(self.tmp.name, "nope")
        self.assertFalse(vault.try_service_unlock())
        self.assertIsNone(vault._service_key)

    def test_service_unlock_audit_never_records_the_password(self):
        vault.UNLOCK_CREDENTIAL = self._credential(
            "correct horse battery staple")
        vault.try_service_unlock()
        with open(vault.AUDIT_PATH, encoding="utf-8") as f:
            blob = f.read()
        self.assertIn("service_unlock", blob)
        self.assertNotIn("correct horse battery staple", blob)

    def test_shared_socket_mode_and_group(self):
        vault.INTERNAL_SOCKET_MODE = 0o660
        vault.INTERNAL_SOCKET_GROUP = str(os.getgid())
        vault.INTERNAL_TOKEN_MODE = 0o640
        self._start()
        mode = os.stat(vault.INTERNAL_SOCKET).st_mode & 0o777
        self.assertEqual(mode, 0o660)
        st = os.stat(vault.INTERNAL_SOCKET)
        self.assertEqual(st.st_gid, os.getgid())
        token_mode = os.stat(vault.INTERNAL_TOKEN_FILE).st_mode & 0o777
        self.assertEqual(token_mode, 0o640)


if __name__ == "__main__":
    unittest.main()
