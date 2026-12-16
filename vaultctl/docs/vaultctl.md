# `vaultctl` CLI reference

The CLI is a single static Go binary. It talks to the vault over HTTP; point it
at any instance with `VAULT_URL` (default `http://127.0.0.1:8787`).

```
vaultctl status                          # initialized / unlocked?
vaultctl list                            # all entry names
vaultctl get <name>                      # print a secret to stdout (trusted shells only)
vaultctl set <name> [value] [--stdin]    # create / update (omit value → masked prompt; --stdin reads stdin)
vaultctl delete <name>                   # remove (confirms on a TTY; --force to skip)
vaultctl lock                            # lock and clear local password cache
vaultctl unlock [--remember]             # masked prompt; optionally cache privately
vaultctl change-password                 # rotate using masked prompts
vaultctl exec <name> [--env VAR | --fd VAR | --credfile VAR] -- <cmd> [args...]  # deliver value, never printed
vaultctl audit [N]                       # last N audit records (JSONL, never values)
```

Output is plain text on a TTY; when stdout is a pipe commands emit plain text or
JSON. `--json` forces machine-readable output on any command. The machine
contract matches the legacy CLI (`list` → one name per line, `status`/`set`/
`delete` → JSON, `audit` → JSONL).

## Authentication

Commands first use the session cookie. If the server is locked, the CLI reads
the master password from `~/.vault-password` only when that file is a regular
file with mode `0600` or stricter. Otherwise a terminal command prompts with
masked input. Passwords are never accepted from argv or environment variables.
Use `vaultctl unlock --remember` to cache the password privately; `vaultctl lock`
removes that cache. Session state is cached in `~/.vault-cookie` and
`~/.vault-csrf` (mode `0600`) and expires after 30 minutes of inactivity.

```bash
vaultctl unlock --remember       # masked prompt, private 0600 cache
vaultctl exec NOUS_API_KEY -- my-tool --auth
```

The cache is convenient, not an isolation boundary: processes running as the
same Unix user can read it. `vaultctl lock` clears both the session and cache.

## `exec` — safe consumption

`vaultctl get` prints the plaintext to stdout — the value then lands in your
agent's context, the transcript, and any log that captures command output.
`vaultctl exec` is the safer path: it resolves the value internally, injects it
into the child process's environment, and masks every occurrence (plus any
6+ character fragment) in the child's stdout/stderr. The secret never reaches
the caller's output.

```bash
# pass the key to a command without ever printing it
vaultctl exec NOUS_API_KEY -- my-tool --auth

# override the injected env var name (default: the entry name)
vaultctl exec NOUS_API_KEY --env AUTH_TOKEN -- my-tool --auth

# inspect only what you need, value stays hidden
vaultctl exec NOUS_API_KEY -- python3 -c 'import os; print(len(os.environ["NOUS_API_KEY"]))'
```

```bash
# keep the value out of the environment entirely (systemd-style)
vaultctl exec DBURL --fd DBURL_FD -- migrate        # child reads fd 3
vaultctl exec DBURL --credfile DBURL_FILE -- python myapp.py  # 0400 file, path in env
```

The child's exit code is propagated, so `exec` composes like a normal command.
Prefer `exec` over `get` whenever a secret is consumed by a program rather than
read by a human.

## `audit` — review access

```bash
vaultctl audit 50                  # last 50 records
vaultctl audit 1                   # just the most recent
```

Each line is a JSON object: `ts`, `action`, `name`, `decision`, `reason`,
`remote`. Values are never recorded.

## Building

The CLI is Go (Cobra):

```bash
cd vaultctl
./build-cli.sh              # → cli/vaultctl
./build-cli.sh --install    # → ~/.local/bin/vaultctl
cd cli && go test ./...     # unit tests
```

`deploy.sh` builds and installs the binary automatically.
