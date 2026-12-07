# Credentials gateway — design spec

> **Status:** P0–P5 landed · **Target:** vaultctl ≥ 0.2 · companion to
> [security.md](security.md) and [api.md](api.md).
> This document describes a split-role architecture in which the encrypted
> store and the agent-facing mediator are separate processes (ideally separate
> uids), so a consumer never receives a plaintext secret.
>
> **Just want to use it?** See [for-agents.md](for-agents.md) for the agent
> contract and the [README](../../README.md) for the human quick start. This
> file is the internal spec.

---

## 1. Motivation

Today vaultctl is a **pull-model store**. The consumer either:

- calls `vaultctl get` / `GET /api/entries/<name>` and receives the plaintext, or
- runs `vaultctl exec KEY -- cmd`, which injects the value into the child's
  environment and masks the child's stdout/stderr.

In both cases the **consumer holds the plaintext**, and masking is best-effort —
[security.md](security.md) says so explicitly: *"output masking is not
containment … it prevents accidental echo, not a hostile child."* Any adversary
inside the consumer — most importantly a prompt-injected LLM agent — can read
`os.environ` / `/proc/self/environ`, re-encode the value (`base64`, `rev`,
split lines), or write it straight to a file or socket, and the secret leaves.

The gateway changes the **delivery mechanism**. The consumer never receives the
plaintext; the value is attached to outgoing requests by a trusted mediator.
Consumers authenticate with scoped, revocable **capability tokens**, so a leaked
token is inert outside the mediator.

### Non-goals

- Replacing OAuth for connected apps (no ~75-app catalog).
- Multi-tenant / team sharing / SSO.
- Protecting against a **root** adversary or anyone who can read the store's
  process memory. That is out of scope, as it always was.

---

## 2. Threat-model delta

| Scenario | vaultctl today | with gateway |
| --- | --- | --- |
| Agent prints the key | value is in `environ` → printed | env holds only a placeholder token |
| Agent encodes the value to dodge masking | `base64`/`rev`/newlines bypass the masker | nothing worth encoding is present |
| Agent writes the value to its own file/socket | masker only covers the child's stdio | value never enters the agent |
| Agent sends the key to `evil.com` | possible if the child has the value | key is host-pinned to its entry |
| Agent performs a dangerous action | possible once unlocked | `needs_approval` holds it, `never` blocks |
| Same-uid process reads the vault file | possible | store runs as a **different uid**; agent cannot reach it |

**Still not solved — the "confused deputy":** the agent can legitimately *use*
an allowed credential (open a PR, push a commit, spend a token) within the
scope that credential grants. The value does not leak, but the *power* is still
exercised. Mitigation is least privilege — small vaults / narrow tiers — not the
mediator itself. This mirrors the honest framing in [security.md](security.md):
"vaultctl hides the value, not the power."

---

## 3. Architecture

Two trust roots: the **store** (human master password, zero-knowledge at rest)
and the **gateway** (agent-facing identity + policy). Three privilege levels.

```
 agent (uid: agent / sandbox)                 human (uid: admin, TTY)
   │ HTTPS_PROXY=http://vct_…@127.0.0.1:8789     │ master password (unlock)
   │ VAULT_IDENTITY=vct_…                         │
   ▼                                              ▼
┌────────────────────────────┐  unix socket  ┌───────────────────────────┐
│ GATEWAY (uid: vaultgw)      │◀─────────────▶│ STORE = vaultctl (uid: vault)│
│ identity · tokens · policy  │  materialize  │ 0700 · AES-256-GCM         │
│ forward proxy (MITM CA)     │  scoped auth  │ audit.jsonl · backup GPG   │
│ SQLite: principals/tokens   │               │ entries(+host,tier_min)    │
└────────────────────────────┘               └───────────────────────────┘
   │ substitute vlt_ → real value (host-pinned)
   ▼
 upstream host (bound per entry)
```

| Component | Runs as | Exposes | Holds |
| --- | --- | --- | --- |
| `vaultctl` (store) | `uid: vault` | unix socket only (no network) | master key in RAM while unlocked; `credentials.enc` |
| `vaultgw` (gateway) | `uid: vaultgw` | agent port (127.0.0.1:8789) | identity tokens (hashed), policy, MITM CA key |
| agent | sandbox / `uid: agent` | — | only placeholder tokens + proxy URL |

### Trust boundaries

- **agent ✗→ store:** cannot read `credentials.enc`, `~/.vault-password`, the
  socket directory (0700, owner `vaultgw`), or the store process memory.
- **store ✗→ network:** never serves agent traffic; reached only over the
  socket, with an authenticated, scoped gateway credential.
- **gateway = single enforcement point:** every allow/deny/proxy decision is
  made here. Do not scatter the checks — one place to audit, one place to fix.

---

## 4. Interfaces

### 4.1 store ↔ gateway (internal, over a unix socket)

The store gains an internal surface, bound to a path only `vaultgw` can open
(directory mode `0700`, owner `vaultgw`). One authenticated consumer: the
gateway. Authenticated with `X-Store-Token` (a 0600 file both sides read).

| Route (internal) | Method | Purpose |
| --- | --- | --- |
| `/internal/entries` | GET | metadata only: `name, host, tier_min, needs_approval, updated` |
| `/internal/materialize` | GET | `?entry=NAME` → plaintext for the gateway to inject (only while unlocked) |
| `/internal/rewrap` | POST | `{names, recipient}` → `{entries: {name: hex}}`, each value re-encrypted to the gateway's X25519 public key (§4.1 v2; only while unlocked) |
| `/internal/health` | GET | liveness for unit supervision |

