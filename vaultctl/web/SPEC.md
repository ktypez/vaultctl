# vaultctl/web — current implementation specification

This document describes the current frontend. For setup and operations, start at
[README.md](README.md). The gateway's own contract lives in
[`../docs/gateway.md`](../docs/gateway.md).

## Purpose and architecture

- Optional Svelte 5 + Vite single-page **operator console** for the `vaultctl`
  encrypted credential store and the `vaultgw` enforcement gateway.
- No SvelteKit, SSR, or separate frontend database.
- Two same-origin upstreams, so the browser never needs CORS:
  - `/api/*` → the store (`VAULT_URL`), authenticated by a password session.
  - `/gw/*`  → the gateway admin plane (`VAULTGW_URL`), authenticated by a
    trusted `vct_…` identity token in a `Bearer` header (`/gw` is stripped).
- `serve.py` proxies both upstreams and serves Vite's `dist/` output in
  production; `vite.config.js` does the same for dev/preview.
- `src/App.svelte` owns the shell (sidebar, topbar, boot, routing, toasts);
  `src/lib/api.js` centralizes both clients; `src/lib/theme.js` owns the theme.

## Views

- **Vault** — lists entries with their gateway metadata, searches by name (and by
  revealed value), reveals a value on demand, copies, adds, edits and deletes.
  The add/edit dialog edits the non-secret metadata (`host` pin, minimum tier,
  require-approval) without re-sending the secret.
- **Approvals** — the open held requests awaiting a human decision, with
  Approve/Deny. Refreshes on connection and polls every 8s while connected.
- **Principals** — the identities known to the gateway, their kind/tier/status,
  and a Revoke action. Enrollment is CLI-only.
- **Activity** — the store's audit trail (never contains secret values), with an
  All/Denied filter.
- **Settings** — change the master password, connect/disconnect the gateway, lock
  the vault now, and a short About block.

Approvals and Principals require a trusted gateway token; until one is
connected they show the connect card instead. The sidebar marks them with `!`.

## User-facing behavior

- Startup calls `GET /api/status`; if unlocked it re-takes the CSRF token from
  the response, loads the store list, and re-validates any saved gateway token.
- Master-password setup validates at least eight characters and a matching
  confirmation. Unlock creates an authenticated session.
- The Vault view masks values by default; a value is fetched only when revealed
  or copied, and kept in view state until hidden or the vault locks.
- Lock clears CSRF, entry/reveal state and the pending count, and returns to the
  Vault view. A `401`/`403` from the store forces the same local reset.
- Tailwind-free, hand-written CSS (`src/app.css`): tokens for light/dark, a
  sidebar shell, and component classes (buttons, fields, cards, tables, badges,
  modals, toasts, spinners).
- Theme is applied as `<html data-theme="light|dark">`; the choice is stored in
  `localStorage['vaultctl.theme']` and defaults to the OS preference.
- Toast messages report action outcomes.

## API contract

Store (`/api/*`):

- `GET /api/status` → `{initialized, unlocked, csrf?}`
- `POST /api/setup` → `{ok, csrf}`
- `POST /api/unlock` → `{ok, csrf}`
- `POST /api/lock` → `{ok}`
- `GET /api/entries` → `{entries: string[], meta: {name: {host, tier_min, needs_approval}}}`
- `GET /api/entries/:name` → `{name, value}`
- `POST /api/entries` `{name, value, host?, tier_min?, needs_approval?}` → `{ok, name}`
- `PATCH /api/entries/:name` `{host?, tier_min?, needs_approval?}` → `{ok, name, host, tier_min, needs_approval}` (metadata only; the value is untouched)
- `DELETE /api/entries/:name` → `{ok}`
- `POST /api/change-password` `{current, new, confirm}` → `{ok}`
- `GET /api/audit?n=200` → `{entries, total}`

Gateway admin (`/gw/*`, trusted token unless noted):

- `GET /gw/health` (no auth) → `{ok, store_unlocked}`
- `GET /gw/whoami` → `{principal, kind, tier}`
- `GET /gw/pending` → `{pending: PendingRow[]}`
- `POST /gw/approve` / `POST /gw/deny` `{id}` → decision result
- `GET /gw/principals` → `{principals: PrincipalRow[]}`
- `POST /gw/revoke` `{name}` → `{principal, revoked}`
- `POST /gw/mint` `{entry}` → a capability placeholder (CLI/agent use)

Store requests send cookies (`credentials: 'include'`); state-changing requests
send `X-CSRF-Token` from setup/unlock (or from `GET /api/status` after a reload).
Full payloads and session flow are in [docs/api.md](docs/api.md).

## Visual system

One owned design system, no third-party UI package and no scenic backdrop.
`src/app.css` defines the tokens (`--bg`, `--surface`, `--text`, `--accent`, …)
for both themes, the layout shell, and the component classes used across the
views. Icons are a small inline stroke set (`src/components/Icon.svelte`) so the
bundle stays dependency-free and the CSP needs no external sprite. Fonts are
self-hosted under `public/fonts` (the strict same-origin CSP forbids webfont
CDNs): Sarabun (Thai + Latin), Space Grotesk and DM Mono.

## Configuration and delivery

- `PORT`, `VAULT_URL` and `VAULTGW_URL` configure `serve.py` at runtime.
- `VITE_VAULT_URL` / `VITE_VAULTGW_URL` configure optional browser API bases at
  build time; leave both empty for same-origin proxying.
- Vite's development/preview proxy targets are configured in `vite.config.js`.
- Build with `npm run build`; output goes to ignored `dist/`.
- `systemd/vaultweb.service` is an example unit with host-specific paths; review
  before installing.

## Verification

```sh
npm run build
git diff --check
```

Backend/store behavior is covered by the repository's Python tests
(`python -m unittest discover -s tests`). See
[docs/development.md](docs/development.md), [docs/deployment.md](docs/deployment.md)
and [docs/security.md](docs/security.md).
