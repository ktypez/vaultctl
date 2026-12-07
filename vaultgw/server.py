"""Admin/control HTTP server for the gateway (``docs/gateway.md`` §4.2).

Agents (and the human CLI) talk to this over loopback. It is **not** the proxy
— the MITM forward proxy is P2 — and it never returns a secret value; it only
handles identity and capability minting:

| Route | Auth | Purpose |
| --- | --- | --- |
| `GET /health` | none | `{ok, store_unlocked}` |
| `GET /whoami` | identity token | `{principal, kind, tier}` |
| `POST /mint {entry}` | identity token | `{placeholder, entry, host, expires_at}` |
| `GET /pending` | **trusted** identity | open held requests awaiting approval |
| `POST /approve {id}` | **trusted** identity | approve a held request |
| `POST /deny {id}` | **trusted** identity | deny a held request |
| `GET /principals` | **trusted** identity | principal list, token hash stripped |
| `POST /revoke {name}` | **trusted** identity | revoke a principal + purge its tokens |

Fail-closed: anything unrecognised is denied. The approval and principal routes
require a `trusted`-tier principal, i.e. the human operator — never an agent.
Enrollment is deliberately **not** a route: it is the root of trust and stays on
the local operator CLI (`vaultgw enroll`, TTY + unlocked store, §6).
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .core import Gateway


class _Handler(BaseHTTPRequestHandler):
    server_version = "vaultgw/0.1"
    protocol_version = "HTTP/1.1"

    # quieter logs; the CLI reports the important lines
    def log_message(self, *args):
        pass

    @property
    def gateway(self) -> Gateway:
        return self.server.gateway  # type: ignore[attr-defined]

    def _reply(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # client went away mid-response; not our problem
            self.close_connection = True

    def _identity(self) -> Optional[dict]:
        return self.gateway.authenticate(self.headers.get("Authorization"))

    def _require_trusted(self) -> Optional[dict]:
        """Return a trusted principal, or reply 403 and return ``None``."""
        principal = self._identity()
        if not principal:
            self._reply(401, {"error": "unauthorized"})
            return None
        if principal.get("tier") != "trusted":
            self._reply(403, {"error": "trusted identity required"})
            return None
        return principal

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    # -- routes ------------------------------------------------------------ #
    def do_GET(self):
        if self.path == "/health":
            try:
                unlocked = self.gateway.store_unlocked()
            except Exception:
                unlocked = False
            self._reply(200, {"ok": True, "store_unlocked": unlocked})
            return
        if self.path == "/whoami":
            principal = self._identity()
            if not principal:
                self._reply(401, {"error": "unauthorized"})
                return
            self._reply(200, self.gateway.whoami(principal))
            return
        if self.path == "/pending":
            if not self._require_trusted():
                return
            self._reply(200, {"pending": self.gateway.pending_approvals()})
            return
        if self.path == "/principals":
            if not self._require_trusted():
                return
            self._reply(200, {"principals": self.gateway.list_principals()})
            return
        self._reply(404, {"error": "not found"})

    def do_POST(self):
        # Always drain the body first: replying without reading it would leave
        # bytes in the keep-alive stream and corrupt the next request.
        data = self._body()
        if self.path == "/mint":
            principal = self._identity()
            if not principal:
                self._reply(401, {"error": "unauthorized"})
                return
            entry = data.get("entry", "")
            if not isinstance(entry, str) or not entry:
                self._reply(400, {"error": "entry is required"})
                return
            status, payload = self.gateway.mint(principal, entry)
            self._reply(status, payload)
            return
        if self.path in ("/approve", "/deny"):
            if not self._require_trusted():
                return
            pending_id = data.get("id", "")
            if not isinstance(pending_id, str) or not pending_id:
                self._reply(400, {"error": "id is required"})
                return
            decision = "allow" if self.path == "/approve" else "deny"
            status, payload = self.gateway.decide_approval(pending_id, decision)
            self._reply(status, payload)
            return
        if self.path == "/revoke":
            if not self._require_trusted():
                return
            name = data.get("name", "")
            if not isinstance(name, str) or not name:
                self._reply(400, {"error": "name is required"})
                return
            if not self.gateway.revoke(name):
                self._reply(404, {"error": "unknown principal"})
                return
            self._reply(200, {"principal": name, "revoked": True})
            return
        self._reply(404, {"error": "not found"})


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, gateway: Gateway):
        super().__init__(address, _Handler)
        self.gateway = gateway


def make_server(config, gateway: Gateway) -> _Server:
    host = config.admin_host
    if host not in ("127.0.0.1", "::1", "localhost"):
        # The control plane holds every identity token's authority; it must
        # never be reachable off-host. Opt in explicitly if you really mean it.
        if os.environ.get("VAULTGW_ALLOW_PUBLIC") != "1":
            raise ValueError(
                f"refusing to bind the admin server to {host!r}; it is "
                "loopback-only (set VAULTGW_ALLOW_PUBLIC=1 to override)")
    return _Server((host, config.admin_port), gateway)


def serve(config, gateway: Gateway) -> None:
    server = make_server(config, gateway)
    try:
        server.serve_forever()
    finally:
        server.server_close()
