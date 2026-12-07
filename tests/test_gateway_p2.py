"""Tests for P2 policy pieces: token scanning, host pinning, substitution and
use-time authorization (docs/gateway.md §7, §11).

These are transport-independent — no mitmproxy needed. The live proxy test is in
``test_gateway_proxy.py``.

Run with: python -m unittest discover -s tests
"""
import os
import tempfile
import time
import unittest

from vaultgw import subst, tokens
from vaultgw.config import Config
from vaultgw.core import Gateway
from vaultgw.policy import host_allowed, normalize_host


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


class FindTokensTests(unittest.TestCase):
    def test_finds_capability_and_identity_tokens(self):
        cap = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        ident = tokens.mint_token(tokens.IDENTITY_PREFIX)
        blob = f"Bearer {cap} and {ident}".encode()
        self.assertEqual(tokens.find_tokens(blob), {cap})
        self.assertEqual(tokens.find_tokens(blob, tokens.IDENTITY_PREFIX), {ident})
        # str input works too
        self.assertEqual(tokens.find_tokens(f"x={cap}"), {cap})

    def test_ignores_short_or_wrong_prefix(self):
        self.assertEqual(tokens.find_tokens(b"vlt_short"), set())
        self.assertEqual(tokens.find_tokens(b"vct_" + b"a" * 40), set())
        with self.assertRaises(ValueError):
            tokens.find_tokens(b"", "xxx_")


class TokenFromProxyAuthTests(unittest.TestCase):
    def test_bearer(self):
        self.assertEqual(tokens.token_from_proxy_auth("Bearer vct_abc"), "vct_abc")
        self.assertIsNone(tokens.token_from_proxy_auth("Bearer "))
        self.assertIsNone(tokens.token_from_proxy_auth(""))

    def test_basic(self):
        # curl sends Basic base64("vct_abc:") for a proxy userinfo URL
        import base64
        value = "Basic " + base64.b64encode(b"vct_abc:").decode()
        self.assertEqual(tokens.token_from_proxy_auth(value), "vct_abc")

    def test_other_scheme(self):
        self.assertIsNone(tokens.token_from_proxy_auth("Digest abc"))


class HostPinningTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_host("Example.COM:443"), "example.com")
        self.assertEqual(normalize_host("[::1]:8789"), "::1")
        self.assertEqual(normalize_host("example.com."), "example.com")
        self.assertEqual(normalize_host(""), "")

    def test_exact_and_port_insensitive(self):
        self.assertTrue(host_allowed("openrouter.ai", "openrouter.ai"))
        self.assertTrue(host_allowed("openrouter.ai", "openrouter.ai:443"))
        self.assertTrue(host_allowed("OpenRouter.ai", "OPENROUTER.AI"))
        self.assertFalse(host_allowed("openrouter.ai", "evil.com"))
        self.assertFalse(host_allowed("openrouter.ai", "openrouter.ai.evil.com"))

    def test_wildcard_and_list(self):
        self.assertTrue(host_allowed("*.example.com", "api.example.com"))
        self.assertTrue(host_allowed("*.example.com", "example.com"))
        self.assertFalse(host_allowed("*.example.com", "notexample.com"))
        self.assertTrue(host_allowed("a.com, b.com", "b.com"))
        self.assertFalse(host_allowed("a.com,b.com", "c.com"))

    def test_empty_never_matches(self):
        self.assertFalse(host_allowed("", "example.com"))
        self.assertFalse(host_allowed("example.com", ""))
        self.assertFalse(host_allowed(None, "example.com"))


class SubstituteTests(unittest.TestCase):
    def test_bytes_and_text(self):
        m = {"vlt_aaa": "SECRET", "vlt_bbb": "OTHER"}
        self.assertEqual(subst.substitute_bytes(b"x vlt_aaa y", m), b"x SECRET y")
        self.assertEqual(subst.substitute_text("k=vlt_bbb", m), "k=OTHER")
        self.assertEqual(subst.substitute_bytes(b"nothing", {}), b"nothing")
        self.assertEqual(subst.substitute_text("", m), "")

    def test_replaces_every_occurrence(self):
        m = {"vlt_aaa": "S"}
        self.assertEqual(subst.substitute_text("vlt_aaa vlt_aaa", m), "S S")


class AuthorizeUseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))
        self.gw.db.sync_entries([
            {"name": "OK", "host": "a.example", "tier_min": "agent"},
            {"name": "WILD", "host": "*.example", "tier_min": "agent"},
            {"name": "HIGH", "host": "a.example", "tier_min": "trusted"},
            {"name": "APPROVAL", "host": "a.example", "tier_min": "agent",
             "needs_approval": True},
            {"name": "NOHOST", "host": None, "tier_min": "agent"},
        ])
        self.gw.db.add_principal("p", "agent", "agent", "h")
        self.p = self.gw.db.principal("p")

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def _cap(self, entry, ttl=60):
        ph = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        self.gw.db.add_capability(ph, entry, "p", int(time.time()) + ttl)
        return ph

    def test_allow_when_host_and_tier_match(self):
        ph = self._cap("OK")
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["decision"], "allow")
        self.assertEqual(d["entry"], "OK")

    def test_wildcard_host_allows_subdomain(self):
        ph = self._cap("WILD")
        self.assertEqual(
            self.gw.authorize_use(self.p, ph, "api.example")["decision"], "allow")

    def test_unknown_placeholder_denied(self):
        d = self.gw.authorize_use(self.p, "vlt_" + "z" * 40, "a.example")
        self.assertEqual((d["decision"], d["reason"]), ("deny", "unknown_placeholder"))

    def test_foreign_placeholder_denied(self):
        self.gw.db.add_principal("other", "agent", "agent", "h2")
        ph = tokens.mint_token(tokens.CAPABILITY_PREFIX)
        self.gw.db.add_capability(ph, "OK", "other", int(time.time()) + 60)
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["reason"], "foreign_placeholder")

    def test_expired_placeholder_denied(self):
        ph = self._cap("OK", ttl=-1)
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["reason"], "expired_placeholder")

    def test_host_mismatch_denied(self):
        ph = self._cap("OK")
        d = self.gw.authorize_use(self.p, ph, "evil.example")
        self.assertEqual(d["reason"], "host_mismatch")

    def test_entry_without_host_never_allows(self):
        ph = self._cap("NOHOST")
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["decision"], "deny")

    def test_tier_insufficient_denied(self):
        ph = self._cap("HIGH")
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual(d["reason"], "tier")

    def test_needs_approval_holds(self):
        ph = self._cap("APPROVAL")
        d = self.gw.authorize_use(self.p, ph, "a.example")
        self.assertEqual((d["decision"], d["reason"]), ("hold", "needs_approval"))

    def test_materialize_fails_closed_when_store_down(self):
        value, err = self.gw.materialize("OK")
        self.assertIsNone(value)
        self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
