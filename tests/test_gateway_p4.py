"""Tests for P4: raw-bytes delivery (--fd/--credfile) and v2 envelope re-wrap
(docs/gateway.md §4.1, §7, §9, §14).

Transport-independent parts run with fakes; one class drives the **real** store
internal surface end to end, then takes the store offline and proves the
gateway still resolves from its local envelope.

Run with: python -m unittest discover -s tests
"""
import os
import stat
import sys
import tempfile
import unittest

from vaultgw import deliver, envelope, tokens
from vaultgw.config import Config
from vaultgw.core import Gateway

from vaultctl import app as vault


def make_config(tmp, **over) -> Config:
    cfg = Config(
        db_path=os.path.join(tmp, "gateway.db"),
        pepper_file=os.path.join(tmp, "pepper"),
        store_socket=os.path.join(tmp, "internal.sock"),
        store_token_file=os.path.join(tmp, "internal.token"),
        ca_dir=os.path.join(tmp, "ca"),
        envelope_key_file=os.path.join(tmp, "envelope.key"),
        admin_port=0,
    )
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


class FakeStore:
    """Minimal stand-in for StoreClient (unit tests only)."""

    def __init__(self, values, rewrap_status=200):
        self.values = values
        self.rewrap_status = rewrap_status

    def unlocked(self):
        return True

    def health(self):
        return {"ok": True, "unlocked": True}

    def entries(self):
        return [{"name": n, "host": None, "tier_min": "agent",
                 "needs_approval": False} for n in self.values]

    def materialize(self, name, request_id=None):
        if name in self.values:
            return 200, {"name": name, "value": self.values[name]}
        return 404, {"error": "not found"}

    def rewrap(self, names, recipient_hex):
        if self.rewrap_status != 200:
            return self.rewrap_status, {}
        pub = bytes.fromhex(recipient_hex)
        out = {n: envelope.wrap(pub, self.values[n].encode("utf-8")).hex()
               for n in names if n in self.values}
        return 200, {"entries": out}


# --------------------------------------------------------------------------- #
# Envelope codec
# --------------------------------------------------------------------------- #
class EnvelopeCodecTests(unittest.TestCase):
    def setUp(self):
        self.priv, self.pub = envelope.generate_keypair()

    def test_public_from_private_matches(self):
        self.assertEqual(envelope.public_from_private(self.priv), self.pub)

    def test_roundtrip(self):
        blob = envelope.wrap(self.pub, b"sk-secret-value")
        self.assertNotIn(b"sk-secret-value", blob)
        self.assertEqual(envelope.unwrap(self.priv, blob), b"sk-secret-value")

    def test_wrong_key_fails(self):
        other_priv, _ = envelope.generate_keypair()
        blob = envelope.wrap(self.pub, b"x")
        with self.assertRaises(Exception):
            envelope.unwrap(other_priv, blob)

    def test_tamper_fails(self):
        blob = bytearray(envelope.wrap(self.pub, b"x"))
        blob[-1] ^= 0x01
        with self.assertRaises(Exception):
            envelope.unwrap(self.priv, bytes(blob))

    def test_bad_version_fails(self):
        blob = bytearray(envelope.wrap(self.pub, b"x"))
        blob[0] = 0x09
        with self.assertRaises(ValueError):
            envelope.unwrap(self.priv, bytes(blob))

    def test_short_blob_fails(self):
        with self.assertRaises(ValueError):
            envelope.unwrap(self.priv, b"\x01abc")

    def test_keypair_file_is_0600_and_stable(self):
        path = os.path.join(tempfile.mkdtemp(), "envelope.key")
        priv, pub = envelope.load_or_create_keypair(path)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        self.assertEqual(mode, 0o600)
        again_priv, again_pub = envelope.load_or_create_keypair(path)
        self.assertEqual((priv, pub), (again_priv, again_pub))

    def test_store_and_gateway_codec_interoperate(self):
        """The store's wrap must be openable by the gateway's unwrap."""
        blob = vault._envelope_wrap(self.pub, b"store-produced-secret")
        self.assertEqual(envelope.unwrap(self.priv, blob),
                         b"store-produced-secret")


