"""Forward proxy — the single enforcement point (``docs/gateway.md`` §7, §11).

A mitmproxy addon. It authenticates the caller from ``Proxy-Authorization``,
refuses to reach any host that is not bound to a store entry (so it can never
become an open proxy), and replaces ``vlt_…`` placeholders with the real value
**host-pinned** to the entry — the value never reaches the agent.

The security-critical logic (which placeholder, which host, allow/deny) lives
in :mod:`vaultgw.core` and :mod:`vaultgw.subst`; this module only adapts
mitmproxy flows to it.

Run it with ``python -m vaultgw proxy`` (see :func:`run_proxy`).
"""
from __future__ import annotations

import weakref
from typing import Optional

from mitmproxy import ctx, http

from . import subst, tokens
from .config import Config
from .core import Gateway
from .policy import host_allowed

__all__ = ["VaultGatewayAddon", "run_proxy"]

_PROXY_AUTH = "Proxy-Authorization"


class VaultGatewayAddon:
    def __init__(self, gateway: Optional[Gateway] = None,
                 config: Optional[Config] = None):
        self.config = config or Config.from_env()
        self.gateway = gateway or Gateway(self.config)
        # CONNECT authenticates once; remember it for the tunnel's requests.
        self._conn_token = weakref.WeakKeyDictionary()

    # -- helpers ----------------------------------------------------------- #
    def _allowed_hosts(self) -> str:
        hosts = [e["host"] for e in self.gateway.db.list_entries() if e.get("host")]
        if self.config.allow_hosts:
            hosts.append(self.config.allow_hosts)
        return ",".join(hosts)

    def _host_ok(self, host: str) -> bool:
        return host_allowed(self._allowed_hosts(), host)

    def _identity(self, f) -> tuple[Optional[dict], Optional[str]]:
        token = self._conn_token.get(f.client_conn)
        if not token:
            token = tokens.token_from_proxy_auth(f.request.headers.get(_PROXY_AUTH))
        principal = self.gateway.principal_by_token(token) if token else None
        return principal, token

    def _strip_proxy_auth(self, f) -> None:
        if _PROXY_AUTH in f.request.headers:
            del f.request.headers[_PROXY_AUTH]

    def _deny(self, f, code: int, reason: str, principal=None, host=None,
              entry=None) -> None:
        self.gateway.db.audit("deny", reason, principal=principal, entry=entry,
                              host=host, request_id=f.id)
        f.response = http.Response.make(
            code, b"", {"Content-Type": "text/plain; charset=utf-8"})

    def _auth_required(self, f) -> None:
        f.response = http.Response.make(
            407, b"proxy authentication required\n",
            {"Proxy-Authenticate": 'Basic realm="vaultgw"'})

    # -- mitmproxy hooks --------------------------------------------------- #
    def http_connect(self, f: http.HTTPFlow) -> None:
        """Refuse CONNECT to any host not bound to an entry; capture identity."""
        host = f.request.host
        if not self._host_ok(host):
            self._deny(f, 403, "connect_host_not_allowed", host=host)
            return
        principal, token = self._identity(f)
        if principal is None:
            self._auth_required(f)
            return
        self._conn_token[f.client_conn] = token

    def requestheaders(self, f: http.HTTPFlow) -> None:
        """Authenticate every request; replace the proxy header with trust."""
        principal, _ = self._identity(f)
        if principal is None:
            self._auth_required(f)
            return
        f.metadata["vaultgw_principal"] = principal["id"]
        self._strip_proxy_auth(f)

    def request(self, f: http.HTTPFlow) -> None:
        if f.response is not None:
            return
        pid = f.metadata.get("vaultgw_principal")
        principal = self.gateway.db.principal(pid) if pid else None
        if not self.gateway.db.principal_active(principal):
            self._auth_required(f)
            return

        host = f.request.pretty_host
        if not self._host_ok(host):
            self._deny(f, 403, "host_not_allowed", principal=pid, host=host)
            return

        try:
            content = f.request.content or b""
        except Exception:
            content = b""
        found = tokens.find_tokens(f.request.path)
        found |= tokens.find_tokens(content)
        for _, value in f.request.headers.items():
            found |= tokens.find_tokens(value)
        if not found:
            return  # nothing to inject — the request passes through unmodified

        # Decide for every placeholder before touching anything: one denial
        # fails the whole request (no partial substitution).
        decisions = {ph: self.gateway.authorize_use(principal, ph, host)
                     for ph in found}

        denied = {ph: d for ph, d in decisions.items() if d["decision"] == "deny"}
        if denied:
            for d in denied.values():
                self.gateway.db.audit("deny", d["reason"], principal=pid,
                                      entry=d["entry"], host=host,
                                      request_id=f.id)
            f.response = http.Response.make(
                403, b"placeholder denied\n",
                {"Content-Type": "text/plain; charset=utf-8"})
            return

        held = {ph: d for ph, d in decisions.items() if d["decision"] == "hold"}
        if held:
            # Hold the request without blocking the proxy: open an approval for
            # the human and tell the agent to retry. Nothing is forwarded.
            ids = {}
            for d in held.values():
                entry = self.gateway.db.get_entry(d["entry"])
                if entry is None:
                    continue
                pending = self.gateway.request_approval(
                    principal, entry, f.request.method, host, f.request.path)
                ids[d["entry"]] = pending["id"]
            f.response = http.Response.make(
                428, b"approval required\n",
                {"Content-Type": "text/plain; charset=utf-8",
                 "Retry-After": "2",
                 "X-Vaultgw-Pending": ",".join(sorted(ids.values()))})
            return

        values = {}
        for ph, d in decisions.items():
            value, err = self.gateway.materialize(d["entry"], request_id=f.id)
            if value is None:
                self._deny(f, 502, f"materialize_failed:{err}", principal=pid,
                           entry=d["entry"], host=host)
                return
            values[ph] = value

        f.request.path = subst.substitute_text(f.request.path, values)
        for key in list(f.request.headers.keys()):
            f.request.headers[key] = subst.substitute_text(
                f.request.headers[key], values)
        if content:
            f.request.content = subst.substitute_bytes(content, values)

        for ph, d in decisions.items():
            self.gateway.db.consume_capability(ph)
            if d.get("approval"):
                self.gateway.db.consume_approval(pid, d["entry"])
            self.gateway.db.audit("allow", "substitute", principal=pid,
                                  entry=d["entry"], host=host, request_id=f.id)

    def running(self) -> None:
        ctx.log.info(
            f"vaultgw proxy on {self.config.agent_host}:{self.config.agent_port} "
            f"(store: {self.config.store_socket})")


def run_proxy(config: Optional[Config] = None,
              gateway: Optional[Gateway] = None) -> None:
    """Run the addon under ``mitmdump`` (headless) until interrupted."""
    import asyncio
    import signal

    from mitmproxy import options
    from mitmproxy.tools.dump import DumpMaster

    config = config or Config.from_env()
    gateway = gateway or Gateway(config)

    # Keep the MITM CA under the gateway's own state dir (0600 key), not the
    # per-user ~/.mitmproxy, so it is the same CA the operator distributes.
    from .ca import ensure_ca
    try:
        ensure_ca(config.ca_dir)
    except Exception as exc:  # mitmproxy missing or unwritable CA dir
        raise SystemExit(f"vaultgw proxy: cannot prepare MITM CA: {exc}")

    async def main() -> None:
        opts = options.Options()
        opts.update(listen_host=config.agent_host, listen_port=config.agent_port,
                    confdir=config.ca_dir)
        master = DumpMaster(opts, with_termlog=False, with_dumper=False)
        master.addons.add(VaultGatewayAddon(gateway=gateway, config=config))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, master.shutdown)
            except (NotImplementedError, ValueError):
                pass
        await master.run()

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
