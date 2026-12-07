# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

A solo operator/admin: the one person who runs the vaultctl host on a home or
small network, and the same person who uses the `vaultctl` CLI. They reach for
the web console when a browser is the better tool than the terminal — chiefly to
manage the encrypted store and to decide held gateway approvals. Mobile use is
occasional (checking and deciding approvals away from the desk), not primary.

## Product Purpose

vaultctl is a zero-knowledge, password-gated credentials vault for a local
network, plus a credentials gateway so agents can *use* secrets without ever
seeing them. The store (`vaultctl/`) is the only holder of the master key; the
Go CLI/TUI is the human interface; the gateway (`vaultgw/`) mediates agent
access. The **web console** (`vaultctl/web/`) is an optional browser surface
over the same two planes: the store API (`/api`) and the gateway admin plane
(`/gw`).

Success for the console is giving the operator the same authority the CLI has —
manage credentials and decide/revoke gateway principals — from a browser, for a
single operator, without weakening the zero-knowledge model.

## Positioning

A neighbouring password manager stores your secrets and hands them back. The
vaultctl gateway gives an agent an inert placeholder (`vlt_…`) and substitutes
the real value on the outbound request, host-pinned to the entry — the agent
holds a capability bound to `(principal, entry)`, never the value. The vault
hides the value, not the power.

## Operating Context

- Self-hosted on a local network. The console is a Svelte SPA built with Vite and
  served by `vaultctl/web/serve.py`, which proxies `/api` → store (:8787) and
  `/gw` → gateway admin plane (:8790) so everything is same-origin.
- One of three human surfaces (CLI, TUI dashboard, web console) over one store;
  the CLI covers everything the console does.
- Setup: on first run the operator sets a master password in the console (or via
  the CLI). Approvals and Principals require a **trusted** `vct_…` identity token
  pasted into the console's connect card; enrollment itself stays on the CLI.
- The store can be locked; a restart locks everyone out by design. A lost master
  password means the data is gone — the threat model, not a bug.

## Capabilities and Constraints

- Console views:
  - **Vault** — list/add/edit/delete entries; reveal and copy values; search;
    per-entry gateway metadata (allowed host(s), minimum tier, require-approval).
  - **Approvals** — decide pending gateway requests.
  - **Principals** — list and revoke identities.
  - **Activity** — store audit trail, never values.
  - **Settings** — rotate the master password, gateway connection, lock session,
    about.
- Two authentication planes: the store session (password cookie plus an
  `X-CSRF-Token` header) and the gateway admin plane (trusted `vct_…` Bearer
  token). Approvals and Principals require a *trusted*-tier token.
- The gateway is optional; the store and CLI work without it.
- Platform for this record is **web**. The CLI and TUI are terminal surfaces
  described under Operating Context, not part of the web design language.

## Brand Commitments

- Name: **vaultctl** (`vault` + `ctl`) — one name across CLI, TUI, web UI and
  gateway.
- Voice: precise, plain, non-salesy. It states limits honestly ("hides the value,
  not the power"), never overclaims security, and names the recovery in errors.
- Zero accounts, no telemetry, self-hosted; nothing leaves the machine.
- Incumbent design commitments confirmed by the operator: light **and** dark
  themes; a sidebar console shell; an own design system (no third-party UI kit,
  no decorative backdrop); a strict same-origin CSP with self-hosted assets
  (fonts and icons are self-hosted or inline, never from a CDN).
- Preserve incumbent copy and behaviour: refine rather than rewrite, and ask
  before changing factual copy or adding claims.

## Evidence on Hand

- Real product documentation and contracts in-repo: `README.md`,
  `vaultctl/docs/for-agents.md`, `vaultctl/docs/gateway.md` (internal spec),
  `vaultctl/docs/security.md`, `vaultctl/docs/deployment.md`,
  `vaultctl/docs/backup.md`, and `vaultctl/web/SPEC.md`.
- A dev-only mock of the store API (`vaultctl/mock_vault.py`) with the same HTTP
  shape as the real store.
- No customer testimonials, benchmarks, pricing, or third-party logos exist;
  future work must not fabricate any.

## Product Principles

1. **The threat model is the product.** No backdoor, no recovery, no accounts,
   no telemetry; every surface preserves the zero-knowledge guarantee.
2. **Hides the value, not the power.** Give agents a capability, not a secret;
   keep access host-pinned, tier-gated and approvable.
3. **One operator, no ceremony.** Optimise for a single self-hoster: default-deny,
   explicit state, and no onboarding that assumes an IT department.
4. **The browser is a peer of the terminal.** The console offers the same
   authority the CLI has, without behaviour that drifts from it.
5. **State limits plainly.** Show what is protected and what is not; never imply
   a guarantee the implementation cannot keep.