# --------------------------------------------------------------------------- #
# Materialize prefers the local envelope
# --------------------------------------------------------------------------- #
class EnvelopeMaterializeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))
        self.gw.db.sync_entries([{"name": "K", "host": "a.example",
                                  "tier_min": "agent"}])

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def test_uses_envelope_when_store_is_offline(self):
        # Point the store at a socket that does not exist.
        self.gw.store = FakeStore({})           # has no entries -> would 404
        blob = envelope.wrap(self.gw.envelope_public_key(), b"offline-secret")
        self.gw.db.put_envelope("K", blob)
        value, err = self.gw.materialize("K")
        self.assertEqual((value, err), ("offline-secret", None))

    def test_corrupt_envelope_fails_closed(self):
        self.gw.store = FakeStore({"K": "store-secret"})
        self.gw.db.put_envelope("K", b"\x01\x02\x03")
        value, err = self.gw.materialize("K")
        self.assertIsNone(value)
        self.assertEqual(err, "envelope_undecryptable")

    def test_envelope_prefer_off_falls_back_to_store(self):
        self.gw.config.envelope_prefer = False
        self.gw.store = FakeStore({"K": "store-secret"})
        blob = envelope.wrap(self.gw.envelope_public_key(), b"stale")
        self.gw.db.put_envelope("K", blob)
        value, _ = self.gw.materialize("K")
        self.assertEqual(value, "store-secret")


# --------------------------------------------------------------------------- #
# sync_envelopes through a fake store
# --------------------------------------------------------------------------- #
class SyncEnvelopesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))
        self.gw.db.sync_entries([
            {"name": "A", "host": "a.example", "tier_min": "agent"},
            {"name": "B", "host": "b.example", "tier_min": "agent"},
        ])

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def test_sync_stores_only_ciphertext(self):
        self.gw.store = FakeStore({"A": "secret-a", "B": "secret-b"})
        result = self.gw.sync_envelopes()
        self.assertEqual(result["synced"], 2)
        self.assertEqual(result["failed"], [])
        row = self.gw.db.get_envelope("A")
        self.assertNotIn(b"secret-a", bytes(row["blob"]))
        value, _ = self.gw.materialize("A")
        self.assertEqual(value, "secret-a")

    def test_sync_reports_missing_entries(self):
        self.gw.store = FakeStore({"A": "secret-a"})   # B absent
        result = self.gw.sync_envelopes()
        self.assertEqual(result["synced"], 1)
        self.assertEqual(result["failed"], ["B"])

    def test_sync_falls_back_when_store_lacks_rewrap(self):
        self.gw.store = FakeStore({"A": "secret-a", "B": "secret-b"},
                                  rewrap_status=501)
        result = self.gw.sync_envelopes()
        self.assertEqual(result["synced"], 2)
        value, _ = self.gw.materialize("B")
        self.assertEqual(value, "secret-b")

    def test_sync_subset(self):
        self.gw.store = FakeStore({"A": "secret-a", "B": "secret-b"})
        result = self.gw.sync_envelopes(["B"])
        self.assertEqual(result["synced"], 1)
        self.assertIsNone(self.gw.db.get_envelope("A"))
        self.assertIsNotNone(self.gw.db.get_envelope("B"))

    def test_clear_envelopes(self):
        self.gw.store = FakeStore({"A": "secret-a"})
        self.gw.sync_envelopes()
        self.assertEqual(self.gw.clear_envelopes(), 1)
        self.assertEqual(self.gw.list_envelopes(), [])


