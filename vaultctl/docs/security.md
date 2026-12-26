# Security & threat model

## What vaultctl protects against

- **Secrets at rest.** `credentials.enc` is AES-256-GCM ciphertext. The key is
  derived from your master password with PBKDF2-HMAC-SHA256 (600,000
  iterations). Stealing the file gives an attacker an offline password-guessing
  problem, not the secrets.
- **Master password handling.** The server stores only a salt and encrypted
  verifier. The CLI can optionally cache the master password in
  `~/.vault-password` (mode `0600`) so it can unlock on demand without exposing
  it in argv, environment variables, terminal output, or agent context.
- **Session scoping.** Sessions are held only in process memory, use HttpOnly session cookies + CSRF tokens, expire after 30 minutes of inactivity, and are all invalidated on restart. Derived keys are never written to disk.
- **Brute force.** Failed unlocks trigger an exponential retry cooldown without blocking request threads.
- **Accidental leakage.** `vaultctl exec` injects a secret into a child
  process's environment and masks the value (and any 6+ character fragment) in
  its stdout/stderr as the output streams by. The masking is unconditional, so
  a redirected `vaultctl exec ... > log.txt` cannot leak the value; it never
  reaches an agent's context, a transcript, or a log. `vaultctl get` still
  prints plaintext and is intended for trusted shells only.
- **Auditability.** Every unlock, list, get, set, and delete is appended to
  `data/audit.jsonl` (mode `0600`) with the decision and reason — never the
  value — so access attempts are reviewable after the fact.

## Implementation note

The store and CLI are written in [Blood](https://github.com/anomalyco/blood),
whose `std.crypto` is pre-1.0 and unaudited. The on-disk format is byte-compatible
with the previous Python implementation (PBKDF2-HMAC-SHA256 + AES-256-GCM, hex
salt/nonce/ciphertext), so the previous store remains a working fallback for
this deployment.

## What vaultctl does *not* protect against

- **Single-uid mode is not a boundary.** Anything running as the same Unix
  user—including an agent with a shell—can read the password cache, cookie
  files, or encrypted vault file. Mode `0600` protects against other Unix users,
  not a hostile process under the same account.
- **Output masking is not containment.** It byte-matches the resolved value in
  child output, so `base64`, `tr`, or `rev` walk straight through it. It
  prevents accidental echo, not a hostile child. Do not allow untrusted binaries
  to receive secrets.
- **Use is not safety.** An agent that can use a credential can do whatever
  that credential allows. vaultctl hides the *value*, not the *power*.
- **Credential power.** `exec` output masking prevents accidental echoes; a
  hostile child can transform or exfiltrate the value.
- **Root / passwordless sudo.** Anyone with root can read process memory and
  the vault. No password manager solves that.

## Recommendations

1. Prefer `vaultctl exec` over `vaultctl get` for any programmatic consumption.
2. Front the service with TLS or reach it over Tailscale/VPN; the default
   deployment speaks cleartext HTTP.
3. Keep `credentials.enc`, `audit.jsonl`, cookie files, and
   `~/.vault-password` at mode `0600`.
4. Back up `credentials.enc` (it is fully encrypted and safe to copy). Lose
   both the file and the master password and there is no recovery path.
5. Rotate the master password with `vaultctl change-password <current> <new>`.
6. Review `vaultctl audit` periodically and prune `audit.jsonl` if it grows.
