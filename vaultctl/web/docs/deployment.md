# Production deployment

The console ships as one static bundle plus a small Python server (`serve.py`)
that proxies the two upstreams, so the browser only ever talks to one origin.

## Build and run manually

Build the frontend assets:

```sh
npm install
npm run build
```

Then start the static server and both proxies:

```sh
HOST=127.0.0.1 PORT=8788 \
VAULT_URL=http://127.0.0.1:8787 \
VAULTGW_URL=http://127.0.0.1:8790 \
python3 serve.py
```

`serve.py` requires an existing `dist/`, serves it on `127.0.0.1:$PORT` by
default, forwards `/api/*` to `VAULT_URL` and `/gw/*` (prefix stripped) to
`VAULTGW_URL`. Defaults are port `8788`, store `http://127.0.0.1:8787` and
gateway admin `http://127.0.0.1:8790`. The store must be running; the gateway
admin plane is only needed for the Approvals and Principals views. Leave
`VITE_VAULT_URL`/`VITE_VAULTGW_URL` unset so the browser uses same-origin paths.

Open `http://127.0.0.1:8788/` on the host. The server binds to loopback by
default. For remote access use a trusted private network or a reviewed HTTPS
reverse proxy plus firewall; see [security notes](security.md).

## systemd example

The repository includes `systemd/vaultweb.service`. It assumes:

- The deployed copy is at `/home/admin/.local/share/vaultctl/web`.
- The service account/group is `admin`.
- The store unit is `vaultctl.service` on `127.0.0.1:8787`, and the gateway admin
  plane is `vaultgw-serve.service` on `127.0.0.1:8790`.
- Built files already exist in `dist/`.

Review and adjust the unit for the target host before installing. The repository
installer (`install.sh`, run by `deploy.sh`) copies the unit to
`/etc/systemd/system`, reloads, and (re)starts it. Manual equivalent:

```sh
sudo cp systemd/vaultweb.service /etc/systemd/system/vaultweb.service
sudo systemctl daemon-reload
sudo systemctl enable --now vaultweb.service
```

Check the unit and HTTP endpoints:

```sh
systemctl is-active vaultweb.service
curl -fsS -o /dev/null -w 'frontend %{http_code}\n' http://127.0.0.1:8788/
curl -fsS -o /dev/null -w 'store %{http_code}\n' http://127.0.0.1:8788/api/status
curl -fsS -o /dev/null -w 'gateway %{http_code}\n' http://127.0.0.1:8788/gw/health
```

## Updating the UI

From the repository root, `deploy.sh` mirrors the sources into the service root,
builds/installs the CLI, and (re)starts the units:

```sh
bash vaultctl/deploy.sh
```

If you only changed the frontend you can do the equivalent by hand:

```sh
cd vaultctl/web
npm install
npm run build
sudo systemctl restart vaultweb.service
```

The Python service serves files from `dist/` on each request; restart to load a
fresh process. A frontend `200` does not prove the backend is available; check
`/api/status` and `/gw/health` too.

If systemd reports that the operation requires authentication, run the
administrative command in an authorized interactive session. A build alone does
not restart the running service.

## Logs and troubleshooting

```sh
systemctl status vaultweb.service
journalctl -u vaultweb.service -n 100 --no-pager
```

`serve.py` deliberately does not log request paths or headers (they can carry
identifiers). Common issues:

- `dist/ not found`: run `npm run build`.
- Frontend responds but `/api` fails: confirm the store is active and `VAULT_URL`
  is correct.
- `/gw` fails but `/api` works: confirm `vaultgw-serve.service` is active and
  `VAULTGW_URL` points at the admin plane (the proxy, not the data plane).
- Approvals show the connect card or `401`/`403`: the browser has no
  trusted-`vct_…` token, or the token is expired/revoked.
- Wrong upstream during development: update the proxy targets in
  `vite.config.js`; production uses `VAULT_URL`/`VAULTGW_URL`.
- Port already in use: choose a different `PORT` and update any reverse proxy.
- Changes do not appear: rebuild, verify the HTML references the new hashed
  assets, then reload without stale cache.