# --------------------------------------------------------------------------- #
# Delivery policy
# --------------------------------------------------------------------------- #
class DeliveryPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gw = Gateway(make_config(self.tmp.name))
        self.gw.store = FakeStore({"SVC": "svc-secret", "AGENT": "agent-secret",
                                   "APPROVE": "danger-secret"})
        self.gw.db.sync_entries([
            {"name": "SVC", "host": "a.example", "tier_min": "service"},
            {"name": "AGENT", "host": "a.example", "tier_min": "agent"},
            {"name": "APPROVE", "host": "a.example", "tier_min": "service",
             "needs_approval": True},
        ])

    def tearDown(self):
        self.gw.db.close()
        self.tmp.cleanup()

    def _principal(self, name, tier):
        self.gw.db.add_principal(name, "service" if tier == "service" else "human",
                                 tier, "h")
        return self.gw.db.principal(name)

    def test_agent_tier_cannot_use_raw_delivery(self):
        p = self._principal("ag", "agent")
        d = self.gw.authorize_delivery(p, "SVC")
        self.assertEqual((d["decision"], d["reason"]),
                         ("deny", "tier_not_deliverable"))
        value, err = self.gw.fetch_for_delivery(p, "SVC")
        self.assertIsNone(value)

    def test_service_tier_delivers_a_service_entry(self):
        p = self._principal("svc", "service")
        value, err = self.gw.fetch_for_delivery(p, "SVC")
        self.assertEqual((value, err), ("svc-secret", None))

    def test_service_tier_cannot_deliver_an_agent_entry(self):
        p = self._principal("svc", "service")
        d = self.gw.authorize_delivery(p, "AGENT")
        self.assertEqual((d["decision"], d["reason"]), ("deny", "tier"))

    def test_trusted_tier_delivers_an_agent_entry(self):
        p = self._principal("root", "trusted")
        value, err = self.gw.fetch_for_delivery(p, "AGENT")
        self.assertEqual((value, err), ("agent-secret", None))

    def test_unknown_entry_is_denied(self):
        p = self._principal("svc", "service")
        d = self.gw.authorize_delivery(p, "NOPE")
        self.assertEqual(d["reason"], "unknown_entry")

    def test_needs_approval_requires_a_live_allow(self):
        p = self._principal("svc", "service")
        value, err = self.gw.fetch_for_delivery(p, "APPROVE")
        self.assertIsNone(value)
        self.assertEqual(err, "needs_approval")

    def test_approval_is_single_shot_for_delivery(self):
        p = self._principal("svc", "service")
        pending = self.gw.request_approval(
            p, self.gw.db.get_entry("APPROVE"), "GET", "a.example", "/x")
        self.gw.decide_approval(pending["id"], "allow")
        value, err = self.gw.fetch_for_delivery(p, "APPROVE")
        self.assertEqual((value, err), ("danger-secret", None))
        # consumed: the next delivery holds again
        value, err = self.gw.fetch_for_delivery(p, "APPROVE")
        self.assertIsNone(value)
        self.assertEqual(err, "needs_approval")


