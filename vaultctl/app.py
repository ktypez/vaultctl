#!/usr/bin/env python3
"""
vaultctl
==========
A small localhost-only web service that stores secret key/value entries
encrypted at rest. Access is gated by a single master password.

Security model
--------------
* Master password is NEVER stored. Only a PBKDF2 salt + a verifier blob are
  kept on disk.
* Key derivation: PBKDF2-HMAC-SHA256 (600k iterations) -> 32-byte key.
* Encryption:     AES-256-GCM with a fresh random 12-byte nonce per value.
* Unlock:         decrypt the verifier blob; if it matches, the password is
                  correct and the derived key is held only in server memory
                  for the lifetime of the session.
* Sessions:       an opaque random token cookie mapped to an in-memory session
                  (holds the derived key). Everything is wiped on restart.
* CSRF:           state-changing requests must send X-CSRF-Token.
* Brute force:    failed unlock attempts trigger an increasing delay.

The master key lives only in RAM while unlocked; restart = re-unlock.
"""

import os
import json
import time
import hmac
import re
import secrets
import threading

from flask import (
    Flask, request, jsonify, redirect,
)

from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("VAULT_DATA_DIR", BASE_DIR)
os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
try:
    os.chmod(DATA_DIR, 0o700)
except OSError:
    pass
VAULT_PATH = os.path.join(DATA_DIR, "credentials.enc")

HOST = os.environ.get("VAULT_HOST", "127.0.0.1")
PORT = int(os.environ.get("VAULT_PORT", "8787"))

KDF_NAME = "pbkdf2-hmac-sha256"
ITERATIONS = int(os.environ.get("VAULT_ITERATIONS", "600000"))  # OWASP-ish
SALT_LEN = 16
NONCE_LEN = 12

SESSION_TTL = int(os.environ.get("VAULT_SESSION_TTL", str(30 * 60)))  # seconds
COOKIE_NAME = "sid"
SESSIONS_FILE = os.path.join(DATA_DIR, "sessions.json")
AUDIT_PATH = os.path.join(DATA_DIR, "audit.jsonl")
AUDIT_MAX_READ = 1000
COOKIE_SECURE = os.environ.get("VAULT_COOKIE_SECURE", "0").lower() in ("1", "true", "yes")

# Internal surface for the credentials gateway (see docs/gateway.md §4.1).
# A unix-socket HTTP API over which the gateway pulls metadata and materializes
# values. Off by default; enabled with VAULT_INTERNAL=1 (the systemd unit sets
# it). Guarded by a 0600 bearer-token file and filesystem permissions.
INTERNAL_ENABLED = os.environ.get("VAULT_INTERNAL", "0").lower() in ("1", "true", "yes")
INTERNAL_SOCKET = os.environ.get(
    "VAULT_INTERNAL_SOCKET", os.path.join(DATA_DIR, "internal.sock"))
INTERNAL_TOKEN_FILE = os.environ.get(
    "VAULT_INTERNAL_TOKEN_FILE", os.path.join(DATA_DIR, "internal.token"))
# Optional glob allow-list of entry names the gateway may materialize
# (empty = all entries). Comma-separated, e.g. "OPENROUTER_*,NOUS_*".
INTERNAL_SCOPE = [p for p in os.environ.get("VAULT_INTERNAL_SCOPE", "").split(",") if p.strip()]
# Socket permissions. 0600 works when store and gateway share a uid; with the
# P3 uid split, set mode 0660 and a group (name or numeric gid) the gateway is
# in, e.g. VAULT_INTERNAL_SOCKET_MODE=660 VAULT_INTERNAL_SOCKET_GROUP=vaultgw.
INTERNAL_SOCKET_MODE = int(os.environ.get("VAULT_INTERNAL_SOCKET_MODE", "600"), 8)
INTERNAL_SOCKET_GROUP = os.environ.get("VAULT_INTERNAL_SOCKET_GROUP", "").strip()
# The bearer-token file the gateway reads. Same treatment as the socket: 0600
# for a shared uid, 0640 + a group for the P3 uid split.
INTERNAL_TOKEN_MODE = int(os.environ.get("VAULT_INTERNAL_TOKEN_MODE", "600"), 8)
# Service unlock (P3): a 0400 file holding the master password, read once at
# start so the store can serve the gateway without a browser session. Under
# systemd this is a LoadCredential file, e.g.
# VAULT_UNLOCK_CREDENTIAL=$CREDENTIALS_DIRECTORY/master_password.
UNLOCK_CREDENTIAL = os.environ.get("VAULT_UNLOCK_CREDENTIAL", "").strip()
_internal_server = None
# Key derived from the service credential, held only in RAM. Never logged.
_service_key = None

