#!/usr/bin/env python3
"""Serve the built vaultctl web console and proxy its two upstreams.

The console is a single static bundle with two same-origin JSON proxies so the
browser never needs CORS or a second origin:

* ``/api/*``  -> the zero-knowledge store (``VAULT_URL``), password sessions.
* ``/gw/*``   -> the gateway admin plane (``VAULTGW_URL``), identity tokens.

The gateway proxy preserves the caller's ``Authorization`` header; the console
holds the operator's trusted ``vct_…`` token in the browser and the admin plane
is the single enforcement point. Both upstreams are loopback by default.
"""
import http.server
import os
import urllib.error
import urllib.request
from http import HTTPStatus
from pathlib import Path

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8788"))
MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES", str(1024 * 1024)))
PROXY_TIMEOUT = float(os.environ.get("PROXY_TIMEOUT", "10"))
VAULT_URL = os.environ.get("VAULT_URL", "http://127.0.0.1:8787").rstrip("/")
VAULTGW_URL = os.environ.get("VAULTGW_URL", "http://127.0.0.1:8790").rstrip("/")
DIST = Path(__file__).resolve().parent / "dist"

# prefix -> (upstream base, strip prefix)
ROUTES = {
    "/api": (VAULT_URL, False),
    "/gw": (VAULTGW_URL, True),
}

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length", "host",
}

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def do_GET(self):
        if self._is_proxied():
            self._proxy("GET")
        else:
            super().do_GET()

    def do_HEAD(self):
        if self._is_proxied():
            self._proxy("HEAD")
        else:
            super().do_HEAD()

    def do_POST(self):
        self._proxy("POST")

    def do_PUT(self):
        self._proxy("PUT")

    def do_PATCH(self):
        self._proxy("PATCH")

    def do_DELETE(self):
        self._proxy("DELETE")

    def do_OPTIONS(self):
        self._proxy("OPTIONS")

    def _is_proxied(self):
        return self._resolve() is not None

    def _resolve(self):
        """Return ``(upstream_base, upstream_path)`` or ``None`` if not a route."""
        for prefix, (base, strip) in ROUTES.items():
            if self.path == prefix or self.path.startswith(prefix + "/"):
                upstream_path = self.path[len(prefix):] if strip else self.path
                return base, (upstream_path or "/")
        return None

    def _proxy(self, method):
        # Same-origin API gateway, not a general-purpose HTTP proxy.
        resolved = self._resolve()
        if resolved is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        base, upstream_path = resolved
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        body = self.rfile.read(length) if length > 0 else None

        req_headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in HOP_BY_HOP}
        req = urllib.request.Request(base + upstream_path, data=body,
                                     headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=PROXY_TIMEOUT) as resp:
                self._send_proxy_response(resp.status, resp.headers, resp.read())
        except urllib.error.HTTPError as e:
            self._send_proxy_response(e.code, e.headers, e.read())
        except Exception:
            self._send_proxy_response(
                HTTPStatus.BAD_GATEWAY, {}, b"upstream unavailable")

    def _send_proxy_response(self, status, headers, body):
        self.send_response(status)
        for k, v in headers.items():
            if k.lower() in HOP_BY_HOP:
                continue
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        super().end_headers()

    def log_message(self, fmt, *args):
        # Do not log request paths or headers; they can carry identifiers.
        pass

def main():
    if not DIST.exists():
        raise SystemExit(f"dist/ not found at {DIST}; run npm run build first")
    httpd = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True
    print(f"vaultctl web on http://{HOST}:{PORT} "
          f"(proxy /api -> {VAULT_URL}, /gw -> {VAULTGW_URL})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