# --------------------------------------------------------------------------- #
# Delivery mechanism (fd / credfile)
# --------------------------------------------------------------------------- #
class DeliveryMechanismTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _runner(self, use_credfile, name="secret"):
        """A child that copies the delivered value to a known file.

        It also records the fd number / path and whether the value leaked into
        the environment, so the test can assert the delivery channel.
        """
        reader = (
            "import os,sys\n"
            "dst=sys.argv[1]\n"
            "if os.environ.get('VAULTGW_CREDFILE'):\n"
            "    loc=os.environ['VAULTGW_CREDFILE']\n"
            "    val=open(loc,'rb').read()\n"
            "else:\n"
            "    loc=os.environ['VAULTGW_CRED_FD']\n"
            "    val=open('/proc/self/fd/'+loc,'rb').read()\n"
            "open(dst+'.loc','w').write(loc)\n"
            "open(dst,'wb').write(val)\n"
            "open(dst+'.leak','w').write(str('APPLESEED' in "
            "repr(dict(os.environ))).lower())\n"
        )
        dst = os.path.join(self.tmp.name, "out")
        argv = [sys.executable, "-c", reader, dst]
        return argv, dst

    def test_make_secret_fd_position_and_content(self):
        fd = deliver.make_secret_fd(b"hunter2")
        try:
            self.assertEqual(os.read(fd, 100), b"hunter2")
            self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 7)
            self.assertTrue(os.get_inheritable(fd))
        finally:
            os.close(fd)

    def test_fd_delivery_never_puts_value_in_env(self):
        argv, dst = self._runner(use_credfile=False)
        code = deliver.run_delivery(argv, "APPLESEED", use_credfile=False)
        self.assertEqual(code, 0)
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"APPLESEED")
        with open(dst + ".loc") as f:
            self.assertTrue(f.read().strip().isdigit())
        with open(dst + ".leak") as f:
            self.assertEqual(f.read(), "false")

    def test_credfile_delivery_and_cleanup(self):
        argv, dst = self._runner(use_credfile=True)
        code = deliver.run_delivery(argv, "APPLESEED", use_credfile=True,
                                    credfile_name="key")
        self.assertEqual(code, 0)
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"APPLESEED")
        with open(dst + ".loc") as f:
            path = f.read().strip()
        with open(dst + ".leak") as f:
            self.assertEqual(f.read(), "false")
        # the credential file (and its dir) are gone once the child exits
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.dirname(path)))

    def test_write_credential_file_permissions(self):
        path = deliver.write_credential_file(b"x", self.tmp.name, "t")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o400)


# --------------------------------------------------------------------------- #
# End to end against the real store internal surface
# --------------------------------------------------------------------------- #
class StoreRewrapEndToEndTests(unittest.TestCase):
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
        resp = self.client.post(
            "/api/setup",
            json={"password": "correct horse battery staple",
                  "confirm": "correct horse battery staple"})
        self.csrf = resp.get_json()["csrf"]
        self.client.post("/api/entries",
                         headers={"X-CSRF-Token": self.csrf},
                         json={"name": "TOKEN", "value": "sk-live-123",
                               "host": "api.example", "tier_min": "service"})

    def tearDown(self):
        vault.stop_internal_api()
        vault._sessions.clear()
        for name, value in self.old.items():
            setattr(vault, name, value)
        self.tmp.cleanup()

    def _gateway(self):
        cfg = make_config(self.tmp.name,
                          store_socket=vault.INTERNAL_SOCKET,
                          store_token_file=vault.INTERNAL_TOKEN_FILE)
        return Gateway(cfg)

    def test_rewrap_then_offline_materialize(self):
        vault.start_internal_api()
        gw = self._gateway()
        try:
            gw.sync_entries()
            result = gw.sync_envelopes()
            self.assertEqual(result["synced"], 1)
            self.assertEqual(result["failed"], [])
            # ciphertext only on disk
            row = gw.db.get_envelope("TOKEN")
            self.assertNotIn(b"sk-live-123", bytes(row["blob"]))
            self.assertEqual(gw.materialize("TOKEN")[0], "sk-live-123")
            # now take the store fully offline (and lock it)
            vault.stop_internal_api()
            vault._sessions.clear()
            value, err = gw.materialize("TOKEN")
            self.assertEqual((value, err), ("sk-live-123", None))
        finally:
            gw.db.close()

    def test_scoped_store_refuses_rewrap_out_of_scope(self):
        vault.INTERNAL_SCOPE = ["OTHER_*"]
        vault.start_internal_api()
        gw = self._gateway()
        try:
            gw.sync_entries()
            result = gw.sync_envelopes()
            self.assertEqual(result["synced"], 0)
            self.assertEqual(result["failed"], ["TOKEN"])
        finally:
            gw.db.close()


if __name__ == "__main__":
    unittest.main()
