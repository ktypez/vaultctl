# Security notes

`vaultctl/web` is a frontend console for the local `vaultctl` store and the
`vaultgw` gateway. The frontend server is a static-file server plus two
restricted same-origin proxies (`/api/*` → store, `/gw/*` → gateway admin
plane); it does not encrypt or store secrets itself. The store is responsible
for authentication, encryption, authorization, CSRF validation and audit
logging; the gateway is the single enforcement point for outbound credential
use.

## Backend security model

According to `vaultctl/app.py`, the store:

- Derives a 32-byte key with PBKDF2-HMAC-SHA256 (600,000 iterations by default)
  using a per-vault salt.
- Encrypts the verifier and each entry with AES-256-GCM and fresh nonces.
- Does not store the master password; derived keys live only in process memory
  and are never persisted.
- Uses an opaque `sid` session cookie marked `HttpOnly` and `SameSite=Lax`;
  `Secure` is enabled with `VAULT_COOKIE_SECURE=1`.
- Requires `X-CSRF-Token` for state-changing API operations.
- Adds increasing delays after repeated failed unlock attempts.
- Writes audit events without secret values.
- Stores `credentials.enc` and `audit.jsonl` under `VAULT_DATA_DIR`; sensitive
  files are written with restrictive `0600` permissions where supported.

The gateway (`vaultgw`) is default-deny and fail-closed, pins each entry to an
allowed `host`, enforces a minimum tier, can hold a use for human approval, and
substitutes the real secret only at the edge — agents ever see placeholders
(`vlt_…`), never values. See [`../../docs/gateway.md`](../../docs/gateway.md).

Backend defaults, including KDF iterations and session TTLs, are configurable
with `VAULT_*` environment variables; the gateway's with `VAULTGW_*`.

## Frontend handling

- Values are masked by default and fetched only when the user reveals or copies
  an entry; reveal state is held in view memory and cleared when the vault locks.
- The CSRF token is held in memory and browser `sessionStorage`
  (`vaultctl.csrf`); the master password is never saved by this frontend.
- After a reload with a still-valid cookie, `GET /api/status` re-hands the CSRF
  token. This is safe: the token is useless without the `HttpOnly` session
  cookie, and a cross-origin page cannot read the response.
- The trusted gateway operator token is held in `sessionStorage`
  (`vaultctl.gwtoken`) and sent as `Authorization: Bearer` to `/gw/*` only. It is
  never written to the server, and a non-`trusted` identity is refused in the
  browser. Enrollment is CLI-only, so the console can never create an identity.
- Sessions are not persistent: the cookie is backed by an in-memory server
  session, and a service restart invalidates all sessions.
- Changing the master password revokes all other active sessions.
- The light/dark theme preference is stored in `localStorage` and contains no
  vault data.

Avoid leaving the vault unlocked or a value revealed on a shared screen. Lock it
when finished.

## Response headers and CSP

`serve.py` sends `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer`, a restrictive `Permissions-Policy` and a strict
same-origin CSP (`default-src 'self'; script-src 'self'; …`). Because of the CSP,
app code and fonts are all same-origin: no inline scripts and no webfont/CDN
dependencies.

## Network and deployment precautions

`serve.py` binds to `127.0.0.1` by default. Set `HOST=0.0.0.0` only when you
intentionally need network binding and have firewall/TLS controls. Do not expose
the console directly to an untrusted network. The store and gateway admin plane
should stay private (loopback); the console reaches them locally. The gateway
admin plane binds to loopback unless `VAULTGW_ALLOW_PUBLIC=1`, which should not
be set for this topology.

For HTTPS deployments set `VAULT_COOKIE_SECURE=1` on the store. The reverse proxy
must preserve same-origin `/api/*` and `/gw/*` routing. Setting
`VITE_VAULT_URL`/`VITE_VAULTGW_URL` to a separate origin requires correct
credentialed CORS and cookie configuration; prefer the same-origin proxy.

The frontend, store and gateway are separate services. Protect their host, data
directories, backups, logs and administrative access. Do not commit vault data,
session files, passwords, CSRF tokens, identity tokens or secret values.

## Scope

These notes describe the checked-in implementation and are not a security audit
or guarantee. Review the store, gateway, reverse proxy, cookie behavior,
firewall and operational access controls before changing the deployment
boundary.
