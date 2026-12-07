# vaultctl web

A Svelte 5 single-page **operator console** for `vaultctl`: the zero-knowledge
credential store and the `vaultgw` enforcement gateway. The UI is optional — the
store, gateway and CLI run without it.

The console has two jobs and one screen shell:

- **Store** — master-password setup/unlock, browse, add, edit, reveal, copy and
  delete entries, and edit each entry's non-secret gateway metadata (`host`
  pin, minimum tier, require-approval). Activity shows the store's audit trail.
- **Gateway** — a *Approvals* queue for held requests that need a human
  decision, and a *Principals* list where an identity can be revoked. Both
  require a **trusted** `vct_…` operator token.

The visual system is a small, self-contained design: clean, modern and minimal,
with light/dark themes, a sidebar shell and plain components. There is no third
party UI package and no decorative backdrop. Typography (Sarabun for Thai+Latin,
Space Grotesk, DM Mono) is self-hosted under `public/fonts` because the strict
same-origin Content-Security-Policy forbids webfont CDNs.

## Requirements

- Node.js and npm (for development/build).
- Python 3 (for the static server).
- A running `vaultctl` store, default `http://127.0.0.1:8787`.
- For the Approvals and Principals views, a running `vaultgw` admin plane,
  default `http://127.0.0.1:8790`.

## Quick start

```sh
npm install
npm run dev
```

Open the Vite address shown in the terminal (normally `http://localhost:5173`).
The Vite dev server proxies the two upstreams so the console behaves like the
deployed build:

- `/api/*` → `http://127.0.0.1:8787` (the store)
- `/gw/*`  → `http://127.0.0.1:8790` (the gateway admin plane, `/gw` stripped)

Start the store (and, for the gateway views, the gateway) first. The proxy
targets are configured in `vite.config.js`.

Build the static site:

```sh
npm run build
```

Vite writes production assets to `dist/`.

## Run the production server

After building, run:

```sh
python3 serve.py
```

`serve.py` serves `dist/` on `127.0.0.1:8788` by default and proxies both
upstreams, so the browser only ever talks to one origin. Point it at your
services with `VAULT_URL` and `VAULTGW_URL`:

```sh
PORT=8788 \
VAULT_URL=http://127.0.0.1:8787 \
VAULTGW_URL=http://127.0.0.1:8790 \
python3 serve.py
```

The server binds to loopback by default. Put it behind a trusted HTTPS reverse
proxy or reach it only over a private network; see
[deployment](docs/deployment.md). Set `HOST=0.0.0.0` only when you intentionally
need LAN binding and have firewall/TLS controls. For the deployed same-origin
setup, leave `VITE_VAULT_URL`/`VITE_VAULTGW_URL` unset so the browser sends
requests through `serve.py`.

## Configuration

| Variable | Used by | Default | Purpose |
|---|---|---|---|
| `HOST` | `serve.py` | `127.0.0.1` | Listen address |
| `PORT` | `serve.py` | `8788` | Frontend listen port |
| `VAULT_URL` | `serve.py` | `http://127.0.0.1:8787` | Store target for `/api/*` |
| `VAULTGW_URL` | `serve.py` | `http://127.0.0.1:8790` | Gateway admin target for `/gw/*` |
| `VITE_VAULT_URL` | Vite build | empty | Optional absolute store base in the browser; leave empty for the same-origin proxy |
| `VITE_VAULTGW_URL` | Vite build | empty | Optional absolute gateway base in the browser; leave empty for the same-origin proxy |

The Vite dev/preview proxy targets are set separately in `vite.config.js`.

## Connecting to the gateway

Approvals and Principals operate the gateway **admin plane**, which requires a
**trusted**-tier identity. Paste the `vct_…` token into the connect card (in
Approvals, Principals, or Settings). The token is kept in this browser's
`sessionStorage` (`vaultctl.gwtoken`) and sent as a `Bearer` header; it is never
written to the server. Enrollment (`vaultgw enroll`) stays on the operator CLI
and a real TTY — the console can never create an identity.

## Documentation

- [Implementation specification](SPEC.md)
- [Development and project layout](docs/development.md)
- [HTTP API and session flow](docs/api.md)
- [Production deployment and systemd](docs/deployment.md)
- [Security notes and operational precautions](docs/security.md)
- The gateway itself: [`../docs/gateway.md`](../docs/gateway.md)

## Project status

The checked-in unit is `systemd/vaultweb.service`; it runs the deployed copy at
`/home/admin/.local/share/vaultctl/web` and serves port `8788`. Adjust paths,
account and upstream URLs before using it elsewhere. Rebuild the frontend after
changing source, then restart the service to load the new `dist/` assets.
