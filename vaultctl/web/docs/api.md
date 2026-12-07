# HTTP API and sessions

`vaultctl/web` is a browser console for two services. By default all calls use
same-origin URLs; in development Vite proxies them, and in production `serve.py`
does:

- `/api/*` → the store (`VAULT_URL`, default `http://127.0.0.1:8787`).
- `/gw/*`  → the gateway admin plane (`VAULTGW_URL`, default
  `http://127.0.0.1:8790`), with the `/gw` prefix stripped.

All responses are JSON. Error responses commonly include an `error` string.

## Store endpoints (`/api`)

| Method | Path | Request | Successful response |
|---|---|---|---|
| `GET` | `/api/status` | — | `{ "initialized": boolean, "unlocked": boolean, "csrf"?: string }` |
| `POST` | `/api/setup` | `{ "password", "confirm" }` | `{ "ok": true, "csrf": string }`; creates the vault + a session |
| `POST` | `/api/unlock` | `{ "password" }` | `{ "ok": true, "csrf": string }`; creates a session |
| `POST` | `/api/lock` | — | `{ "ok": true }`; destroys the session |
| `GET` | `/api/entries` | — | `{ "entries": string[], "meta": { name: { "host", "tier_min", "needs_approval" } } }` |
| `GET` | `/api/entries/:name` | — | `{ "name": string, "value": string }` (decrypted) |
| `POST` | `/api/entries` | `{ "name", "value", "host"?, "tier_min"?, "needs_approval"? }` | `{ "ok": true, "name": string }` |
| `PATCH` | `/api/entries/:name` | `{ "host"?, "tier_min"?, "needs_approval"? }` | `{ "ok", "name", "host", "tier_min", "needs_approval" }` |
| `DELETE` | `/api/entries/:name` | — | `{ "ok": true }` |
| `POST` | `/api/change-password` | `{ "current", "new", "confirm" }` | `{ "ok": true }`; re-encrypts the vault |
| `GET` | `/api/audit?n=200` | — | `{ "entries": AuditRecord[], "total": number }` |

Metadata semantics (see [`../../docs/gateway.md`](../../docs/gateway.md) §5):

- `meta[name].host` is the comma-separated allow-list a proxied request must
  match (a leading `*.` covers subdomains). Empty/`null` means the gateway
  default-denies the entry.
- `meta[name].tier_min` is the weakest tier allowed to use the entry.
- `meta[name].needs_approval` holds each use for a human decision.

`PATCH` changes only metadata: a non-empty `host`/`tier_min` sets it, an empty
string clears it, and `needs_approval` is set or cleared explicitly. The secret
value is never sent. `POST /api/entries` preserves existing metadata unless the
corresponding field is present.

URL-encode entry names when building `:name` paths. Read endpoints require a
valid session; state-changing endpoints require both the session cookie and the
CSRF header.

## Gateway admin endpoints (`/gw`)

These operate the gateway itself and (except `/gw/health`) require a **trusted**
identity token in `Authorization: Bearer <token>` — a `vct_…` identity token, not
a `vlt_…` capability placeholder:

| Method | Path | Auth | Response |
|---|---|---|---|
| `GET` | `/gw/health` | none | `{ "ok": boolean, "store_unlocked": boolean }` |
| `GET` | `/gw/whoami` | identity | `{ "principal", "kind", "tier" }` |
| `GET` | `/gw/pending` | trusted | `{ "pending": PendingRow[] }` |
| `POST` | `/gw/approve` | trusted | `{ "id" }` → records an allow |
| `POST` | `/gw/deny` | trusted | `{ "id" }` → records a deny |
| `GET` | `/gw/principals` | trusted | `{ "principals": PrincipalRow[] }` (token hash stripped) |
| `POST` | `/gw/revoke` | trusted | `{ "name" }` → `{ "principal", "revoked": true }` |
| `POST` | `/gw/mint` | identity | `{ "entry" }` → a capability placeholder (agent/CLI use) |

`PendingRow`: `id, principal_id, entry_name, method, host, path, created_at,
expires_at, decision, decided_at, consumed_at`. `PrincipalRow`: `id, kind, tier,
expires_at, revoked_at, created_at, active`. Enrollment is **not** a route.

## Authentication and CSRF flow (store)

1. Call `GET /api/status`.
2. If `initialized` is false, send setup to `POST /api/setup`. Otherwise, if
   `unlocked` is false, send unlock to `POST /api/unlock`.
3. Setup/unlock return a session cookie (`sid`, `HttpOnly`, `SameSite=Lax`) and a
   `csrf` token in the JSON body.
4. Keep the CSRF token for the current browser session (`sessionStorage`
   `vaultctl.csrf`) and send it in `X-CSRF-Token` on `POST`, `PUT`, `PATCH` and
   `DELETE`. Requests use `credentials: 'include'`.
5. On lock, clear the client-side token and sensitive view state.

A reload with a still-valid cookie gets the token handed back by
`GET /api/status` (the token is useless without the HttpOnly cookie and cannot be
read cross-origin), so a refresh keeps working without re-entering the password.
The backend returns `401` for a missing/expired session and `403` for a bad CSRF
token.

## Gateway token handling

The operator pastes a trusted `vct_…` token into the connect card. It is kept in
`sessionStorage` (`vaultctl.gwtoken`) and sent as `Authorization: Bearer`; it is
never persisted server-side. `GET /gw/whoami` validates it, and a non-`trusted`
tier is rejected in the browser before the admin views are shown. A `401` from
any admin call disconnects the token.

## Audit records

Store audit entries include event time, action, name, allow/deny decision,
reason and, where available, the remote address. The store never writes secret
values to the audit log, and the console renders only what the API returns.