MIN_PASSWORD_LEN = 8
MAX_FAIL_BEFORE_DELAY = 5
DELAY_CAP = 10.0

VERIFIER_PLAINTEXT = b"credentials-vault::unlock::ok\x00END"

# Entry names must be storable and routable: the web UI and the Go CLI share
# this contract (CLI: client.ValidName — regex ^[A-Za-z0-9_.\-]+$, 1-128 chars).
NAME_RE = re.compile(r"[A-Za-z0-9_.\-]+")
INVALID_NAME_MSG = "invalid name: use letters, numbers, . - _ (1-128 chars)"


def valid_name(name) -> bool:
    return (
        isinstance(name, str)
        and 1 <= len(name) <= 128
        and NAME_RE.fullmatch(name) is not None
    )

# --------------------------------------------------------------------------- #
# App + in-memory state
# --------------------------------------------------------------------------- #
app = Flask(__name__)
app.secret_key = secrets.token_bytes(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    JSON_SORT_KEYS=False,
)


@app.after_request
def _security_headers(resp):
    # The vault serves the API only; keep responses non-executable and non-
    # frameable. The Svelte app's CSP lives on the web proxy (serve.py).
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


_sessions = {}          # token -> {key, expires, csrf}
_sessions_lock = threading.Lock()

# Brute-force tracking: per-IP buckets (an attacker from one address must not
# lock the service out for everyone), with a global bucket fallback when the
# peer address is unknown. After MAX_FAIL_BEFORE_DELAY failures per bucket,
# each further attempt is floored at MIN_ATTEMPT_GAP; the count resets after
# FAIL_RESET_AFTER seconds without a failure or on a successful unlock.
MIN_ATTEMPT_GAP = 60.0
FAIL_RESET_AFTER = 120.0

_fail = {"count": 0, "reset_at": 0.0, "blocked_until": 0.0, "last_attempt": 0.0}
_fail_by_ip = {}        # ip -> same shape as _fail
_fail_lock = threading.Lock()

# Bound the IP-keyed map: it lives in RAM on the unlock endpoint's failure path.
_FAIL_IP_MAX = 10_000


# --------------------------------------------------------------------------- #
# Crypto helpers
# --------------------------------------------------------------------------- #
def derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(password.encode("utf-8"))


def encrypt(key: bytes, plaintext: bytes) -> tuple:
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, None)
    return nonce, ct


def decrypt(key: bytes, nonce: bytes, ct: bytes) -> bytes:
    return AESGCM(key).decrypt(nonce, ct, None)


# --------------------------------------------------------------------------- #
# Vault persistence
# --------------------------------------------------------------------------- #
def vault_exists() -> bool:
    return os.path.exists(VAULT_PATH)