Materialization is audited on the store side
(`action=materialize, name=…, consumer=gateway, decision=allow|deny, reason=…`),
as is `rewrap` (`action=rewrap`, one row per entry). Neither ever records a
value.

#### Two delivery designs

- **v1 — socket pull (default).** `vaultctl` runs in *service mode* (unlocked);
  the gateway calls `/internal/materialize` on demand. The store never releases
  the master key; the gateway never learns it. Simple, but the value is on the
  hot path and the store must be unlocked while the gateway is running.

- **v2 — envelope re-wrap (offline store).** At human unlock time, the store
  **re-encrypts** each relevant entry under a key held by the gateway (envelope
  re-wrap), hands the gateway a ciphertext it can open alone, then the store can
  be **relocked / taken offline**. This is the ideal form of the split: after one
  human unlock, the store is no longer reachable at all.

  Landed in **P4**. A human operator runs `vaultgw envelope sync` while the store
  is unlocked. The store decrypts each entry with its live key and immediately
  re-wraps it to the gateway's **X25519** public key (`vaultgw envelope pubkey`);
  only ciphertext crosses the socket. The blob is
  `version(1) || ephemeral_pub(32) || nonce(12) || AES-256-GCM ciphertext`, the
  ECDH secret keyed through HKDF-SHA256, the ephemeral public key authenticated
  as GCM AAD, and a fresh ephemeral key per entry. The gateway holds the private
  key (`VAULTGW_ENVELOPE_KEY_FILE`, `0600`) and unwraps locally in
  `Gateway.materialize`, so `materialize` no longer needs the store to be
  reachable or unlocked. A store that predates the route (HTTP `501`) falls back
  to the v1 pull, same trust boundary.

### 4.2 agent ↔ gateway

- **Identity** — the agent authenticates to the proxy via `Proxy-Authorization`
  (so `HTTPS_PROXY=http://vct_…@127.0.0.1:8789` works with curl and most HTTP
  clients). Alternative for clients that can't set proxy auth: **one loopback
  port per principal** (e.g. `:8790` → `t3-agent`, `:8791` → `hermes`); the
  gateway derives the principal from the listening port.
- **Capability** — `vaultctl token <entry>` (agent-side) mints a placeholder
  `vlt_…` bound to `(principal, entry)`; the value lives only in the gateway.
- **Control endpoints** (auth = identity token, `Authorization: Bearer vct_…`):
  - `GET /health` → `{ok, store_unlocked}` — no auth.
  - `GET /whoami` → `{principal, kind, tier}`.
  - `POST /mint {entry}` → `{placeholder, entry, host, expires_at, uses_left,
    needs_approval}` — only for entries the principal's tier allows.
  - `GET /pending`, `POST /approve {id}`, `POST /deny {id}` — approvals, for a
    **`trusted`** identity only (an agent gets `403`).
  - `GET /principals`, `POST /revoke {name}` — identity admin, `trusted` only;
    the token hash is never returned.

  Anything unrecognised is denied (fail-closed). There is deliberately **no**
  enrollment route — see §4.3.


### 4.3 human ↔ store / gateway

The store CLI keeps working (`status`, `get`, `set`, `exec`, `ui`, …). The Go
`vaultctl` CLI now also speaks the gateway admin API (§4.2), so agents and
humans use one binary:

- `vaultctl token <entry>` — mint a placeholder (§4.4); the value stays in the
  gateway.
- `vaultctl whoami` — the principal/kind/tier behind the current identity.
- `vaultctl gw-status` — gateway health, store lock state and pending count.
- `vaultctl pending` / `approve <id>` / `deny <id>` — answer held requests
  (`trusted` identity only).
- `vaultctl principals` / `revoke <name>` — list / revoke identities
  (`trusted` identity only; the token hash is never returned).

**Enrollment is not a route.** It is the root of trust, so it stays on the local
operator CLI — `vaultgw enroll <name> --tier <tier>` as the gateway user,
requiring a TTY and an unlocked store (§6). No HTTP surface, no CLI flag, can
mint a new identity.

### 4.4 CLI surface (agent side)

An agent holds a `vct_…` identity token, resolved in this order:

1. `--identity-file <path>` (a `0600` file — preferred; `argv` is world-readable)
2. `--identity <token>`
3. `$VAULT_IDENTITY_FILE`
4. `$VAULT_IDENTITY`

The base URL is `--gw-url` or `$VAULT_GW_URL`, defaulting to
`http://127.0.0.1:8790`; the client never uses a system proxy (the admin API is
loopback-only). With an identity set, `vaultctl token <entry>` talks to the
gateway and **always prints a placeholder**, never a value (`--json`/non-TTY
output is the bare `vlt_…` on one line, for pipes). A value only ever reaches a
consumer through the proxy or the explicitly-gated raw-delivery path (§9).


---

## 5. Data model

### Store additions (entry metadata)

```jsonc
// credentials store — entries gain two optional fields
"OPENROUTER_KEY": {
  "nonce": "…", "ct": "…",
  "host": "openrouter.ai",   // capability is pinned to this host
  "tier_min": "agent",       // minimum tier required to use it
  "needs_approval": false    // dangerous actions wait for a human
}
```

