# Development

## Prerequisites

- Node.js/npm compatible with the locked Vite and Svelte dependencies.
- Python 3 only if running `serve.py` locally.
- Running services for end-to-end use: a `vaultctl` store
  (`http://127.0.0.1:8787`) and, for the gateway views, a `vaultgw` admin plane
  (`http://127.0.0.1:8790`). The Vite proxy defaults live in `vite.config.js`.

## Install and run

```sh
npm install
npm run dev
```

Open the local Vite URL printed in the terminal. Both upstreams are proxied so
the browser uses same-origin paths:

- `/api/*` → `http://127.0.0.1:8787`
- `/gw/*`  → `http://127.0.0.1:8790` (prefix stripped)

Useful scripts from `package.json`:

- `npm run dev` — Vite development server.
- `npm run build` — production build to `dist/`.
- `npm run preview` — Vite preview server; its proxies use the same targets as
  the dev server.

For production-like local serving, build first and then run `python3 serve.py`
(default port `8788`). See [deployment](deployment.md).

## Configuration

`VITE_VAULT_URL` and `VITE_VAULTGW_URL` are read by `src/lib/api.js` and become
browser-side absolute bases at build time. Both default to empty so same-origin
`/api` and `/gw` paths work through the dev or production proxy. Setting them to
a different origin requires credentialed CORS (store) or a suitable CORS policy
(gateway); prefer the same-origin proxy.

The Vite dev/preview proxy targets are configured in `vite.config.js`. The Python
production proxy uses `VAULT_URL` and `VAULTGW_URL` at runtime, defaulting to the
same two backend addresses. `PORT` sets the production frontend listen port
(default `8788`).

## Project layout

```text
index.html                    HTML shell and #app mount point
public/
  favicon.svg                 App icon
  fonts/                      Self-hosted Sarabun / Space Grotesk / DM Mono
src/
  main.js                     Applies the saved theme, then mounts App
  App.svelte                  Shell: sidebar, topbar, boot, routing, toasts
  app.css                     Owned design system (tokens, layout, components)
  lib/api.js                  Store client (cookie/CSRF) + gateway client (Bearer)
  lib/theme.js                Theme preference (localStorage + data-theme)
  lib/util.js                 Name rules, time formatting, clipboard
  components/
    Icon.svelte               Inline stroke icon set
    Modal.svelte              Accessible dialog (focus, Escape, scrim)
    Toasts.svelte             Transient notifications
    GatewayConnect.svelte     Trusted-token connect card
  views/
    Unlock.svelte             Setup / unlock
    Entries.svelte            Vault list + add/edit metadata dialog
    Approvals.svelte          Pending approval decisions
    Principals.svelte         Principal list + revoke
    Activity.svelte           Store audit trail
    Settings.svelte           Password change, gateway, session
vite.config.js                Svelte plugin and dev/preview upstream proxies
serve.py                      Static production server + dual upstream proxy
systemd/vaultweb.service      Example systemd unit
```

## UI behavior

- `App.svelte` calls `GET /api/status` on startup to choose setup, unlock or the
  shell, and re-takes the CSRF token when the session is already open.
- Secrets stay masked until revealed; a value is fetched on demand, kept in view
  state, and cleared when hidden or when the vault locks.
- Search matches entry names and values that have already been revealed.
- The gateway token is validated with `/gw/whoami`, which must answer with
  `tier: "trusted"`; anything else is refused in the browser.
- Theme is stored in `localStorage['vaultctl.theme']` and applied as
  `<html data-theme>` before the first paint.
- Every view and the add-entry dialog are exercised in a headless-browser smoke
  during development.

## Verify changes

```sh
npm run build
git diff --check
```

Store behavior (including the entry-metadata surface) is covered by the
repository's Python tests from the repo root:

```sh
python -m unittest discover -s tests
```

`dist/` is generated output and is ignored by Git. Rebuild before restarting the
production server so it serves the latest frontend.
