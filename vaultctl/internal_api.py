#!/usr/bin/env python3
"""Internal store API — the boundary the credentials gateway talks to.

A small HTTP-over-unix-socket surface, deliberately separate from the public
Flask app: no cookies, no CSRF, no browser anything. Access is gated by a
single bearer token (``X-Store-Token``) *and* a filesystem boundary — the
socket lives in a directory only the gateway's uid can open (see
``docs/gateway.md``).

Routes (all GET):

    /internal/health             -> {ok, unlocked}
    /internal/entries            -> metadata only (never values)
    /internal/materialize?entry= -> {name, value}   (only while unlocked)

The store injects its behaviour as callables, so this module stays decoupled
from ``app.py`` and is trivially testable.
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


def ensure_token(path: str) -> str:
    """Return the internal bearer token, creating a 0600 file if missing."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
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
                 unlocked_fn, audit_fn):
        self.token = token
        self.consumer = consumer
        self.allow = list(allow or [])
        self._entries = entries_fn
        self._materialize = materialize_fn
        self._unlocked = unlocked_fn
        self._audit = audit_fn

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

    def audit(self, action, name, decision, reason):
        try:
            self._audit(action, name, decision, reason,
                        {"consumer": self.consumer, "via": "internal"})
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
            name = urllib.parse.parse_qs(parsed.query).get("entry", [""])[0]
            self._materialize(name)
        else:
            self._reply(404, {"error": "not found"})

    def _materialize(self, name):
        ctx = self.server.ctx
        if not name:
            ctx.audit("materialize", "", "deny", "bad_request")
            self._reply(400, {"error": "entry is required"})
            return
        if not ctx.allowed(name):
            ctx.audit("materialize", name, "deny", "out_of_scope")
            self._reply(403, {"error": "out of scope"})
            return
        status, payload = ctx.materialize(name)
        reason = {200: "ok", 423: "locked", 404: "not_found",
                  500: "decrypt_failed"}.get(status, "error")
        ctx.audit("materialize", name, "allow" if status == 200 else "deny", reason)
        self._reply(status, payload)


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, socket_path, ctx):
        super().__init__(socket_path, _Handler)
        self.ctx = ctx


def start(*, socket_path, token_file, consumer, allow,
          entries_fn, materialize_fn, unlocked_fn, audit_fn):
    """Bind the internal surface and serve it on a daemon thread.

    Returns the server (``.shutdown()`` to stop it). The socket is created
    0600 inside a 0700 directory so only the gateway's uid can open it.
    """
    token = ensure_token(token_file)
    ctx = _Ctx(
        token=token, consumer=consumer, allow=allow,
        entries_fn=entries_fn, materialize_fn=materialize_fn,
        unlocked_fn=unlocked_fn, audit_fn=audit_fn,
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
        os.chmod(socket_path, 0o600)
    except OSError:
        pass
    threading.Thread(target=server.serve_forever, daemon=True,
                     name="vaultctl-internal").start()
    return server
