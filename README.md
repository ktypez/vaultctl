<div align="center">

# 🔐 vaultctl

**A zero-knowledge, password-gated credentials vault for your local network.**

Secrets encrypted at rest (AES-256-GCM, PBKDF2-derived keys). Nothing leaves
your machine. A CLI + TUI for humans, and a credentials gateway so agents can
*use* secrets without ever *seeing* them.

*Self-hosted · No accounts · No telemetry*

</div>

---

## What's in here

| Component | What it is | Where |
| --- | --- | --- |
| **store** | Flask API + encrypted `credentials.enc`. The only holder of the master key. | `vaultctl/` |
| **`vaultctl` CLI + TUI** | One static Go binary: every command plus a full-screen dashboard. | `vaultctl/cli/` |
| **web UI** | Optional Svelte console: manage the store and decide gateway approvals. | `vaultctl/web/` |
| **credentials gateway** | Split-role mediator so an agent gets a *capability*, never a value. | `vaultgw/` |

New here? Read this file. It has two audiences:

- **For humans** — the sections below (setup, CLI/TUI, safe use).
- **For agents** — [`vaultctl/docs/for-agents.md`](vaultctl/docs/for-agents.md)
  (machine contracts, gateways, exit codes).

The full design of the gateway lives in
[`vaultctl/docs/gateway.md`](vaultctl/docs/gateway.md) (internal spec).

---

## For humans

### 1. Build and run

```bash
cd vaultctl
./build-cli.sh --install        # Go CLI → ~/.local/bin/vaultctl
./run.sh --daemon               # store on 127.0.0.1:8787 (mock by default)
VAULT_REAL=1 ./run.sh --daemon  # the real encrypted store
```

The web console is optional. It is one SPA with two same-origin upstreams — the
store (`/api`) and the gateway admin plane (`/gw`) — so it can manage
credentials, decide held approvals and revoke principals in one place:

```bash
cd vaultctl/web && npm ci && npm run build
VAULT_URL=http://127.0.0.1:8787 VAULTGW_URL=http://127.0.0.1:8790 python3 serve.py   # :8788
```

Open the console to set a master password on first run (or do it from the CLI).
Approvals and Principals need a **trusted** `vct_…` token pasted into the connect
card; enrollment itself stays on the CLI.

> ⚠️ If you lose the master password, the data is gone. That is not a bug —
> it is the threat model.

### 2. Use the CLI

Output adapts to its destination: a **terminal** gets the styled interface; a
**pipe** gets plain text or JSON. `--json` forces machine-readable output.

```bash
vaultctl status                       # initialized / unlocked?
vaultctl list                         # entry names
vaultctl set MY_TOKEN "abc123"        # create/update (omit value → masked prompt)
vaultctl get NOUS_API_KEY             # print to stdout (trusted shells only)
vaultctl copy NOUS_API_KEY            # clipboard via OSC52 (works over SSH)
vaultctl delete MY_TOKEN              # remove (confirms on a TTY; --force to skip)
vaultctl unlock / lock                # open / wipe a 30-minute session
vaultctl audit 50                     # last 50 access decisions (never values)
vaultctl change-password              # rotate the master password
vaultctl ui                           # full-screen dashboard
```

`vaultctl ui` is built into the same binary — no Node, no Bun. Keys: `a` add,
`e` edit, `r` rename, `d` delete, `enter` copy, `/` filter, `n` audit,
`w` gateway, `?` help, `q` quit.

### 3. Consume secrets safely

`get` prints the plaintext, so it lands in your shell history, scrollback, and
anything that captures output. **Prefer `exec`** for anything a program
consumes: it injects the value and masks every occurrence in the child's
stdout/stderr.

```bash
# value goes into the child's environment, child output is masked
vaultctl exec NOUS_API_KEY -- my-tool --auth
vaultctl exec NOUS_API_KEY --env AUTH_TOKEN -- my-tool --auth

# keep the value out of the environment entirely (systemd-style)
vaultctl exec DBURL --fd DBURL_FD   -- migrate      # child reads fd 3
vaultctl exec DBURL --credfile DBURL_FILE -- python …  # 0400 file, path in env
```

The child's exit code is propagated, so `exec` composes like a normal command.

### 4. Let an agent use a secret (without ever handing over the value)

An LLM agent that holds a value can leak it — print it, encode it, exfiltrate
it. The **gateway** instead gives the agent an inert placeholder (`vlt_…`) and
substitutes the real value on the outbound request, host-pinned to the entry:

