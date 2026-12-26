# vaultblood — vaultctl store ported to Blood

Drop-in replacement for the Python store (`app.py`). Vault file format v1 is
unchanged, so the existing `credentials.enc` is used as-is and rolling back is
just swapping `ExecStart`.

## Status

- `blood check`: ok · `blood test`: 11/11 pass
- `parity.sh`: **40/40** HTTP checks against the Python store on throwaway data
  dirs (setup, unlock, lock, bad CSRF, set/get/list/patch/delete, invalid names,
  audit without values, anti-bruteforce, change-password)
- Cross-compat verified both ways: Blood opens a vault Python wrote, Python
  opens a vault Blood wrote
- The Go `vaultctl` CLI works unmodified against this store (same HTTP, cookie
  and CSRF contract), so no CLI port was needed to ship the store

## Layout

| File | Purpose |
|---|---|
| `vault.blood` | v1 format, hex, PBKDF2-HMAC-SHA256 600k, AES-256-GCM, `try_unlock`, `valid_name`, durable save |
| `state.blood` | in-memory sessions + per-IP anti-bruteforce (process state only) |
| `store_service.blood` | `VaultStore` service; `Shared<Mutex<State>>` layer |
| `audit.blood` | JSONL append + tail; never records values |
| `server.blood` | all 12 routes from `app.py` |
| `vault_tests.blood` | unit tests |
| `parity.sh` | side-by-side HTTP parity harness (throwaway dirs only) |
| `deploy.sh` | staged deploy + one-command rollback |
| `systemd/` | validation unit (`:18788`, vault copy) and live unit (`:8787`) |

## Deploy (run on the host — this session's sandbox cannot reach the user bus)

```
cd ~/projects/vaultblood
./deploy.sh stage1     # :18788 validation instance on a COPY of the vault
VAULT_URL=http://127.0.0.1:18788 vaultctl status
./deploy.sh stage2     # swap live :8787 to Blood
./deploy.sh rollback   # Python store back on :8787
./deploy.sh abort      # stop validation, leave live untouched
```

## Decisions

- `--fd` (inherited fd 3) is dropped: Blood `std.sys` has no `ExtraFiles`
  equivalent. `--env` and `--credfile` are unchanged and remain the supported
  delivery modes.
- The Go CLI is kept as the client. Porting it to Blood is optional and does
  not block this store; the only loss would be TTY prompting, colours, spinner.

## Known differences from Python

- Session keys are plain `Vec<u8>` in memory (Python keeps the same), not yet
  wrapped in `std.crypto.Secret`.
- Vault save uses `write_durable` (temp + rename inside std) rather than
  Python's explicit `fsync` of the directory.
- Anti-bruteforce buckets live in a `Map`; the Python cap of 10 000 per-IP
  buckets is kept.
