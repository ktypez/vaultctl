"""Tests for the store's entry-metadata surface used by the web console.

Covers the non-secret gateway metadata (host pin, minimum tier, approval flag)
that lives beside each ciphertext (docs/gateway.md §5): it must be visible in
the list, editable without resending the value, and preserved by value
updates and password rotation.

Run with: python -m unittest discover -s tests
"""
import os
import tempfile
import unittest

from vaultctl import app as vault


class StoreEntriesApiTests(unittest.TestCase):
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
        }
        vault.DATA_DIR = self.tmp.name
        vault.VAULT_PATH = os.path.join(self.tmp.name, "credentials.enc")
        vault.SESSIONS_FILE = os.path.join(self.tmp.name, "sessions.json")
        vault.AUDIT_PATH = os.path.join(self.tmp.name, "audit.jsonl")
        vault.ITERATIONS = 1_000
        vault.COOKIE_SECURE = False
        vault.INTERNAL_SOCKET = os.path.join(self.tmp.name, "internal.sock")
        vault.INTERNAL_TOKEN_FILE = os.path.join(self.tmp.name, "internal.token")
        vault._sessions.clear()

        self.client = vault.app.test_client()
        resp = self.client.post(
            "/api/setup",
            json={"password": "correct horse battery staple",
                  "confirm": "correct horse battery staple"},
        )
        self.csrf = resp.get_json()["csrf"]

    def tearDown(self):
        vault._sessions.clear()
        for name, value in self.old.items():
            setattr(vault, name, value)
        self.tmp.cleanup()

    # -- helpers ----------------------------------------------------------- #
    def _put(self, name, value, **meta):
        return self.client.post(
            "/api/entries", headers={"X-CSRF-Token": self.csrf},
            json={"name": name, "value": value, **meta})

    def _patch(self, name, **meta):
        return self.client.patch(
            f"/api/entries/{name}", headers={"X-CSRF-Token": self.csrf},
            json=meta)

    # -- list -------------------------------------------------------------- #
    def test_list_exposes_metadata_and_never_the_value(self):
        self._put("OPENROUTER_KEY", "sk-secret",
                  host="openrouter.ai", tier_min="agent", needs_approval=True)
        body = self.client.get("/api/entries").get_json()
        self.assertEqual(body["entries"], ["OPENROUTER_KEY"])
        self.assertEqual(body["meta"]["OPENROUTER_KEY"],
                         {"host": "openrouter.ai", "tier_min": "agent",
                          "needs_approval": True})
        self.assertNotIn("sk-secret", body)

    def test_defaults_when_no_metadata_set(self):
        self._put("PLAIN", "v")
        body = self.client.get("/api/entries").get_json()
        self.assertEqual(body["meta"]["PLAIN"],
                         {"host": None, "tier_min": None,
                          "needs_approval": False})

    # -- patch (metadata only) --------------------------------------------- #
    def test_patch_sets_metadata_without_touching_value(self):
        self._put("TOKEN", "original")
        res = self._patch("TOKEN", host="api.example.com", tier_min="trusted",
                          needs_approval=True)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["host"], "api.example.com")
        # Value is untouched.
        self.assertEqual(
            self.client.get("/api/entries/TOKEN").get_json()["value"], "original")
        meta = self.client.get("/api/entries").get_json()["meta"]["TOKEN"]
        self.assertEqual(meta["tier_min"], "trusted")
        self.assertTrue(meta["needs_approval"])

    def test_patch_clears_metadata_with_empty_values(self):
        self._put("TOKEN", "v", host="a.com", tier_min="agent", needs_approval=True)
        self._patch("TOKEN", host="", tier_min="", needs_approval=False)
        meta = self.client.get("/api/entries").get_json()["meta"]["TOKEN"]
        self.assertEqual(meta, {"host": None, "tier_min": None,
                                "needs_approval": False})

    def test_patch_requires_csrf(self):
        self._put("TOKEN", "v")
        res = self.client.patch("/api/entries/TOKEN", json={"host": "x.com"})
        self.assertEqual(res.status_code, 403)

    def test_patch_unknown_entry_is_404(self):
        self.assertEqual(self._patch("NOPE", host="x.com").status_code, 404)

    # -- preservation ------------------------------------------------------ #
    def test_value_update_preserves_metadata(self):
        self._put("TOKEN", "v1", host="a.com", tier_min="trusted", needs_approval=True)
        self._put("TOKEN", "v2")  # value-only update
        entry = self.client.get("/api/entries/TOKEN").get_json()
        self.assertEqual(entry["value"], "v2")
        meta = self.client.get("/api/entries").get_json()["meta"]["TOKEN"]
        self.assertEqual(meta, {"host": "a.com", "tier_min": "trusted",
                                "needs_approval": True})

    def test_change_password_preserves_metadata(self):
        self._put("TOKEN", "secret", host="a.com", tier_min="trusted",
                  needs_approval=True)
        res = self.client.post(
            "/api/change-password", headers={"X-CSRF-Token": self.csrf},
            json={"current": "correct horse battery staple",
                  "new": "a different long password",
                  "confirm": "a different long password"})
        self.assertEqual(res.status_code, 200)
        # New session key still decrypts, and the metadata survived the re-wrap.
        self.assertEqual(
            self.client.get("/api/entries/TOKEN").get_json()["value"], "secret")
        meta = self.client.get("/api/entries").get_json()["meta"]["TOKEN"]
        self.assertEqual(meta, {"host": "a.com", "tier_min": "trusted",
                                "needs_approval": True})

    # -- status / session -------------------------------------------------- #
    def test_status_rehands_csrf_to_a_live_session(self):
        # A reloaded console holds a valid cookie but lost its in-memory token.
        status = self.client.get("/api/status").get_json()
        self.assertTrue(status["unlocked"])
        self.assertEqual(status["csrf"], self.csrf)
        # When locked, no token leaks.
        vault._sessions.clear()
        status = self.client.get("/api/status").get_json()
        self.assertFalse(status["unlocked"])
        self.assertNotIn("csrf", status)


if __name__ == "__main__":
    unittest.main()