The store remains the **source of truth** for `host` / `tier_min` /
`needs_approval`; the gateway mirrors them (metadata only, never values).

### Gateway tables (SQLite)

```sql
CREATE TABLE principals (
  id          TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,              -- human | agent | service
  tier        TEXT NOT NULL,              -- trusted | agent | service | none
  token_hash  TEXT NOT NULL,              -- HMAC-SHA256(pepper, token)
  expires_at  INTEGER,                    -- NULL = no expiry
  created_at  INTEGER NOT NULL,
  revoked_at  INTEGER
);

CREATE TABLE entries (                     -- mirror of store metadata
  name           TEXT PRIMARY KEY,
  host           TEXT,
  tier_min       TEXT NOT NULL,
  needs_approval INTEGER NOT NULL DEFAULT 0,
  updated_at     INTEGER NOT NULL
);

CREATE TABLE tokens (                      -- capability placeholders (vlt_…)
  placeholder  TEXT PRIMARY KEY,
  entry_name   TEXT NOT NULL REFERENCES entries(name),
  principal_id TEXT NOT NULL REFERENCES principals(id),
  expires_at   INTEGER NOT NULL,
  uses_left    INTEGER,                   -- NULL = unlimited
  created_at   INTEGER NOT NULL
);

CREATE TABLE pending (                     -- held requests awaiting approval
  id           TEXT PRIMARY KEY,
  principal_id TEXT NOT NULL,
  entry_name   TEXT NOT NULL,
  method       TEXT, host TEXT, path TEXT,
  created_at   INTEGER NOT NULL,
  expires_at   INTEGER NOT NULL,
  decision     TEXT                       -- NULL | allow | deny
);

CREATE TABLE audit (
  ts          INTEGER NOT NULL,
  request_id  TEXT,
  principal   TEXT,
  entry       TEXT,
  host        TEXT,
  decision    TEXT,                       -- allow | deny | hold
  reason      TEXT
);
```

`token_hash = HMAC-SHA256(pepper, token)`; `pepper` is a 0600 gateway secret
(rotate-able, old values kept while rotating — cf. OneCLI's
`CREDENTIAL_PEPPER_SECRET`). Stealing the gateway DB therefore yields no live
tokens.

---

## 6. Tokens

Two distinct meanings — keep them separate, or the design degrades back into env
injection:

- **Identity token** (`vct_…`) — *authentication*. "Who is this caller?"
  Presented once to establish the principal. Safe to store in the agent's env
  *because it is a capability*, not a secret: it grants only what the
  principal's tier allows, is host-pinned downstream, and can be revoked.
- **Capability placeholder** (`vlt_…`) — *authorization to use one entry*.
  Printed into the consumer's env in place of the value. Inert outside the
  gateway; bound to a `(principal, entry)` pair.

Properties (both): opaque, ≥128-bit random, short TTL, individually revocable
(delete the row), and **bound to scope** — a token that leaks changes nothing
about what the holder may do.

### Bootstrap / enrollment (the critical path)

Enrollment is the single most security-sensitive operation. If a compromised
agent can enroll itself, tiers are meaningless. Therefore:

- `vaultctl enroll` requires a **human TTY session with the store unlocked** —
  the same trust level that can already read every secret.
- It prints the identity token **exactly once** and never stores the plaintext.
- Provisioning happens out-of-band: the human runs enroll, then hands the token
  to the agent (env / secret file). There is no self-service registration.

---

## 7. Policy & enforcement

Coarse tiers first; resist a per-tool matrix until there's a proven need.

| Tier | `get` value | proxy use | delivery |
| --- | --- | --- | --- |
| `trusted` | ✅ (human TTY only) | ✅ | direct / fd |
| `agent` | ❌ | ✅ host-pinned, approval-aware | placeholder + proxy |
| `service` | ❌ | ✅ narrow scope, no write | fd / credential-file |
| `none` | ❌ | ❌ | — |

A substitution is allowed only if **all** hold:

1. `principal.tier ≥ entry.tier_min`
2. the destination **host matches** `entry.host`
3. the placeholder belongs to this principal and has not expired / run out
4. `needs_approval` is false, **or** a matching approval exists

Default is **deny**. When the gateway cannot classify a request it does not send
it (**fail closed**). A request that carries no recognized placeholder passes
through **unmodified** (the gateway is not a general-purpose confidentiality
proxy), but a CONNECT to a host tied to no entry is refused outright — the
gateway must not be an open proxy.

### Approval

If `entry.needs_approval`, the gateway **holds** the request: it records a
`pending` row and answers the proxy request with **`428 approval required`**
(and `X-Vaultgw-Pending: <id>`), forwarding nothing. The agent retries after a
short delay; once a human **approves** the id the retry succeeds. `deny` (or the
`VAULTGW_APPROVAL_TIMEOUT` elapsing) drops the request. An **allow is
single-shot** — it authorizes exactly one use and is then consumed, so the next
request holds again. A **deny stays in effect for its TTL**, so an agent cannot
spin on retries hoping to wear the operator down. Reads and idempotent calls
should not require approval — only mutating/dangerous ones.

The hold is **non-blocking** (no proxy thread is parked on a human), which keeps
one unanswered approval from stalling every other request. Decisions come from
the human CLI first (`vaultgw pending` / `approve` / `deny`) or the loopback
admin server (`GET /pending`, `POST /approve`, `POST /deny`), which **require a
`trusted`-tier identity** — an agent token is refused with `403`.

