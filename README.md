<div align="center">

# 🔐 vaultctl

**A zero-knowledge, password-gated credentials vault for your local network.**

Secrets encrypted at rest (AES-256-GCM, PBKDF2-HMAC-SHA256, 600k iterations).
Nothing leaves your machine. One Blood binary is both the store and the
`vaultctl` CLI — for humans in a terminal and for agents through
`vaultctl exec`, so a secret never has to be printed, logged, or handed to a
model.

*Self-hosted · No accounts · No telemetry · Written in [Blood](https://github.com/anomalyco/blood)*

</div>

---

## What's in here

| Component | What it is | Where |
| --- | --- | --- |
| **store** | Blood HTTP service + encrypted `credentials.enc`. The only holder of the master key. | `vaultctl/blood/` |
| **`vaultctl` CLI** | The same binary: status/list/get/set/delete/unlock/lock/audit/change-password/exec. | `vaultctl/blood/` |
| **agent skill** | Mandatory usage rules for agents (silent consumption, forget-after-save) + installer. | `skills/vaultctl/`, `vaultctl/install-agent.sh` |

> ⚠️ If you lose the master password, the data is gone. That is not a bug —
> it is the threat model.

## Quick start

```bash
cd vaultctl
./blood/build.sh --install        # Blood binary → ~/.local/bin/vaultctl
vaultctl server                   # store on 127.0.0.1:8787 (or via systemd)
```

Initialize the vault once through `POST /api/setup` using a trusted local
client. Then use the CLI:

```bash
vaultctl status                       # initialized / unlocked?
vaultctl list                         # entry names (never values)
vaultctl set MY_TOKEN value           # create or update
vaultctl get NOUS_API_KEY             # print to stdout (trusted shells only)
vaultctl delete MY_TOKEN              # remove
vaultctl unlock                       # masked TTY prompt; opens a 30-minute session
vaultctl unlock --remember            # also cache locally at mode 0600
vaultctl lock                         # lock and clear local session/password cache
vaultctl audit 50                     # last 50 access decisions (never values)
vaultctl change-password <cur> <new>  # rotate the master password
```

`unlock --remember` caches the master password in `~/.vault-password` with
mode `0600`; the CLI never accepts it from argv or environment variables.
Subsequent `exec` calls can unlock the service automatically without displaying
the password. `vaultctl lock` also removes the local password cache.

This protects against accidental output, transcript, and log exposure—not a
shell-capable process under the same Unix user, which can read the cache. Use a
separate Unix account for a stronger OS-level boundary.

`status` prints JSON. `list` prints one name per line. `audit` prints JSONL.
Point the CLI at any instance with `VAULT_URL`.

## Consume secrets without exposing them

`get` prints the plaintext, so it lands in shell history, scrollback, agent
context, transcripts, and any log that captures output. **`exec` is the safe
path:** it resolves the value internally, delivers it to the child process,
and masks every occurrence (plus any 6+ character fragment) in the child's
stdout/stderr. The value never reaches the caller's output. Child stdout and
stderr are streamed as they arrive, and the child's stdin is inherited, so
stdio protocols (MCP) keep working.

```bash
# pass the key to a command without ever printing it
vaultctl exec NOUS_API_KEY -- my-tool --auth
vaultctl exec NOUS_API_KEY --env AUTH_TOKEN -- my-tool --auth

# keep the value out of the environment entirely
vaultctl exec DBURL --credfile DBURL_FILE -- python myapp.py  # 0400 file, path in env

# inspect only what you need, value stays hidden
vaultctl exec NOUS_API_KEY -- python3 -c 'import os; print(len(os.environ["NOUS_API_KEY"]))'
```

`--fd` (inherited fd 3) is not supported. Use `--credfile` for the same
"value never in the environment" guarantee.

The child's exit code is propagated, so `exec` composes like a normal
command. Prefer `exec` over `get` whenever a secret is consumed by a program
rather than read by a human. Agents working on this host are additionally
bound by the `vaultctl` skill and the managed block in `AGENTS.md`
(install via `vaultctl/install-agent.sh`): exec-first, never print secrets,
and forget values after saving them.

## Audit trail

Every unlock, list, get, set, and delete is appended to `data/audit.jsonl`
(mode `0600`) as one JSON object per line — **never the secret value**:

```bash
vaultctl audit 50
```

## HTTP API

Base URL `http://127.0.0.1:8787`. Mutations require `X-CSRF-Token` (returned
by `/api/unlock`). See [`vaultctl/docs/api.md`](vaultctl/docs/api.md) for the
full reference.

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/api/status` | GET | init / unlock state |
| `/api/setup` | POST | first-time password |
| `/api/unlock` | POST | open session + CSRF |
| `/api/lock` | POST | close session |
| `/api/entries` | GET | list names + metadata |
| `/api/entries/<name>` | GET | read one value |
| `/api/entries` | POST | create / update |
| `/api/entries/<name>` | PATCH | update metadata only |
| `/api/entries/<name>` | DELETE | remove |
| `/api/change-password` | POST | rotate master pw |
| `/api/audit` | GET | last N audit records (`?n=N`) |

The on-disk format (`credentials.enc` v1) is unchanged from the previous
Python store: hex salt, PBKDF2-HMAC-SHA256, AES-256-GCM nonce + ciphertext.
A file written by either implementation opens in the other.

## Configuration

All optional, via environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `VAULT_HOST` | `127.0.0.1` | bind address |
| `VAULT_PORT` | `8787` | port |
| `VAULT_DATA_DIR` | *(cwd)* | where `credentials.enc` lives |
| `VAULT_URL` | `http://127.0.0.1:8787` | CLI target |
| `VAULTCTL_HOME` | `$HOME` | session files (cookie, csrf, password cache) |

## Deployment (systemd)

```bash
./vaultctl/deploy.sh                  # sync source, build+install binary, install unit
```

`deploy.sh` installs and restarts `vaultctl.service`. Vault data and backup
units are preserved. See
[`vaultctl/docs/deployment.md`](vaultctl/docs/deployment.md).

## Encrypted offsite backups

`credentials.enc` is already ciphertext — safe to copy anywhere. An optional
weekly job wraps it in a second GPG AES-256 envelope and pushes it to a
private GitHub repo (needs the host passphrase *and* the master password to
restore):

```bash
./vaultctl/install-backup.sh             # install engine + weekly timer
./vaultctl/install-backup.sh --verify    # check the installation
```

Full guide: [`vaultctl/docs/backup.md`](vaultctl/docs/backup.md).

## Security notes

- **At rest:** AES-256-GCM per value; PBKDF2-HMAC-SHA256 (600k iterations).
  Only a salt and an encrypted verifier live on disk.
- **In memory:** the derived key exists only while unlocked, in the server
  process; a restart locks everyone out by design.
- **Accidental leakage:** `exec` masks the value (and any 6+ char fragment)
  unconditionally, including under `> log.txt`. `get` does not — trusted
  shells and human terminals only.
- **Not contained:** output masking is not containment (a hostile child can
  re-encode a value it was given); anything running as your user — including
  an agent with a shell — can read `~/.vault-password` if it is cached. The OS
  user is the trust boundary. Details: [`vaultctl/docs/security.md`](vaultctl/docs/security.md).
- **Toolchain:** Blood crypto (`std.crypto`) is pre-1.0 and unaudited. The
  format is compatible with the previous Python implementation (still in git
  history at `e7b6fd4`), so a fallback store can always be rebuilt from source
  without any data step.

## Repository layout

```
vaultctl/
├── blood/                 # Blood store + CLI (one binary)
│   ├── server.blood       # HTTP routes + main
│   ├── vault.blood        # format v1, PBKDF2, AES-GCM
│   ├── state.blood        # sessions + anti-bruteforce
│   ├── cli.blood          # HTTP client, session files
│   ├── cmds.blood         # CLI commands, exec
│   ├── build.sh           # blood build (+ --install)
│   └── parity.sh          # side-by-side tests vs the old Python store
├── systemd/               # vaultctl.service + backup units
├── docs/                  # CLI, api, security, deployment, backup
├── deploy.sh              # source → service root (+ build/install)
├── install.sh             # installs the systemd unit
├── install-agent.sh       # installs the agent skill + managed AGENTS.md rules
├── install-backup.sh      # installs the offsite backup engine + weekly timer
└── vaultctl-db-backup     # encrypted offsite snapshot engine
skills/                    # agent skills (vaultctl, vaultctl-backup)
```

## FAQ

**Can I recover a forgotten master password?** No. Zero-knowledge means no
backdoor, no reset.

**Why "vaultctl"?** `vault` (credentials) + `ctl` (control).

**Why Blood?** One small static binary for store and CLI, faster PBKDF2 than
the previous Python/OpenSSL path on this host, and no runtime dependency.

## License

MIT
