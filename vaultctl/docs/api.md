# HTTP API reference

Base URL `http://127.0.0.1:8787` (configurable via `VAULT_HOST`/`VAULT_PORT`).
Mutations require `X-CSRF-Token` (returned by `/api/unlock`). Sessions are
cookie-based (`sid`).

## Endpoints

| Method | Path | Auth | Purpose |
| ------ | ---- | ---- | ------- |
| GET | `/api/status` | none | `{initialized, unlocked, csrf?}` (csrf present when unlocked) |
| POST | `/api/setup` | none | first-time init `{password, confirm}` |
| POST | `/api/unlock` | none | open session `{password, remember?}` → `{ok, csrf}` |
| POST | `/api/lock` | session + CSRF | close session |
| GET | `/api/entries` | session | list `{entries: [name], meta: {name: {host, tier_min, needs_approval}}}` |
| GET | `/api/entries/<name>` | session | read one value `{name, value}` |
| POST | `/api/entries` | session + CSRF | create/update `{name, value, host?, tier_min?, needs_approval?}` |
| PATCH | `/api/entries/<name>` | session + CSRF | update metadata only `{host?, tier_min?, needs_approval?}` |
| DELETE | `/api/entries/<name>` | session + CSRF | remove one |
| POST | `/api/change-password` | session + CSRF | rotate master pw |
| GET | `/api/audit?n=N` | session | last N audit records |

### Entry metadata (for the gateway)

`host`, `tier_min` (`trusted`/`agent`/`service`/`none`, default `agent`) and
`needs_approval` are optional fields on `POST /api/entries`. They are kept
across updates unless explicitly overwritten, and drive the credentials
gateway's host-pinning and tier policy (see [Credentials gateway](gateway.md)).
They are metadata only — never returned by the internal metadata route.

`PATCH /api/entries/<name>` edits only that metadata without re-sending the
secret: a non-empty `host`/`tier_min` sets it, an empty string clears it, and an
explicit `needs_approval` sets or clears the flag. It returns the resulting
`{ok, name, host, tier_min, needs_approval}`. Password rotation preserves this
metadata.

## Internal surface (gateway only)

A separate HTTP surface over a unix socket (`VAULT_INTERNAL_SOCKET`,
default `$VAULT_DATA_DIR/internal.sock`), bound to `0600` inside the `0700`
data dir and authenticated with a bearer token (`X-Store-Token`, read from
`VAULT_INTERNAL_TOKEN_FILE`, a `0600` file). Enabled with `VAULT_INTERNAL=1`.
It is **not** part of the browser API: no cookies, no CSRF.

| Method | Path | Auth | Purpose |
| ------ | ---- | ---- | ------- |
| GET | `/internal/health` | token | `{ok, unlocked}` |
| GET | `/internal/entries` | token | metadata only — `name, host, tier_min, needs_approval` |
| GET | `/internal/materialize?entry=N` | token | `{name, value}` while unlocked; `423` when locked, `404` unknown, `403` out of scope |

`VAULT_INTERNAL_SCOPE` is an optional comma-separated glob allow-list of entry
names the gateway may materialize (empty = all). Materialization is audited
(`action=materialize`, `detail.consumer=gateway`); values are never written to
the audit log.

## Errors

| Status | Meaning |
| ------ | ------- |
| 401 | locked (no valid session) |
| 403 | bad/missing CSRF token |
| 400 | invalid input |
| 404 | entry not found |
| 500 | decryption failure |

## Audit record shape

```json
{
  "ts": "2026-10-28T04:48:56Z",
  "action": "get",
  "name": "NOUS_API_KEY",
  "decision": "allow",
  "reason": "ok",
  "remote": "127.0.0.1"
}
```

`action` ∈ {setup, unlock, lock, list, get, set, meta, delete, materialize}.
`decision` ∈ {allow, deny}. `reason` ∈ {ok, locked, not_found,
decrypt_failed, bad_password, auth, created, out_of_scope, bad_request, …}.
Secret values are **never** included.