---

## 8. Flows

**Enroll** (human, TTY):
`vaultctl enroll t3-agent --tier agent`
→ store mints `vct_…`, writes `principals` row in the gateway, prints token once.

**Mint** (agent):
`VAULT_IDENTITY=vct_… vaultctl token openrouter_key`
→ gateway `/mint` checks tier → returns `vlt_…` bound to principal+entry.

**Use** (agent):
`curl https://openrouter.ai/api/v1/… -H "Authorization: Bearer $OPENROUTER"`
→ proxy sees `vlt_…` → checks principal/host/approval → replaces with the real
key → forwards; audit row written with the principal. The upstream log shows
the real key; the agent's log/context/environ show only `vlt_…`.

**Revoke** (human):
`vaultctl revoke t3-agent` (or `lock`) → identity rows deleted → every
placeholder for that principal stops resolving.

**Lock** → store clears its session; gateway may keep placeholders but
`materialize` now returns `locked`, so nothing can be injected until the human
re-unlocks.

---

## 9. Delivery tiers (by consumer type)

| Consumer | Mechanism | Value enters consumer? |
| --- | --- | --- |
| HTTP tools (curl, SDKs, LLM APIs) | gateway proxy + placeholder | no |
| Non-HTTP tools needing raw bytes (DB drivers, signers) | `exec --fd KEY=3` / `--credfile` (env holds only the fd/path) | at read time only |
| Trusted human shell | `get` (existing) | yes, by choice |

The `--fd` / `--credfile` tier mimics `systemd LoadCredential=`: the value sits
in an inherited memfd/pipe (or a 0400 file in a per-process dir), read once then
sealed; it never appears in `/proc/environ`, `ps e`, shell history, or a
transcript. It **does** enter the consumer's memory at the moment of use — a
deliberate, documented trade-off for consumers that cannot speak HTTP.

Landed in **P4** as a gateway-side command so policy and materialization stay in
one place and the value never touches the environment:

```sh
# a service consumer with a vct_… identity token (0600 file), run offline via
# its envelope after `vaultgw envelope sync`:
vaultgw deliver --entry DBURL --identity-file /run/creds/svc.vct \
    --fd -- /usr/local/bin/migrate          # child reads /proc/self/fd/$VAULTGW_CRED_FD
vaultgw deliver --entry DBURL --identity-file /run/creds/svc.vct \
    --credfile -- python -c 'open(__import__("os").environ["VAULTGW_CREDFILE"])'
```

Only the `trusted` and `service` tiers may use raw delivery; an `agent` is
refused (`tier_not_deliverable`) and must go through the proxy, which never
releases a value. A `needs_approval` entry requires a live single-shot approval,
consumed on the delivery. The child sees the fd number or file path (never the
value) and a credential file is removed when it exits.

The **operator-side mirror** on the Go `vaultctl` CLI landed in **P5**. It sources
the value from the **store** (the operator is the trusted holder of the master
key) and delivers it the same way — never through the environment:

```sh
vaultctl exec DBURL --fd DBURL_FD -- migrate            # child reads fd 3 (Var=3)
vaultctl exec DBURL --credfile DBURL_FILE -- python …   # env holds the path only
```

`--fd VAR` passes the value on inherited fd 3 and sets `VAR=3`; only fd 3 is
accepted (a single `cmd.ExtraFiles[0]` maps to child fd 3). `--credfile VAR`
writes a `0400` file in a fresh `0700` dir and sets `VAR` to its path. Both are
mutually exclusive with `--env`, and the child's stdout/stderr still pass through
the secret masker. The gateway's `vaultgw deliver` remains the enforcement point
for consumers that hold only a `vct_…` identity token.


---

## 10. Audit & observability

Two streams, correlated by `request_id`:

- **store:** `materialize` events — *which gateway fetch, which entry, allow/deny*.
- **gateway:** `audit` — *which principal, which entry, which host, decision*.

Neither ever records a value. Correlation lets an operator answer "agent X used
entry E on host H at time T, and the store served it", and attribute decisions
to a principal — which the current single-stream log cannot.

---

## 11. TLS / MITM handling

- The gateway is a forward proxy on loopback. Plain-HTTP upstreams need no
  interception; HTTPS upstreams (almost all real APIs) require **TLS
  interception** to read the method/path/headers for policy and substitution.
- Use **mitmproxy** (Python) as the proxy engine — it already handles CONNECT,
  TLS interception, streaming and HTTP/2 correctly — and implement policy +
  substitution as a small **addon**. This keeps bespoke, security-critical code
  to a minimum.
- The MITM **CA private key** is a gateway secret (0600, inside a 0700 dir). The
  CA is created on first proxy start under `VAULTGW_CA_DIR` and mitmproxy is
  pointed at it (`confdir`), so there is exactly one CA per gateway — not the
  per-user `~/.mitmproxy` default.
- Distribute **only the public certificate** into each agent's sandbox trust
  store — never the key, never the host-wide trust store:

  ```sh
  python -m vaultgw ca --export /tmp/vaultgw-ca.pem   # public cert only
  # inside the sandbox only:
  cp /tmp/vaultgw-ca.pem /usr/local/share/ca-certificates/vaultgw.crt
  update-ca-certificates
  ```

  OpenSSL-based clients (`curl`, most SDKs) can instead point at the file with
  `SSL_CERT_FILE=/path/vaultgw-ca.pem` (or `REQUESTS_CA_BUNDLE` for Python
  `requests`), which is often easier to scope per process than a system store.
