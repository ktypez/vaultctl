"""Tests for the gateway's MITM certificate authority (docs/gateway.md §11).

The CA needs mitmproxy; skipped where it is not installed so the rest of the
suite still runs (``pip install mitmproxy`` to exercise it).

Run with: python -m unittest discover -s tests
"""
import os
import tempfile
import unittest

try:
    import mitmproxy  # noqa: F401
    HAS_MITM = True
except Exception:  # pragma: no cover - depends on environment
    HAS_MITM = False

from vaultgw import ca


@unittest.skipUnless(HAS_MITM, "mitmproxy not installed")
class CaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ca_dir = os.path.join(self.tmp.name, "ca")

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_ca_before_creation(self):
        self.assertIsNone(ca.cert_path(self.ca_dir))
        self.assertIsNone(ca.cert_pem(self.ca_dir))

    def test_creates_ca_with_tight_key_permissions(self):
        cert = ca.ensure_ca(self.ca_dir)
        self.assertTrue(os.path.exists(cert))
        self.assertEqual(os.stat(self.ca_dir).st_mode & 0o777, 0o700)
        key = os.path.join(self.ca_dir, ca.CA_KEY_FILE)
        self.assertEqual(os.stat(key).st_mode & 0o777, 0o600)
        self.assertEqual(ca.cert_path(self.ca_dir), cert)

    def test_public_cert_is_exportable_and_has_no_private_key(self):
        ca.ensure_ca(self.ca_dir)
        pem = ca.cert_pem(self.ca_dir)
        self.assertIsNotNone(pem)
        self.assertIn(b"BEGIN CERTIFICATE", pem)
        self.assertNotIn(b"PRIVATE KEY", pem)

    def test_ensure_ca_is_idempotent(self):
        first = ca.ensure_ca(self.ca_dir)
        pem1 = ca.cert_pem(self.ca_dir)
        second = ca.ensure_ca(self.ca_dir)
        self.assertEqual(first, second)
        self.assertEqual(pem1, ca.cert_pem(self.ca_dir))


if __name__ == "__main__":
    unittest.main()