def load_vault() -> dict:
    with open(VAULT_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_vault(data: dict) -> None:
    # Create the temporary file with restrictive permissions before writing.
    tmp = VAULT_PATH + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, VAULT_PATH)
        try:
            dfd = os.open(DATA_DIR, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Session helpers
# --------------------------------------------------------------------------- #
def get_session():
    """Return (token, session) for a valid, unexpired session, else (None, None)."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None, None
    with _sessions_lock:
        s = _sessions.get(token)
        if not s:
            return None, None
        if s["expires"] < time.time():
            _sessions.pop(token, None)
            return None, None
        s["expires"] = time.time() + SESSION_TTL
        return token, s


def require_auth():
    """Session check only (used for read-only GET endpoints)."""
    token, s = get_session()
    if not s:
        return None, None, (jsonify({"error": "locked"}), 401)
    return token, s, None


def auth():
    """Session + CSRF check (used for state-changing endpoints)."""
    token, s, err = require_auth()
    if err:
        return token, s, err
    csrf = request.headers.get("X-CSRF-Token", "")
    if not hmac.compare_digest(csrf, s["csrf"]):
        return None, None, (jsonify({"error": "invalid request (bad CSRF token)"}), 403)
    return token, s, None


def new_session(key: bytes) -> tuple:
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        _sessions[token] = {
            "key": key,
            "expires": time.time() + SESSION_TTL,
            "csrf": secrets.token_urlsafe(24),
        }
        csrf = _sessions[token]["csrf"]
    return token, csrf


def destroy_session(token: str) -> None:
    with _sessions_lock:
        _sessions.pop(token, None)


def set_unlock_cookie(resp, token: str):
    # Browser session cookie; in-memory server expiry is authoritative.
    resp.set_cookie(
        COOKIE_NAME, token,
        httponly=True, samesite="Lax", secure=COOKIE_SECURE,
        path="/",
    )
    return resp


def _bucket_for_ip(ip):
    """Return the failure-tracking bucket for a peer address.

    Caller holds _fail_lock. Without a usable address (unknown peer), the
    global bucket is used; at _FAIL_IP_MAX the stalest entry is evicted.
    """
    if not ip:
        return _fail
    bucket = _fail_by_ip.get(ip)
    if bucket is None:
        if len(_fail_by_ip) >= _FAIL_IP_MAX:
            oldest = min(_fail_by_ip, key=lambda k: _fail_by_ip[k]["reset_at"])
            del _fail_by_ip[oldest]
        bucket = _fail_by_ip[ip] = {
            "count": 0, "reset_at": 0.0, "blocked_until": 0.0, "last_attempt": 0.0,
        }
    return bucket


def _request_ip():
    """Peer address of the current unlock request, or "" when unknown."""
    try:
        return request.remote_addr or ""
    except RuntimeError:
        return ""


def _bruteforce_delay(ip=None) -> int:
    """Return a Retry-After value instead of sleeping inside a request thread."""
    with _fail_lock:
        bucket = _bucket_for_ip(ip)
        now = time.time()
        if now >= bucket["reset_at"] and now >= bucket["blocked_until"]:
            bucket["count"] = 0
            bucket["blocked_until"] = 0.0
        gap = 0.0
        if bucket["count"] >= MAX_FAIL_BEFORE_DELAY and bucket["last_attempt"]:
            # Floor repeated failures per address: no more than about one
            # attempt per MIN_ATTEMPT_GAP, so patience alone cannot crack an
            # 8+ character password while nobody else is affected.
            gap = MIN_ATTEMPT_GAP - (now - bucket["last_attempt"])
        retry = max(gap, bucket["blocked_until"] - now)
        if retry > 0:
            return max(0, int(retry + 0.999))
        bucket["last_attempt"] = now
        return 0


def _record_failure(ip=None):
    with _fail_lock:
        bucket = _bucket_for_ip(ip)
        now = time.time()
        if now >= bucket["reset_at"] and now >= bucket["blocked_until"]:
            bucket["count"] = 0
        bucket["count"] += 1
        bucket["reset_at"] = now + FAIL_RESET_AFTER
        bucket["last_attempt"] = now
        if bucket["count"] >= MAX_FAIL_BEFORE_DELAY:
            delay = min(60.0, 5.0 * (2 ** (bucket["count"] - MAX_FAIL_BEFORE_DELAY)))
            bucket["blocked_until"] = max(bucket["blocked_until"], now + delay)


def _record_success(ip=None):
    with _fail_lock:
        bucket = _bucket_for_ip(ip)
        bucket["count"] = 0
        bucket["reset_at"] = 0.0
        bucket["blocked_until"] = 0.0


# ---------------------------------------------------------------------------
# Audit logging (JSONL, never values)
# ---------------------------------------------------------------------------
def audit(action: str, name: str, decision: str, reason: str, detail=None) -> None:
    """Append one JSONL audit record. Never stores secret values."""
    try:
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "action": action,
            "name": name,
            "decision": decision,
            "reason": reason,
        }
        if detail:
            rec["detail"] = detail
        try:
            rec["remote"] = request.remote_addr
        except RuntimeError:
            pass
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        fd = os.open(AUDIT_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Internal surface (store side) — the gateway's only entry point
# ---------------------------------------------------------------------------
def _credential_is_private(path: str, st) -> bool:
    """Whether a credential file is safe to read for service unlock (P3).

    A credential must never be world-readable/-writable, nor writable by its
    group. systemd's ``LoadCredential=`` delivers the file at mode ``0440``
    inside a private ``0700`` tmpfs, with an ACL granting *only* the service
    user read access — the group-read bit there is systemd's, not a leak, so we
    accept it when the file lives in ``$CREDENTIALS_DIRECTORY`` and is otherwise
    gated by the directory. Anywhere else we require owner-only access.
    """
    if st.st_mode & (0o007 | 0o020):
        return False
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if cred_dir and os.path.dirname(os.path.abspath(path)) == os.path.abspath(cred_dir):
        return True
    return not (st.st_mode & 0o077)


def try_service_unlock() -> bool:
    """Unlock the store from a credential file, once, at start (P3).

    The file holds the master password and must be private (see
    ``_credential_is_private``) — normally it is systemd's ``LoadCredential=``.
    The password is read, used to derive and verify the key, then dropped; only
    the derived key stays in RAM. Any failure leaves the store **locked** (fail
    closed).
    """
    global _service_key
    path = UNLOCK_CREDENTIAL
    if not path:
        return False
    try:
        st = os.stat(path)
    except OSError as exc:
        app.logger.warning("service credential unavailable (%s); staying locked", exc)
        audit("service_unlock", "*", "deny", "credential_unavailable")
        return False
    if not _credential_is_private(path, st):
        app.logger.warning("service credential %s is not private; refusing", path)
        audit("service_unlock", "*", "deny", "credential_insecure")
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            password = f.read().rstrip("\r\n")
        vault = load_vault()
        key = derive_key(password, bytes.fromhex(vault["salt"]),
                         vault.get("iterations", ITERATIONS))
        pt = decrypt(key, bytes.fromhex(vault["verifier"]["nonce"]),
                     bytes.fromhex(vault["verifier"]["ct"]))
        ok = hmac.compare_digest(pt, VERIFIER_PLAINTEXT)
    except Exception:
        ok = False
    finally:
        password = None
    if not ok:
        app.logger.warning("service credential did not unlock the vault")
        audit("service_unlock", "*", "deny", "bad_password")
        return False
    _service_key = key
    audit("service_unlock", "*", "allow", "ok")
    return True


def live_key():
    """Return the derived key from a service unlock or any live session.

    Service mode: a key derived from the start-up credential (P3) outlives
    browser sessions, so the gateway keeps working without one. Failing that,
    any live browser session provides the key. The internal surface is never
    bound to a browser session, only to the (filesystem + bearer-token)
    gateway boundary.
    """
    if _service_key is not None:
        return _service_key
    with _sessions_lock:
        now = time.time()
        for s in _sessions.values():
            if s["expires"] >= now:
                return s["key"]
    return None


def _internal_entries():
    try:
        return load_vault()["entries"]
    except Exception:
        return {}


def _internal_materialize(name):
    """Return (status, payload) for /internal/materialize. Never raises."""
    key = live_key()
    if key is None:
        return 423, {"error": "locked"}
    entry = _internal_entries().get(name)
    if not entry:
        return 404, {"error": "not found"}
    try:
        value = decrypt(key, bytes.fromhex(entry["nonce"]),
                        bytes.fromhex(entry["ct"]))
    except Exception:
        return 500, {"error": "decryption failed"}
    return 200, {"name": name, "value": value.decode("utf-8", "replace")}


# --- v2 envelope re-wrap (docs/gateway.md §4.1) ---------------------------- #
# The store only ever *wraps* to the gateway's X25519 public key; it never holds
# the matching private key, so a compromise after re-wrap cannot open the
# envelopes. The blob format must match vaultgw/envelope.py.
_ENVELOPE_VERSION = 0x01
_ENVELOPE_INFO = b"vaultgw-envelope-v1"


def _envelope_wrap(public_raw: bytes, plaintext: bytes) -> bytes:
    ephemeral = X25519PrivateKey.generate()
    ephemeral_pub = ephemeral.public_key().public_bytes_raw()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(public_raw))
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
               info=_ENVELOPE_INFO).derive(shared)
    nonce = secrets.token_bytes(NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext, ephemeral_pub)
    return bytes([_ENVELOPE_VERSION]) + ephemeral_pub + nonce + ct


def _internal_rewrap(names, recipient_hex):
    """Return ``{name: hex_blob}`` re-encrypted to the gateway's public key.

    Only while unlocked; each value is decrypted with the live key and
    immediately re-wrapped. A name that cannot be read is omitted (the gateway
    reports it as a failed re-wrap) rather than aborting the whole batch.
    """
    key = live_key()
    if key is None:
        return {}
    try:
        recipient = bytes.fromhex(recipient_hex)
    except (ValueError, TypeError):
        return {}
    if len(recipient) != 32:
        return {}
    entries = _internal_entries()
    out = {}
    for name in names:
        entry = entries.get(name)
        if not entry:
            continue
        try:
            value = decrypt(key, bytes.fromhex(entry["nonce"]),
                            bytes.fromhex(entry["ct"]))
            out[name] = _envelope_wrap(recipient, value).hex()
        except Exception:
            continue
    return out


def start_internal_api():
    """Bind the internal gateway surface and serve it on a daemon thread."""
    global _internal_server
    if _internal_server is not None:
        return _internal_server
    try:
        from . import internal_api
    except ImportError:  # running as a script (python app.py)
        import internal_api
    socket_gid = None
    if INTERNAL_SOCKET_GROUP:
        try:
            if INTERNAL_SOCKET_GROUP.isdigit():
                socket_gid = int(INTERNAL_SOCKET_GROUP)
            else:
                import grp
                socket_gid = grp.getgrnam(INTERNAL_SOCKET_GROUP).gr_gid
        except (KeyError, OSError):
            app.logger.warning("unknown internal socket group %r; not chgrp-ing",
                               INTERNAL_SOCKET_GROUP)
    _internal_server = internal_api.start(
        socket_path=INTERNAL_SOCKET,
        token_file=INTERNAL_TOKEN_FILE,
        consumer="gateway",
        allow=INTERNAL_SCOPE,
        entries_fn=_internal_entries,
        materialize_fn=_internal_materialize,
        unlocked_fn=lambda: live_key() is not None,
        audit_fn=audit,
        rewrap_fn=_internal_rewrap,
        socket_mode=INTERNAL_SOCKET_MODE,
        socket_gid=socket_gid,
        token_mode=INTERNAL_TOKEN_MODE,
        token_gid=socket_gid,
    )
    app.logger.info("internal gateway surface on %s", INTERNAL_SOCKET)
    return _internal_server


def stop_internal_api():
    global _internal_server
    if _internal_server is not None:
        _internal_server.shutdown()
        _internal_server.server_close()
        _internal_server = None


# ---------------------------------------------------------------------------
# Routes: audit (read-only, never contains values)
# ---------------------------------------------------------------------------
@app.get("/api/audit")
def api_audit():
    _t, s, err = require_auth()
    if err:
        return err
    n = request.args.get("n", "100")
    try:
        n = max(1, min(int(n), AUDIT_MAX_READ))
    except (TypeError, ValueError):
        n = 100
    if not os.path.exists(AUDIT_PATH):
        return jsonify({"entries": [], "total": 0})
    try:
        with open(AUDIT_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return jsonify({"entries": [], "total": 0})
    tail = lines[-n:]
    out = []
    for ln in tail:
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return jsonify({"entries": out, "total": len(lines)})


# ---------------------------------------------------------------------------
# Routes: UI (removed — backend is API-only; web UI lives in vaultctl-web/ (optional))
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return jsonify({"service": "vaultctl", "ui": "http://127.0.0.1:8788",
                    "api": "/api/status"}), 200


@app.get("/settings")
def settings():
    return redirect("/")


# --------------------------------------------------------------------------- #
# Routes: auth
# --------------------------------------------------------------------------- #
@app.post("/api/setup")
def api_setup():
    if vault_exists():
        return jsonify({"error": "Vault already initialized"}), 400
    data = request.json or {}
    password = data.get("password", "")
    confirm = data.get("confirm", "")
    if not isinstance(password, str) or not isinstance(confirm, str):
        return jsonify({"error": "password must be a string"}), 400
    if password != confirm:
        return jsonify({"error": "Passwords do not match"}), 400
    if len(password) < MIN_PASSWORD_LEN:
        return jsonify({"error": f"Password must be at least {MIN_PASSWORD_LEN} characters"}), 400

    salt = secrets.token_bytes(SALT_LEN)
    key = derive_key(password, salt, ITERATIONS)
    vnonce, vct = encrypt(key, VERIFIER_PLAINTEXT)
    save_vault({
        "version": 1,
        "kdf": KDF_NAME,
        "iterations": ITERATIONS,
        "salt": salt.hex(),
        "verifier": {"nonce": vnonce.hex(), "ct": vct.hex()},
        "entries": {},
    })
    token, csrf = new_session(key)
    resp = jsonify({"ok": True, "csrf": csrf})
    audit("setup", "*", "allow", "ok")
    return set_unlock_cookie(resp, token)


@app.post("/api/unlock")
def api_unlock():
    if not vault_exists():
        return jsonify({"error": "Vault not initialized"}), 400
    retry_after = _bruteforce_delay(_request_ip())
    if retry_after:
        return jsonify({"error": "Too many failed unlock attempts. Try again later."}), 429, {"Retry-After": str(retry_after)}

    data = request.json or {}
    password = data.get("password", "")
    vault = load_vault()
    salt = bytes.fromhex(vault["salt"])
    try:
        key = derive_key(password, salt, vault.get("iterations", ITERATIONS))
        pt = decrypt(key, bytes.fromhex(vault["verifier"]["nonce"]),
                     bytes.fromhex(vault["verifier"]["ct"]))
        ok = hmac.compare_digest(pt, VERIFIER_PLAINTEXT)
    except Exception:
        ok = False

    if not ok:
        _record_failure(_request_ip())
        audit("unlock", "*", "deny", "bad_password")
        return jsonify({"error": "Incorrect master password"}), 401

    _record_success(_request_ip())
    token, csrf = new_session(key)
    resp = jsonify({"ok": True, "csrf": csrf})
    audit("unlock", "*", "allow", "ok")
    return set_unlock_cookie(resp, token)


@app.post("/api/lock")
def api_lock():
    token, s, err = auth()
    if err:
        return err
    destroy_session(token)
    resp = jsonify({"ok": True})
    audit("lock", "*", "allow", "ok")
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/api/status")
def api_status():
    _t, s = get_session()
    if s is not None:
        # Re-hand the session's CSRF token to a browser that reloaded (or opened
        # a new tab) with a still-valid cookie but no in-memory token. The token
        # is useless without the HttpOnly session cookie, and cross-origin
        # readers cannot see this response, so exposing it here is safe.
        return jsonify({"initialized": vault_exists(), "unlocked": True,
                        "csrf": s["csrf"]})
    return jsonify({"initialized": vault_exists(), "unlocked": False})


# --------------------------------------------------------------------------- #
# Routes: entries
# --------------------------------------------------------------------------- #
def entry_meta(entry: dict) -> dict:
    """Non-secret gateway metadata for one entry (see docs/gateway.md §5)."""
    return {
        "host": entry.get("host"),
        "tier_min": entry.get("tier_min"),
        "needs_approval": bool(entry.get("needs_approval", False)),
    }

@app.get("/api/entries")
def list_entries():
    _t, s, err = require_auth()
    if err:
        audit("list", "*", "deny", "locked")
        return err
    vault = load_vault()
    names = sorted(vault["entries"].keys())
    meta = {name: entry_meta(vault["entries"][name]) for name in names}
    audit("list", "*", "allow", "ok", {"count": len(names)})
    return jsonify({"entries": names, "meta": meta})


@app.get("/api/entries/<name>")
def get_entry(name):
    _t, s, err = require_auth()
    if err:
        audit("get", name, "deny", "locked")
        return err
    e = load_vault()["entries"].get(name)
    if not e:
        audit("get", name, "deny", "not_found")
        return jsonify({"error": "not found"}), 404
    try:
        value = decrypt(s["key"], bytes.fromhex(e["nonce"]), bytes.fromhex(e["ct"]))
    except Exception:
        audit("get", name, "deny", "decrypt_failed")
        return jsonify({"error": "decryption failed"}), 500
    audit("get", name, "allow", "ok")
    return jsonify({"name": name, "value": value.decode("utf-8")})


@app.post("/api/entries")
def put_entry():
    _t, s, err = auth()
    if err:
        audit("set", (request.json or {}).get("name", "?"), "deny", "auth")
        return err
    data = request.json or {}
    raw_name = data.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not valid_name(name):
        return jsonify({"error": INVALID_NAME_MSG}), 400
    value = data.get("value")
    if value is None:
        return jsonify({"error": "value is required"}), 400
    vault = load_vault()
    created = name not in vault["entries"]
    nonce, ct = encrypt(s["key"], str(value).encode("utf-8"))
    entry = {"nonce": nonce.hex(), "ct": ct.hex()}
    # Optional gateway metadata (see docs/gateway.md §5). Kept across updates
    # unless explicitly overwritten, so the store stays the source of truth.
    prev = vault["entries"].get(name, {})
    for field in ("host", "tier_min"):
        if isinstance(data.get(field), str) and data[field].strip():
            entry[field] = data[field].strip()
        elif field in prev:
            entry[field] = prev[field]
    if "needs_approval" in data:
        entry["needs_approval"] = bool(data["needs_approval"])
    elif "needs_approval" in prev:
        entry["needs_approval"] = prev["needs_approval"]
    vault["entries"][name] = entry
    save_vault(vault)
    audit("set", name, "allow", "ok", {"created": created})
    return jsonify({"ok": True, "name": name})


@app.patch("/api/entries/<name>")
def patch_entry(name):
    """Update only an entry's gateway metadata, leaving its value untouched.

    Unlike ``POST /api/entries`` this does not require the secret value, so the
    UI can toggle host-pinning / tier / approval without re-sending (or even
    re-revealing) the credential. Present fields are applied: a non-empty
    ``host``/``tier_min`` sets it, an empty one clears it, and an explicit
    ``needs_approval`` sets or clears the flag.
    """
    _t, s, err = auth()
    if err:
        audit("meta", name, "deny", "auth")
        return err
    vault = load_vault()
    entry = vault["entries"].get(name)
    if not entry:
        audit("meta", name, "deny", "not_found")
        return jsonify({"error": "not found"}), 404
    data = request.json or {}
    for field in ("host", "tier_min"):
        if field in data:
            val = data[field]
            val = val.strip() if isinstance(val, str) else ""
            if val:
                entry[field] = val
            else:
                entry.pop(field, None)
    if "needs_approval" in data:
        if data["needs_approval"]:
            entry["needs_approval"] = True
        else:
            entry.pop("needs_approval", None)
    vault["entries"][name] = entry
    save_vault(vault)
    audit("meta", name, "allow", "ok")
    return jsonify({"ok": True, "name": name, **entry_meta(entry)})


@app.delete("/api/entries/<name>")
def delete_entry(name):
    _t, s, err = auth()
    if err:
        audit("delete", name, "deny", "auth")
        return err
    vault = load_vault()
    if name not in vault["entries"]:
        audit("delete", name, "deny", "not_found")
        return jsonify({"error": "not found"}), 404
    del vault["entries"][name]
    save_vault(vault)
    audit("delete", name, "allow", "ok")
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# Routes: password change
# --------------------------------------------------------------------------- #
@app.post("/api/change-password")
def change_password():
    token, s, err = auth()
    if err:
        return err
    data = request.json or {}
    current = data.get("current", "")
    new_pw = data.get("new", "")
    confirm = data.get("confirm", "")
    if (not isinstance(current, str) or not isinstance(new_pw, str)
            or not isinstance(confirm, str)):
        return jsonify({"error": "passwords must be strings"}), 400
    if new_pw != confirm:
        return jsonify({"error": "New passwords do not match"}), 400
    if len(new_pw) < MIN_PASSWORD_LEN:
        return jsonify({"error": f"New password must be at least {MIN_PASSWORD_LEN} characters"}), 400

    vault = load_vault()

    # verify current password: re-derive key from the supplied current password
    # and compare (constant-time) with the in-memory session key.
    try:
        cur_salt = bytes.fromhex(vault["salt"])
        cur_key = derive_key(current, cur_salt, vault.get("iterations", ITERATIONS))
        if not hmac.compare_digest(cur_key, s["key"]):
            raise ValueError
        pt = decrypt(s["key"], bytes.fromhex(vault["verifier"]["nonce"]),
                     bytes.fromhex(vault["verifier"]["ct"]))
        if not hmac.compare_digest(pt, VERIFIER_PLAINTEXT):
            raise ValueError
    except Exception:
        return jsonify({"error": "Current password is incorrect"}), 400

    # re-derive key from new password, re-encrypt verifier + all entries
    new_salt = secrets.token_bytes(SALT_LEN)
    new_key = derive_key(new_pw, new_salt, ITERATIONS)
    nv, nct = encrypt(new_key, VERIFIER_PLAINTEXT)

    new_entries = {}
    for k, e in vault["entries"].items():
        plain = decrypt(s["key"], bytes.fromhex(e["nonce"]), bytes.fromhex(e["ct"]))
        nn, nctk = encrypt(new_key, plain)
        entry = {"nonce": nn.hex(), "ct": nctk.hex()}
        # Re-encryption must not drop the non-secret gateway metadata that sits
        # beside the ciphertext (§5): host pin, minimum tier and the approval
        # flag are orthogonal to the key and would otherwise be silently lost.
        for field in ("host", "tier_min", "needs_approval"):
            if field in e:
                entry[field] = e[field]
        new_entries[k] = entry

    save_vault({
        "version": 1,
        "kdf": KDF_NAME,
        "iterations": ITERATIONS,
        "salt": new_salt.hex(),
        "verifier": {"nonce": nv.hex(), "ct": nct.hex()},
        "entries": new_entries,
    })
    with _sessions_lock:
        # Password rotation invalidates every other session: its cached key
        # can no longer decrypt the newly re-encrypted vault.
        for other_token in list(_sessions):
            if other_token != token:
                _sessions.pop(other_token, None)
        _sessions[token]["key"] = new_key
        _sessions[token]["expires"] = time.time() + SESSION_TTL
    audit("change_password", "*", "allow", "ok")
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- #
# Error handling
# --------------------------------------------------------------------------- #
@app.errorhandler(404)
def _nf(_e):
    return jsonify({"error": "not found"}), 404


@app.errorhandler(405)
def _mna(_e):
    return jsonify({"error": "method not allowed"}), 405


# --------------------------------------------------------------------------- #
# Load persisted sessions (remember-me) on startup
# Tighten permissions on pre-existing sensitive files during upgrade.
for sensitive_path in (VAULT_PATH, AUDIT_PATH):
    try:
        if os.path.exists(sensitive_path):
            os.chmod(sensitive_path, 0o600)
    except OSError:
        app.logger.warning("Could not restrict permissions on %s", sensitive_path)

# Remove legacy sessions.json files: older versions stored derived keys there.
# Sessions are now process-memory-only, so a restart always locks the vault.
try:
    os.remove(SESSIONS_FILE)
except FileNotFoundError:
    pass
except OSError:
    app.logger.warning("Could not remove legacy session file: %s", SESSIONS_FILE)

if __name__ == "__main__":
    print(f"vaultctl on http://{HOST}:{PORT}  (vault: {VAULT_PATH})")
    if UNLOCK_CREDENTIAL:
        if try_service_unlock():
            print("store unlocked from service credential")
        else:
            print("service credential did not unlock the store; staying locked")
    if INTERNAL_ENABLED:
        start_internal_api()
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
