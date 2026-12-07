"""Client for the store's internal surface (``docs/gateway.md`` §4.1).

The store exposes a small HTTP API over a unix socket, authenticated with a
bearer token read from a 0600 file. Only the gateway can open the socket
(directory owned by the gateway uid, mode 0700). This is the gateway's *only*
path to a secret value, and it is a pull: the store never pushes.
"""
from __future__ import annotations

import http.client
import json
import socket
import urllib.parse
from typing import Optional


class StoreError(RuntimeError):
    """The store is unreachable or replied with an unexpected status."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 10.0):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


class StoreClient:
    def __init__(self, socket_path: str, token_file: str, timeout: float = 10.0):
        self.socket_path = socket_path
        self.token_file = token_file
        self.timeout = timeout

    def _token(self) -> str:
        with open(self.token_file, "r", encoding="utf-8") as f:
            return f.read().strip()

    def _request(self, path: str, method: str = "GET",
                 body: Optional[dict] = None) -> tuple[int, dict]:
        try:
            token = self._token()
        except OSError as exc:
            raise StoreError(f"cannot read store token: {exc}") from exc
        payload = None
        headers = {"X-Store-Token": token}
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn = _UnixHTTPConnection(self.socket_path, self.timeout)
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except OSError as exc:
            raise StoreError(f"store unreachable: {exc}") from exc
        finally:
            conn.close()
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            parsed = {}
        return resp.status, parsed

    # -- routes ------------------------------------------------------------ #
    def health(self) -> dict:
        status, body = self._request("/internal/health")
        if status != 200:
            raise StoreError(f"health: HTTP {status}")
        return body

    def unlocked(self) -> bool:
        try:
            return bool(self.health().get("unlocked"))
        except StoreError:
            return False

    def entries(self) -> list:
        status, body = self._request("/internal/entries")
        if status != 200:
            raise StoreError(f"entries: HTTP {status}")
        return body.get("entries", [])

    def materialize(self, name: str,
                    request_id: str | None = None) -> tuple[int, dict]:
        """Return ``(status, payload)``; 200 carries the value.

        ``request_id`` lets the store tag its audit record so both streams can
        be correlated (§10); it is not a secret.
        """
        params = {"entry": name}
        if request_id:
            params["request_id"] = request_id
        q = urllib.parse.urlencode(params)
        return self._request(f"/internal/materialize?{q}")

    def rewrap(self, names: list, recipient_hex: str) -> tuple[int, dict]:
        """Ask the store to re-encrypt ``names`` to the gateway's public key.

        Returns ``(status, payload)``; on 200 ``payload["entries"]`` maps each
        name to a hex envelope. **No plaintext crosses this call** — the store
        wraps under the public key and the gateway unwraps locally (§4.1). A
        501 means the store predates the route and the caller may fall back.
        """
        return self._request(
            "/internal/rewrap", "POST",
            {"names": list(names), "recipient": recipient_hex})
