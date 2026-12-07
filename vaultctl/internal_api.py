#!/usr/bin/env python3
"""Internal store API — the boundary the credentials gateway talks to.

A small HTTP-over-unix-socket surface, deliberately separate from the public
Flask app: no cookies, no CSRF, no browser anything. Access is gated by a
single bearer token (``X-Store-Token``) *and* a filesystem boundary — the
socket lives in a directory only the gateway's uid can open (see
``docs/gateway.md``).

Routes:

    /internal/health             -> {ok, unlocked}
    /internal/entries            -> metadata only (never values)
    /internal/materialize?entry=&request_id= -> {name, value}   (only while unlocked)
    /internal/rewrap             -> POST {names, recipient} -> {entries: {name: hex}}  (only while unlocked)

The store injects its behaviour as callables, so this module stays decoupled
from ``app.py`` and is trivially testable.

The socket is created ``0600`` by default. When store and gateway run as
different uids (P3), ``start`` also accepts ``socket_mode``/``socket_gid`` so the
socket can be shared with the gateway's group (e.g. ``0660`` group
``vaultgw``) while the directory stays traversable but not writable.
"""
from __future__ import annotations

import fnmatch
import hmac
import json
import os
import secrets
import socketserver
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler

__all__ = ["ensure_token", "entry_allowed", "start"]