- Refuse CONNECT to any host not bound to an entry (open-proxy protection).

---

## 12. Failure modes (all fail closed)

| Condition | Behaviour |
| --- | --- |
| Store locked / unreachable | `materialize` fails → request dropped (never sent without the key); with a local envelope (§4.1) the value still resolves |
| Envelope undecryptable (wrong key / tampered) | deny — no silent fall-through to the store; re-sync to repair |
| Gateway cannot classify a request | no substitution; if it is a CONNECT to an unbound host → refused |
| Token expired / revoked / unknown | treat as unauthenticated → deny |
| Approval timed out | request dropped |
| Host mismatch | deny (no substitution) |
| Gateway DB corrupted / pepper missing | deny all (tokens unverifiable) |

---

## 13. Security considerations & limitations

- **Enrollment is the root.** Everything reduces to: only a human TTY session
  can enroll. Guard that path.
- **The gateway is on the hot path** and holds the MITM CA key; a gateway
  compromise yields the scoped set it can materialize. Keep its store credential
  **narrow** (which entries it may fetch) and audit both sides.
- **`service` tier still delivers raw bytes** (fd) — a hostile service consumer
  can exfiltrate at read time. Only `agent` + proxy truly never releases a value.
- **Confused deputy remains** — see §2.
- **`get --trusted` remains a footgun** for any shell running as the human uid;
  it exists only because the human is allowed to see their own secrets.
- **Single-uid fallback.** Until the uid/sandbox split (Phase 3) is in place,
  the tier system is only as strong as the OS user boundary — on a single-uid
  host it is hygiene, not isolation. State this plainly in deployment notes.

---

## 14. Phased plan

| Phase | Deliverable | Security-critical |
| --- | --- | --- |
| **P0** | store internal surface (`/internal/entries`, `/materialize`) over a unix socket + scoped token; run store as its own unit | ✔ internal auth |
| **P1** | gateway skeleton: principals, identity tokens, `enroll`, `/mint`, SQLite schema | ✔ token hashing / enroll |
| **P2** | forward proxy + placeholder substitution + host-pinning + audit | ✔ |
| **P3** | uid split (`DynamicUser=`, `LoadCredential=`), per-sandbox CA, approval flow, TTL/revocation, audit correlation | ✔ |
| **P4** | optional `--fd`/`--credfile` delivery; v2 envelope re-wrap | ⚠ raw-bytes path |
| **P5** | Go CLI gateway surface (`token`, `whoami`, `gw-status`, `pending`, `approve`, `deny`, `principals`, `revoke`) + operator `exec --fd`/`--credfile` mirror | ⚠ raw-bytes path / authn |

P0 → P2 can run in one uid first (process split only) and gain the uid split in
P3 without changing interfaces.

**Status:** P0 + P1 + P2 + P3 + P4 + P5 landed.

- **P0** — `vaultctl/internal_api.py` (+ wiring in `app.py`,
  `tests/test_internal_api.py`, `VAULT_INTERNAL=1` in the unit).
- **P1** — `vaultgw/` package (identities, placeholders, policy, store client,
  admin server, SQLite) + `tests/test_gateway_p1.py`. Human operations are
  exposed as `python -m vaultgw …` for now; wiring the Go `vaultctl` CLI onto
  the gateway (§4.3) follows with the proxy in P2.
  - `enroll` refuses a non-interactive caller and requires a reachable,
    **unlocked** store (§6) — no self-enrollment, no bypass flag.
  - The admin/control server refuses to bind anything but loopback unless
    `VAULTGW_ALLOW_PUBLIC=1` is set explicitly.
- **P2** — the forward proxy: `vaultgw/proxy.py` (mitmproxy addon) +
  `vaultgw/subst.py` and use-time authorization in `core.py`.
  - Identity from `Proxy-Authorization` (`Bearer` or the `Basic` form curl
    sends for a proxy userinfo URL); `CONNECT` authenticates once and the
    tunnel's requests reuse it.
  - **Open-proxy protection:** any request — or `CONNECT` — to a host not bound
    to a store entry is refused (`VAULTGW_ALLOW_HOSTS` adds operator extras).
  - Every `vlt_…` found in headers, the path/query or the body is authorized
    **together**; one failure fails the whole request (no partial
    substitution), then the value is host-pinned-substituted and the
    placeholder consumed.
  - Run it with `python -m vaultgw proxy` (headless `mitmdump`,
    `VAULTGW_AGENT_PORT`). `tests/test_gateway_proxy.py` drives a real
    `mitmdump` against a real store socket and a throwaway upstream
    (skipped where mitmproxy is not installed).