```bash
# 1. (once, as the gateway user) enroll the agent — needs a TTY + unlocked store
python -m vaultgw enroll t3-agent --tier agent      # prints vct_… exactly once

# 2. the agent mints a placeholder (never a value)
export VAULT_IDENTITY_FILE=/run/creds/t3-agent.vct
OPENROUTER_KEY=$(vaultctl token OPENROUTER_API_KEY)   # vlt_…, inert

# 3. requests through the proxy get the real value substituted, host-pinned
export HTTPS_PROXY=http://$VAULT_IDENTITY@127.0.0.1:8789
curl -x "$HTTPS_PROXY" https://openrouter.ai/api/v1/chat -H "Authorization: Bearer $OPENROUTER_KEY"
```

The human/agent CLI also talks to the gateway for the control plane:

```bash
vaultctl whoami            vaultctl gw-status
vaultctl pending           vaultctl approve <id>      vaultctl deny <id>
vaultctl principals        vaultctl revoke <name>
```

`enroll` stays local (`vaultgw enroll`, TTY + unlocked store) — no HTTP route
mints an identity. Full details:
[`vaultctl/docs/for-agents.md`](vaultctl/docs/for-agents.md).

### 5. Deploy as a service

```bash
./vaultctl/deploy.sh                 # rsync source → ~/.local/share/vaultctl, build+install CLI
sudo systemctl restart vaultctl      # then manage as usual
```

`deploy.sh` runs `install.sh`, which installs and restarts `vaultctl.service`.
See [`vaultctl/docs/deployment.md`](vaultctl/docs/deployment.md) for the
source/service-root split, the gateway uid split, and service unlock.

### 6. Back it up

`credentials.enc` is already ciphertext — safe to copy anywhere. An optional
weekly job wraps it in a second GPG AES-256 envelope and pushes it to a private
GitHub repo (needs the host passphrase *and* the master password to restore):

```bash
./vaultctl/install-backup.sh             # install engine + weekly timer
./vaultctl/install-backup.sh --verify    # check the installation
```

Full guide: [`vaultctl/docs/backup.md`](vaultctl/docs/backup.md).

---

## Where secrets are protected (and where they aren't)

- **At rest:** AES-256-GCM per value; the master password is never stored. Only
  a salt and an encrypted verifier are on disk.
- **In memory:** the derived key exists only while unlocked; a restart locks
  everyone out by design.
- **Against accidental echo:** `exec` masks the value (and any 6+ char
  fragment) unconditionally. `get` does not — it is for trusted shells.
- **Against an agent:** the gateway never hands over the value; the agent holds
  a capability bound to `(principal, entry)` and pinned to the entry's host.
- **Not protected:** output masking is not containment (a hostile child can
  `base64` a value it was given); single-uid mode is not an OS boundary; root
  can read memory. `vaultctl hides the value, not the power.`

Details and threat model: [`vaultctl/docs/security.md`](vaultctl/docs/security.md).

---

## Repository layout

```
vaultctl/                  # the store + CLI + web + docs
├── app.py                 # Flask service + encrypted store
├── internal_api.py        # store ↔ gateway surface (unix socket + token)
├── mock_vault.py          # dev-only mock, identical API shape
├── cli/                   # Go CLI + TUI (Cobra + Bubble Tea + Lip Gloss + Huh)
│   ├── cmd/               # command tree (list, get, exec, token, approve, ui, …)
│   └── internal/          # client, gw (admin API), deliver (fd/credfile), ui, theme, …
├── web/                   # optional Svelte UI (serve.py proxies /api → :8787)
├── systemd/               # vaultctl.service, vaultgw.service, vaultgw-serve.service, …
├── docs/                  # for-agents.md, gateway.md (spec), api/security/deployment/backup
├── build-cli.sh           # build the Go binary (+ --install onto PATH)
├── deploy.sh              # source → service root (+ build/install the CLI)
├── install.sh             # install the systemd unit
├── install-backup.sh      # install the offsite backup engine + weekly timer
└── vaultctl-db-backup    # encrypted offsite snapshot engine
vaultgw/                   # credentials gateway (mitmproxy proxy + admin server)
tests/                     # Python unittest suite (store + gateway)
skills/                    # reusable agent skills (e.g. vaultctl-backup)
```

---

## FAQ

**Can I recover a forgotten master password?** No. Zero-knowledge means no
backdoor, no reset.

**Is the web UI required?** No — the CLI, TUI, and HTTP API cover everything.

**Do I have to run the gateway?** No. It is optional; the store + CLI work on
their own with `exec`/`get`.

**Why "vaultctl"?** `vault` (credentials) + `ctl` (control). One name for the
CLI, TUI, web UI, and gateway.

## License

MIT