def ensure_token(path: str, mode: int = 0o600, gid=None) -> str:
    """Return the internal bearer token, creating a ``mode`` file if missing.

    The file holds a single shared secret for the store↔gateway boundary, so it
    is ``0600`` by default. When the two run as different uids (P3) pass a
    ``mode`` of ``0640`` and the gateway's ``gid`` so only its group can read it.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            try:
                os.chmod(path, mode)
                if gid is not None:
                    os.chown(path, -1, int(gid))
            except OSError:
                pass
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(fd, mode)
        if gid is not None:
            os.fchown(fd, -1, int(gid))
    except OSError:
        pass
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token


def entry_allowed(name: str, patterns) -> bool:
    """True when `name` matches any glob in `patterns` (empty list = allow all)."""
    if not patterns:
        return True
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


class _Ctx:
    """Config + injected callables the handler needs, built by ``start``."""

    def __init__(self, *, token, consumer, allow, entries_fn, materialize_fn,
                 unlocked_fn, audit_fn, rewrap_fn=None):
        self.token = token
        self.consumer = consumer
        self.allow = list(allow or [])
        self._entries = entries_fn
        self._materialize = materialize_fn
        self._unlocked = unlocked_fn
        self._audit = audit_fn
        self._rewrap = rewrap_fn

    def allowed(self, name):
        return entry_allowed(name, self.allow)

    def entries(self):
        data = self._entries() or {}
        out = []
        for name in sorted(data):
            meta = data[name] or {}
            out.append({
                "name": name,
                "host": meta.get("host"),
                "tier_min": meta.get("tier_min", "agent"),
                "needs_approval": bool(meta.get("needs_approval", False)),
            })
        return {"entries": out}

    def health(self):
        return {"ok": True, "unlocked": bool(self._unlocked())}

    def materialize(self, name):
        return self._materialize(name)

    def rewrap(self, names, recipient_hex):
        """Return ``{name: hex_blob}`` for the names the store may hand over.

        ``recipient_hex`` is the gateway's X25519 public key. The value is never
        returned here in the clear: the store re-encrypts under that key.
        """
        if self._rewrap is None:
            return None
        return self._rewrap(names, recipient_hex)

    def audit(self, action, name, decision, reason, request_id=None):
        detail = {"consumer": self.consumer, "via": "internal"}
        if request_id:
            # Correlates the store's materialize event with the gateway audit
            # row for the same request (§10). Never a value.
            detail["request_id"] = request_id
        try:
            self._audit(action, name, decision, reason, detail)
        except Exception:
            pass


class _Handler(BaseHTTPRequestHandler):
    server_version = "vaultctl-internal/0.1"

    def log_message(self, *args):  # keep the store's log quiet
        pass

    def _reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        expected = self.server.ctx.token
        got = self.headers.get("X-Store-Token", "")
        return bool(expected) and hmac.compare_digest(got, expected)

    def do_GET(self):
        if not self._authorized():
            self._reply(401, {"error": "unauthorized"})
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/internal/health":
            self._reply(200, self.server.ctx.health())
        elif parsed.path == "/internal/entries":
            self._reply(200, self.server.ctx.entries())
        elif parsed.path == "/internal/materialize":
            query = urllib.parse.parse_qs(parsed.query)
            name = query.get("entry", [""])[0]
            request_id = query.get("request_id", [""])[0] or None
            self._materialize(name, request_id)
        else:
            self._reply(404, {"error": "not found"})

    def _materialize(self, name, request_id=None):
        ctx = self.server.ctx
        if not name:
            ctx.audit("materialize", "", "deny", "bad_request", request_id)
            self._reply(400, {"error": "entry is required"})
            return
        if not ctx.allowed(name):
            ctx.audit("materialize", name, "deny", "out_of_scope", request_id)
            self._reply(403, {"error": "out of scope"})
            return
        status, payload = ctx.materialize(name)
        reason = {200: "ok", 423: "locked", 404: "not_found",
                  500: "decrypt_failed"}.get(status, "error")
        ctx.audit("materialize", name, "allow" if status == 200 else "deny",
                  reason, request_id)
        self._reply(status, payload)

    def do_POST(self):
        if not self._authorized():
            self._reply(401, {"error": "unauthorized"})
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/internal/rewrap":
            self._reply(404, {"error": "not found"})
            return
        self._rewrap()

    def _rewrap(self):
        ctx = self.server.ctx
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            ctx.audit("rewrap", "*", "deny", "bad_request")
            self._reply(400, {"error": "invalid json"})
            return
        if ctx._rewrap is None:
            ctx.audit("rewrap", "*", "deny", "unsupported")
            self._reply(501, {"error": "rewrap unsupported"})
            return
        names = body.get("names")
        recipient = body.get("recipient", "")
        if not isinstance(names, list) or not names or not isinstance(recipient, str) \
                or not recipient:
            ctx.audit("rewrap", "*", "deny", "bad_request")
            self._reply(400, {"error": "names and recipient are required"})
            return
        allowed = [n for n in names if isinstance(n, str) and ctx.allowed(n)]
        if not allowed:
            ctx.audit("rewrap", "*", "deny", "out_of_scope")
            self._reply(403, {"error": "out of scope"})
            return
        try:
            result = ctx.rewrap(allowed, recipient)
        except Exception:
            ctx.audit("rewrap", "*", "deny", "error")
            self._reply(500, {"error": "rewrap failed"})
            return
        if result is None:
            ctx.audit("rewrap", "*", "deny", "unsupported")
            self._reply(501, {"error": "rewrap unsupported"})
            return
        for name in allowed:
            ok = name in result
            ctx.audit("rewrap", name, "allow" if ok else "deny",
                      "ok" if ok else "unavailable")
        self._reply(200, {"entries": result})


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, socket_path, ctx):
        super().__init__(socket_path, _Handler)
        self.ctx = ctx


def start(*, socket_path, token_file, consumer, allow,
          entries_fn, materialize_fn, unlocked_fn, audit_fn,
          rewrap_fn=None,
          socket_mode=0o600, socket_gid=None,
          token_mode=0o600, token_gid=None):
    """Bind the internal surface and serve it on a daemon thread.

    Returns the server (``.shutdown()`` to stop it). The socket is created
    0600 inside a 0700 directory so only the gateway's uid can open it. When
    store and gateway run as different uids, pass ``socket_mode=0o660`` and the
    gateway group's ``socket_gid`` so both can use it. The bearer-token file
    takes the same treatment via ``token_mode``/``token_gid``.
    """
    token = ensure_token(token_file, mode=token_mode, gid=token_gid)
    ctx = _Ctx(
        token=token, consumer=consumer, allow=allow,
        entries_fn=entries_fn, materialize_fn=materialize_fn,
        unlocked_fn=unlocked_fn, audit_fn=audit_fn, rewrap_fn=rewrap_fn,
    )
    directory = os.path.dirname(socket_path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        os.unlink(socket_path)
    except FileNotFoundError:
        pass
    server = _Server(socket_path, ctx)
    try:
        if socket_gid is not None:
            os.chown(socket_path, -1, int(socket_gid))
        os.chmod(socket_path, socket_mode)
    except OSError:
        pass
    threading.Thread(target=server.serve_forever, daemon=True,
                     name="vaultctl-internal").start()
    return server