- **P3** — uid split, per-sandbox CA, approvals, TTL/revocation and audit
  correlation.
  - **Approval flow:** a `needs_approval` entry mints an inert placeholder; at
    use time the proxy opens a `pending` row and answers **`428`** (non-blocking
    hold, `X-Vaultgw-Pending`). An allow is single-shot and consumed; a deny
    sticks for its TTL. Decisions via `vaultgw pending|approve|deny` or the
    loopback admin routes, which require a **`trusted`** identity (an agent gets
    `403`). `tests/test_gateway_p3.py`, and the live proxy path in
    `tests/test_gateway_proxy.py`.
  - **TTL / revocation:** `mint --uses N` caps a placeholder; `revoke-token`
    drops one; `revoke <principal>` now also purges its Capabilities and pending
    approvals; `purge` clears expired rows.
  - **Audit correlation:** the proxy passes the mitmproxy flow id as
    `request_id` through `Gateway.materialize` → `/internal/materialize` → the
    store audit `detail.request_id`, so the gateway's `substitute` row and the
    store's `materialize` row join on it (§10). No value is ever recorded.
  - **Per-sandbox CA:** `vaultgw/ca.py` creates one CA under `VAULTGW_CA_DIR`
    (dir 0700, key 0600) and points mitmproxy's `confdir` at it.
    `vaultgw ca --export` writes **only the public cert** for a sandbox trust
    store (§11).
  - **uid split:** `vaultctl/systemd/` gains `vaultgw.service` (proxy) and
    `vaultgw-serve.service` (control) running as a dedicated `vaultgw` user, and
    `vaultctl.service` shares `/run/vaultctl/internal.sock` (0660) and the token
    (0640) with the `vaultgw` group. Store **service unlock** reads the master
    password once from a `LoadCredential=` file (`VAULT_UNLOCK_CREDENTIAL`) and
    keeps only the derived key in RAM — the P0 session-borrow gap is closed.

- **P4** — optional raw-bytes delivery and the v2 envelope re-wrap.
  - **Envelope codec** — `vaultgw/envelope.py` (X25519 + HKDF-SHA256 +
    AES-256-GCM); the store half is `vaultctl/app.py::_envelope_wrap`, which
    only ever sees the **public** key. `tests/test_gateway_p4.py` asserts the two
    halves interoperate and that a wrong key or a tampered blob fails.
  - **Re-wrap** — `vaultgw envelope sync|list|clear|pubkey`; the store route is
    `POST /internal/rewrap` (§4.1). After a sync, `vaultgw` resolves values from
    its local envelopes with the store relocked **and offline** (an end-to-end
    test drives the real store socket, then shuts it down). A `501` (old store)
    falls back to the v1 pull.
  - **Raw delivery** — `vaultgw deliver … -- fd|credfile -- CMD` (§9) via
    `vaultgw/deliver.py`: an inherited memfd (`VAULTGW_CRED_FD`) or a `0400` file
    in a `0700` dir (`VAULTGW_CREDFILE`) that is removed on exit. The value is
    never placed in the environment. Only `trusted`/`service` principals may use
    it (`authorize_delivery` / `fetch_for_delivery` in `core.py`); an `agent` is
    refused, and a `needs_approval` entry consumes a single-shot approval.
  - `tests/test_gateway_p4.py` (29 tests) covers the codec, envelope-preferred
    materialization and fail-closed behaviour, the re-wrap sync and offline
    path, delivery policy, and the fd/credfile mechanism.

- **P5** — the Go `vaultctl` CLI side of the gateway and the operator delivery
  mirror.
  - **Gateway client** — `vaultctl/cli/internal/gw` speaks the admin API over
    loopback (no system proxy), resolving the identity from
    `--identity[-file]` / `$VAULT_IDENTITY[_FILE]` and failing locally with
    `ErrNoIdentity` before any request when none is set. `Health` needs no
    identity; every other call requires one.
  - **Commands** (`vaultctl/cli/cmd/gateway.go`) — `token <entry>`, `whoami`,
    `gw-status`, `pending`, `approve <id>`, `deny <id>`, `principals`,
    `revoke <name>`; the last four require a **`trusted`** identity. Non-TTY
    output is JSON (or the bare placeholder for `token`). `enroll` is not
    exposed here — it stays `vaultgw enroll` (§4.3, §6).
  - **Admin routes** — `server.py` gains `GET /principals` and
    `POST /revoke` (both `trusted`-only); `core.py` gains `list_principals`
    (token hash stripped) alongside the existing `revoke`.
  - **Operator `exec` mirror** — `exec --fd VAR[=3]` / `--credfile VAR`
    (`cmd/actions.go`, `internal/deliver`): the value comes from the **store**
    and is delivered on inherited fd 3 or as a `0400` file, never in the
    environment. The secret masker still wraps the child's output.
  - **Tests** — `internal/gw/gw_test.go`, `internal/deliver/deliver_test.go`
    and `cmd/actions_test.go`; run with `go test ./...`.


---

## 15. Configuration

Store (new):

| Env | Default | Meaning |
| --- | --- | --- |
| `VAULT_INTERNAL` | `0` | `1` enables the internal surface (the unit sets it) |
| `VAULT_INTERNAL_SOCKET` | `$VAULT_DATA_DIR/internal.sock` | unix socket path |
| `VAULT_INTERNAL_TOKEN_FILE` | `$VAULT_DATA_DIR/internal.token` | gateway↔store bearer (created `0600`) |
| `VAULT_INTERNAL_SCOPE` | *(none)* | glob allow-list of entries the gateway may materialize, e.g. `OPENROUTER_*,NOUS_*` (empty = all) |
| `VAULT_INTERNAL_SOCKET_MODE` | `600` | socket mode; `660` for the uid split |
| `VAULT_INTERNAL_TOKEN_MODE` | `600` | bearer-token file mode; `640` for the uid split |
| `VAULT_INTERNAL_SOCKET_GROUP` | *(none)* | group (name or gid) to chgrp the socket + token to, e.g. `vaultgw` |
| `VAULT_UNLOCK_CREDENTIAL` | *(none)* | 0400 file with the master password, read once at start (systemd `LoadCredential=`) |

