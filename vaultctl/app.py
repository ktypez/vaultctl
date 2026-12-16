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

MIN_PASSWORD_LEN = 8
MAX_FAIL_BEFORE_DELAY = 5
DELAY_CAP = 10.0

VERIFIER_PLAINTEXT = b"credentials-vault::unlock::ok\x00END"

# Entry names must be storable and routable: the Go CLI shares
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
# Routes: service info (backend is API-only)
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return jsonify({"service": "vaultctl", "api": "/api/status"}), 200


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
    """Non-secret metadata for one entry."""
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
    key = s["key"]
    e = load_vault()["entries"].get(name)
    if not e:
        audit("get", name, "deny", "not_found")
        return jsonify({"error": "not found"}), 404
    try:
        value = decrypt(key, bytes.fromhex(e["nonce"]), bytes.fromhex(e["ct"]))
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
    # Optional entry metadata. Kept across updates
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
    """Update only an entry's metadata, leaving its value untouched.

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
        # Re-encryption must not drop the non-secret entry metadata that sits
        # beside the ciphertext: host pin, minimum tier and the approval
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
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
