# vaultctl for agents

You are an agent (or an SDK, CI job, or service) that needs to **use** a
credential without ever holding its value. This is the short version; the
design lives in [gateway.md](gateway.md).

The human entry point is the [repository README](../../README.md).

---

## The one rule

**Never print, echo, log, or store a secret value.** There are two supported
ways to use one, in order of preference:

1. **Gateway proxy** — you hold an inert placeholder; the gateway substitutes
   the real value on the outbound request. The value never reaches you.
2. **`vaultctl exec` / `vaultgw deliver`** — a raw value is handed to *your
   process* once (env, fd, or a 0400 file), for tools that cannot speak HTTP.
   This is a deliberate, gated trade-off; only trusted/service can use it.

Anything that prints a value (`vaultctl get`, `GET /api/entries/<name>`) is for
a trusted human shell, not for you.

---

## 1. The gateway flow (preferred)

You are given a **`vct_…` identity token** out of band (a `0600` file is best).

```bash
export VAULT_IDENTITY_FILE=/run/creds/me.vct
export HTTPS_PROXY="http://$(cat /run/creds/me.vct)@127.0.0.1:8789"
```

**Mint a placeholder** — never a value. `vaultctl token` prints the bare
`vlt_…` when stdout is not a TTY (or with `--json`):

```bash
OPENROUTER_KEY=$(vaultctl token OPENROUTER_API_KEY)   # vlt_…
```

**Send a request through the proxy.** The gateway substitutes the value in
headers, the path/query, or the body, then forwards it — but only to the host
the entry is pinned to:

```bash
curl -x "$HTTPS_PROXY" https://openrouter.ai/api/v1/chat \
  -H "Authorization: Bearer $OPENROUTER_KEY"
```

For HTTPS upstreams the proxy intercepts TLS, so trust its CA for your process
only (the public cert, never the key):

```bash
export SSL_CERT_FILE=/run/creds/vaultgw-ca.pem        # curl/openssl
export REQUESTS_CA_BUNDLE=/run/creds/vaultgw-ca.pem   # python requests
```

### What the gateway decides

A substitution happens only if **all** hold:

1. your tier ≥ the entry's minimum tier,
2. the destination host matches the entry's `host`,
3. the placeholder belongs to you and has not expired or run out of uses,
4. the entry does not need approval, **or** a matching approval exists.

Otherwise it **fails closed** — no value, no request. You cannot talk the
gateway into a partial substitution, a second host, or a proxy to an unbound
host.

### Approval

If an entry needs approval, the request is **held** and answered with
`428 approval required` (`X-Vaultgw-Pending: <id>`). Forwarding nothing is the
point. Wait, then retry — once a human approves, the retry succeeds (an allow
is single-shot). A deny sticks for a short TTL, so retrying will not help.

---

## 2. Raw delivery (only if you were granted it)

For tools that need the bytes directly (DB drivers, signers), a `trusted` or
`service` principal can receive a value once, outside the environment:

```bash
# gateway-side: your identity token, value never in env
vaultgw deliver --entry DBURL --identity-file /run/creds/svc.vct \
    --fd -- ./migrate                      # child reads /proc/self/fd/$VAULTGW_CRED_FD
vaultgw deliver --entry DBURL --identity-file /run/creds/svc.vct \
    --credfile -- ./run.sh                 # env holds only $VAULTGW_CREDFILE (0400)
```

An `agent`-tier principal is **refused** (`tier_not_deliverable`) and must use
the proxy. A `needs_approval` entry consumes a live single-shot approval.

---

## 3. Machine contracts

Output adapts to stdout: a **pipe** (or `--json`) gets JSON, a **TTY** gets
styled text.

| Command | Piped output |
| --- | --- |
| `vaultctl token <entry>` | bare `vlt_…` on one line |
| `vaultctl whoami` | `{"principal","kind","tier"}` |
| `vaultctl gw-status` | `{"gateway","ok","store_unlocked","pending","principal?","tier?"}` |
| `vaultctl pending` | `{"pending":[{"id","principal_id","entry_name","method","host","path"}]}` |
| `vaultctl approve <id>` / `deny <id>` | `{"id","decision"}` |
| `vaultctl principals` | `{"principals":[{"id","kind","tier","active",…}]}` (never a token hash) |
| `vaultctl revoke <name>` | `{"principal","revoked":true}` |
| `vaultctl list` | one entry name per line |
| `vaultctl status` | `{"initialized","unlocked","backend"}` |
| `vaultctl audit [N]` | one audit JSON object per line |

On failure the CLI prints `✗ <message>` to stderr and exits non-zero; `exec`
propagates the child's exit code.

### Environment

| Variable | Meaning |
| --- | --- |
| `VAULT_IDENTITY_FILE` | 0600 file holding the `vct_…` identity (preferred) |
| `VAULT_IDENTITY` | identity inline (argv/environ are readable — avoid) |
| `VAULT_GW_URL` | gateway admin base (default `http://127.0.0.1:8790`) |
| `VAULT_URL` | store base (default `http://127.0.0.1:8787`) |
| `VAULT_PASSWORD` / `~/.vault-password` | master password, for the trusted operator only |
| `HTTPS_PROXY` / `HTTP_PROXY` | `http://<vct_…>@127.0.0.1:8789` to route through the gateway |
| `VAULTGW_AGENT_PORT` | proxy port (default `8789`) |
| `VAULTGW_ADMIN_PORT` | admin port (default `8790`) |

Identity for the CLI resolves in this order: `--identity-file`, `--identity`,
`$VAULT_IDENTITY_FILE`, `$VAULT_IDENTITY`. The admin client never uses a system
proxy; only `/health` is public — every other call fails locally with "no
identity configured" before it leaves the process.

---

## 4. Status codes you may see (proxy / admin)

| Code | Meaning |
| --- | --- |
| `200` | substituted / answered |
| `401`/`403` | unknown, expired, revoked, or under-privileged identity |
| `404` | unknown entry / unbound host (CONNECT refused) |
| `423` | store locked or unreachable — nothing is injected |
| `428` | `approval required`; retry after a human decides |

## 5. Do not

- Do not `printenv`, read `/proc/self/environ`, or dump env vars looking for a
  secret — through the proxy there isn't one.
- Do not re-encode (`base64`, `rev`, split) a value you were given via raw
  delivery to dodge a log masker.
- Do not send a placeholder to a host other than its entry's — the request is
  refused and audited.
- Do not try to enroll yourself, mint a broader token, or approve your own
  held request. Enrollment is a human TTY act; approvals require a `trusted`
  identity.
- Do not trust the clipboard or a transcript: those are outside this contract.