Service mode note: the internal surface needs the store **unlocked**. In a
service deployment, set `VAULT_UNLOCK_CREDENTIAL` (from a systemd
`LoadCredential=` file) so the store unlocks itself at start and holds only the
derived key in RAM — no browser session, no expiring key. The password **source**
file must be private (mode `0400`); systemd delivers the runtime copy to the
service inside a private tmpfs, so the store accepts a group-read bit only for a
file in `$CREDENTIALS_DIRECTORY` and refuses anything world-readable or
group-writable, staying locked instead. The password is dropped after
derivation. Without `VAULT_UNLOCK_CREDENTIAL` the store falls back to borrowing
a live browser session (and is `423` when locked), as before.

Gateway (new, `VAULTGW_*`):

| Env | Default | Meaning |
| --- | --- | --- |
| `VAULTGW_AGENT_HOST` | `127.0.0.1` | agent-facing proxy bind |
| `VAULTGW_AGENT_PORT` | `8789` | agent-facing proxy port |
| `VAULTGW_ADMIN_HOST` | `127.0.0.1` | human/admin control bind (**loopback only**) |
| `VAULTGW_ADMIN_PORT` | `8790` | human/admin control port |
| `VAULTGW_DB` | `~/.local/share/vaultgw/gateway.db` | SQLite path |
| `VAULTGW_PEPPER_FILE` | `~/.config/vaultgw/pepper` | 0600 HMAC pepper |
| `VAULTGW_STORE_SOCKET` | from store | path to store internal socket |
| `VAULTGW_STORE_TOKEN_FILE` | from store | gateway↔store bearer file |
| `VAULTGW_TOKEN_TTL` | `3600` | default placeholder lifetime (seconds) |
| `VAULTGW_CA_DIR` | `~/.local/share/vaultgw/ca` | MITM CA cert + key (0600) |
| `VAULTGW_APPROVAL_TIMEOUT` | `180` | seconds a held request waits |
| `VAULTGW_ALLOW_HOSTS` | *(none)* | extra proxy egress hosts (comma list, `*.` globs); entry hosts are always allowed |
| `VAULTGW_ENVELOPE_KEY_FILE` | `~/.config/vaultgw/envelope.key` | X25519 private key for v2 envelopes (`0600`, created on first use) |
| `VAULTGW_ENVELOPE_PREFER` | `1` | prefer a local envelope over the store; `0` always pulls from the store |

`VAULTGW_ALLOW_PUBLIC=1` is the only way to bind the control server to a
non-loopback address; without it the gateway refuses to start. There is no
override for the enrollment guard: a TTY and an unlocked store are required.

`install.sh` writes these settings to `/etc/vaultctl/gateway.env`, which both
gateway units load via `EnvironmentFile=` and the `vaultgw-run` helper sources,
so the services and an operator CLI share one configuration.

### Running the gateway (single uid)

```sh
# once: create state; enroll a principal (TTY + store unlocked), print its token
python -m vaultgw init
python -m vaultgw sync
python -m vaultgw enroll t3-agent --tier agent      # prints vct_… exactly once

# optional (P4): re-wrap the entries now, so the store can be locked/offline
python -m vaultgw envelope sync

# the two loops (separate processes; P3 gives them their own uid)
python -m vaultgw serve                              # control: 127.0.0.1:8790
python -m vaultgw proxy                              # proxy:   127.0.0.1:8789
```

The agent then uses the proxy and mints placeholders, e.g.:

```sh
export HTTPS_PROXY=http://$VAULT_IDENTITY@127.0.0.1:8789   # Basic vct_…
export OPENROUTER_KEY=$(curl -s -x "$HTTPS_PROXY" \
  -X POST http://127.0.0.1:8790/mint -d '{"entry":"OPENROUTER_KEY"}' \
  -H "Authorization: Bearer $VAULT_IDENTITY" | jq -r .placeholder)   # vlt_…
curl -x "$HTTPS_PROXY" https://openrouter.ai/api/v1/chat \
  -H "Authorization: Bearer $OPENROUTER_KEY"            # upstream sees the key
```

Do **not** run the proxy with mitmproxy's flow saving (`-w`) or the interactive
console: the flow in memory holds the real value after substitution. The
headless `vaultgw proxy` keeps it off disk and out of logs.

### uid split deployment (P3)

The store and gateway can run as different uids so a compromise of the gateway
does not hand over the master key:

1. **Create the gateway user/group and state dir.**

   ```sh
   sudo groupadd --system vaultgw
   sudo useradd --system --gid vaultgw --home-dir /var/lib/vaultgw \
        --shell /usr/sbin/nologin vaultgw
   sudo install -d -o vaultgw -g vaultgw -m 0700 /var/lib/vaultgw
   # The store chgrp's its socket/token to `vaultgw`, so its user must be a
   # member of the group.
   sudo usermod -aG vaultgw "$USER"
   ```

   `deploy.sh` ships the `vaultgw` package into the service root, so the
   gateway also needs to *read* its own code and the venv there. Grant traverse
   + read via an ACL (a default ACL so later deploys inherit it); `data/` stays
   `0700` and is never exposed:

   ```sh
   SVC="$HOME/.local/share/vaultctl"
   sudo setfacl -m u:vaultgw:rx "$HOME" "$HOME/.local" "$HOME/.local/share" "$SVC"
   sudo setfacl -m  d:u:vaultgw:rx "$SVC"
   sudo setfacl -R -m u:vaultgw:rX "$SVC/venv" "$SVC/vaultgw"
   ```

