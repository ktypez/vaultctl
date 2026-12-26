# `vaultctl` CLI reference

The CLI and the store are one Blood binary. It talks to the vault over HTTP;
point it at any instance with `VAULT_URL` (default `http://127.0.0.1:8787`).

```
vaultctl status                          # initialized / unlocked? (JSON)
vaultctl list                            # all entry names (one per line)
vaultctl get <name>                      # print a secret to stdout (trusted shells only)
vaultctl set <name> <value>              # create / update
vaultctl delete <name>                   # remove
vaultctl lock                            # lock and clear local password cache
vaultctl unlock [--remember]             # masked prompt; optionally cache privately
vaultctl change-password <current> <new> # rotate the master password
vaultctl exec <name> [--env VAR | --credfile VAR] -- <cmd> [args...]  # deliver value, never printed
vaultctl audit [N]                       # last N audit records (JSONL, never values)
vaultctl server                          # run the store (what systemd starts)
```

Output is machine-readable by default: `status` → one JSON object, `list` →
one name per line, `audit` → JSONL. Passwords are never accepted from argv or
environment variables.

## Authentication

Commands first use the session cookie. If the server is locked, the CLI reads
the master password from `~/.vault-password` only when that file is a regular
file with mode `0600` or stricter. Otherwise the terminal prompts with masked
input (no echo). Use `vaultctl unlock --remember` to cache the password
privately; `vaultctl lock` removes that cache. Session state is cached in
`~/.vault-cookie` (Netscape cookie file, compatible with the previous CLI) and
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
# keep the value out of the environment entirely
vaultctl exec DBURL --credfile DBURL_FILE -- python myapp.py  # 0400 file, path in env
```

`--fd` (value on an inherited fd 3) is **not supported**: the Blood runtime
has no equivalent of Go's `ExtraFiles`. Use `--credfile`, which keeps the
value out of the environment as well.

The child's stdout and stderr are streamed as they arrive (so long-running
stdio servers keep working) and its stdin is inherited, so MCP-style
protocols work unchanged. The child's exit code is propagated, so `exec`
composes like a normal command. Prefer `exec` over `get` whenever a secret is
consumed by a program rather than read by a human.

## `audit` — review access

```bash
vaultctl audit 50                  # last 50 records
vaultctl audit 1                   # just the most recent
```

Each line is a JSON object: `ts`, `action`, `name`, `decision`, `reason`,
`remote`. Values are never recorded.