2. **Install the two gateway units** (`vaultctl/systemd/vaultgw.service`,
   `vaultgw-serve.service`) and enable them. They run as `vaultgw` with
   `ProtectSystem=strict`, writing only `/var/lib/vaultgw`, and start with
   `WorkingDirectory=<service root>` (which holds the `vaultgw` package).
   `deploy.sh` → `install.sh` does this automatically once the `vaultgw` user
   exists.

3. **Wire the store unit** (`vaultctl/systemd/vaultctl.service`): it already
   exposes the socket/token under `/run/vaultctl` with `0660`/`0640` group
   `vaultgw`, and reads the master password once at start via
   `LoadCredential=`. Provision the source file (mode `0400`, root-owned;
   systemd delivers the runtime copy privately to the service):

   ```sh
   sudo install -d -m 0700 /etc/vaultctl
   sudo install -m 0400 /dev/stdin /etc/vaultctl/master_password   # paste, Enter, ^D
   ```

   `install.sh` also writes `/etc/vaultctl/gateway.env` (the shared gateway
   environment used by both units and by `vaultgw-run`).

4. **Initialise the gateway as its own user**, then enroll from a human TTY.
   `vaultgw-run` runs the CLI with the unit's environment; enrollment is the
   root of trust and refuses a non-interactive caller, so run it (and only it)
   from your own terminal:

   ```sh
   SVC="$HOME/.local/share/vaultctl"
   sudo -u vaultgw -H "$SVC/vaultgw-run" init
   sudo -u vaultgw -H "$SVC/vaultgw-run" sync
   sudo -u vaultgw -H "$SVC/vaultgw-run" enroll t3-agent --tier agent
   ```

5. **Approve held requests** (the operator, over loopback — the Go CLI talks to
   the admin server, so no gateway paths are needed):

   ```sh
   vaultctl pending            # list ids awaiting a decision
   vaultctl approve <id>       # one use
   vaultctl deny <id>
   ```

`DynamicUser=` was considered for the gateway but a fixed `vaultgw` user is used
instead: the gateway owns persistent state (SQLite DB, HMAC pepper, MITM CA) that
must keep a stable owner across restarts and be shared with the operator CLI and
both gateway processes. `DynamicUser=` would hand the state a new uid on each
start and split it between the proxy and admin units. The store keeps its
existing fixed user; the important split (`vaultgw` ≠ store user, master key
never in the gateway) is preserved either way.

---

## 16. Testing

Run the suite with `python -m unittest discover -s tests`. The proxy and CA
tests need `mitmproxy` (`pip install mitmproxy`) and are skipped without it; the
rest run everywhere. P3 adds `tests/test_gateway_p3.py` (approvals, TTL/revoke,
audit correlation, trusted-only routes) and `tests/test_gateway_ca.py`, plus the
live approval path in `tests/test_gateway_proxy.py`.

The Go CLI has its own tests under `vaultctl/cli`; run them with
`cd vaultctl/cli && go test ./...`. P5 adds `internal/gw/gw_test.go` (the admin
client against an `httptest` server, identity precedence),
`internal/deliver/deliver_test.go` (fd/credfile mechanics, permissions) and
`cmd/actions_test.go` (`--fd` parsing).


- **Unit:** token hashing/rotation, tier comparison, host matching, placeholder
  binding, approval timeout, revocation.
- **Integration:** enroll → mint → proxy substitution → upstream sees the key;
  assert the agent's `environ`, stdout and context contain only `vlt_…`.
- **Negative:** expired/revoked token, host mismatch, unbound CONNECT, store
  locked mid-request, approval denied — every case must fail closed.
- **Injection drill:** a "malicious" test consumer tries `printenv`, `base64`,
  `/proc/self/environ`, writes the env value to a file, and tries a request to a
  second host — none may yield the real key.

---

## 17. Decisions (locked 2026-12-07)

These were open questions; the defaults below are now **locked** (revisitable,
but treated as the current design):

1. **Delivery** — **v1 socket pull**. Envelope re-wrap (v2) is deferred to P4.
   The store stays unlocked (service mode) while the gateway runs.
2. **Identity presentation** — **`Proxy-Authorization`** on the proxy
   (`HTTPS_PROXY=http://vct_…@127.0.0.1:8789`). Per-principal loopback ports
   remain a documented fallback for clients that can't send proxy auth.
3. **Gateway engine** — **mitmproxy (Python) addon + SQLite**. Least bespoke
   crypto; the addon is the single enforcement point.
4. **Tiers** — **`trusted / agent / service / none`**. Add a `read-only agent`
   only if a concrete need appears.
5. **Approval surface** — **CLI first** (`vaultctl approve` / `deny`); mirror
   into `vaultweb` later.
6. **Metadata sync** — **store → gateway, one way**. The store is the source of
   truth for `host` / `tier_min` / `needs_approval`; the gateway mirrors them.
