"""``vaultgw`` command line (``python -m vaultgw …``).

Human/operator surface for the gateway: enrollment, the store mirror, token
administration and the admin server. Agents do not use this; they present their
identity token to the admin server or the proxy.
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import Config
from .core import Gateway
from .tokens import IDENTITY_PREFIX


def _print(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
        return
    if isinstance(obj, list):
        if not obj:
            print("(none)")
            return
        for row in obj:
            print("  ".join(f"{k}={v}" for k, v in row.items()))
        return
    for k, v in obj.items():
        print(f"{k}: {v}")


def _gateway(args) -> Gateway:
    return Gateway(Config.from_env())


def enroll_guard(gw: Gateway, stdin=None) -> str | None:
    """Return an error string if enrollment must be refused, else ``None``.

    Enrollment is the root of trust (``docs/gateway.md`` §6): if an agent can
    enroll itself, tiers are meaningless. So it requires (1) an interactive
    TTY — an out-of-band human is present — and (2) a store that is reachable
    and unlocked, i.e. the human has already proven the master password. There
    is deliberately no bypass flag.
    """
    stdin = stdin if stdin is not None else sys.stdin
    if not getattr(stdin, "isatty", lambda: False)():
        return ("enrollment requires an interactive TTY; refusing to "
                "self-enroll a non-interactive caller")
    if not gw.store_unlocked():
        return ("store is locked or unreachable; unlock vaultctl before "
                "enrolling a principal")
    return None


def cmd_init(args) -> int:
    gw = _gateway(args)
    _print({"db": gw.config.db_path, "pepper": gw.config.pepper_file,
            "ok": True}, args.json)
    return 0


def cmd_status(args) -> int:
    gw = _gateway(args)
    try:
        health = gw.store.health()
        store = {"reachable": True, "unlocked": bool(health.get("unlocked"))}
    except Exception as exc:  # noqa: BLE001 - report, do not crash
        store = {"reachable": False, "error": str(exc)}
    _print({
        "db": gw.config.db_path,
        "store_socket": gw.config.store_socket,
        "store": store,
        "principals": len(gw.db.list_principals()),
        "entries": len(gw.db.list_entries()),
        "capabilities": len(gw.db.list_capabilities()),
    }, args.json)
    return 0


def cmd_sync(args) -> int:
    gw = _gateway(args)
    count = gw.sync_entries()
    _print({"synced": count}, args.json)
    return 0


def cmd_enroll(args) -> int:
    gw = _gateway(args)
    refusal = enroll_guard(gw)
    if refusal:
        print(f"error: {refusal}", file=sys.stderr)
        return 1
    try:
        token = gw.enroll(args.name, kind=args.kind, tier=args.tier, ttl=args.ttl)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        _print({"principal": args.name, "token": token}, args.json)
    else:
        print(f"principal enrolled: {args.name} (kind={args.kind}, tier={args.tier})")
        print(f"identity token ({IDENTITY_PREFIX}…), shown once — store it now:")
        print(f"  {token}")
    return 0


def cmd_principals(args) -> int:
    gw = _gateway(args)
    _print(gw.db.list_principals(), args.json)
    return 0


def cmd_revoke(args) -> int:
    gw = _gateway(args)
    ok = gw.revoke(args.name)
    _print({"principal": args.name, "revoked": ok}, args.json)
    return 0 if ok else 1


def cmd_mint(args) -> int:
    gw = _gateway(args)
    principal = gw.db.principal(args.name)
    if not gw.db.principal_active(principal):
        print(f"error: no active principal {args.name!r}", file=sys.stderr)
        return 1
    status, payload = gw.mint(principal, args.entry, ttl=args.ttl, uses=args.uses)
    if status != 200:
        _print(payload, args.json)
        return 1
    _print(payload, args.json)
    return 0


def cmd_tokens(args) -> int:
    gw = _gateway(args)
    _print(gw.db.list_capabilities(args.name), args.json)
    return 0


def cmd_revoke_token(args) -> int:
    gw = _gateway(args)
    ok = gw.revoke_capability(args.placeholder)
    _print({"placeholder": args.placeholder, "revoked": ok}, args.json)
    return 0 if ok else 1


def cmd_purge(args) -> int:
    gw = _gateway(args)
    _print(gw.purge_expired(), args.json)
    return 0


def cmd_pending(args) -> int:
    gw = _gateway(args)
    _print(gw.pending_approvals(), args.json)
    return 0


def cmd_approve(args) -> int:
    gw = _gateway(args)
    status, payload = gw.decide_approval(args.id, "allow")
    _print(payload, args.json)
    return 0 if status == 200 else 1


def cmd_deny(args) -> int:
    gw = _gateway(args)
    status, payload = gw.decide_approval(args.id, "deny")
    _print(payload, args.json)
    return 0 if status == 200 else 1


def cmd_ca(args) -> int:
    from . import ca
    try:
        cert = ca.ensure_ca(Config.from_env().ca_dir)
    except Exception as exc:  # mitmproxy missing or CA dir unwritable
        print(f"error: cannot prepare MITM CA: {exc}", file=sys.stderr)
        return 1
    if args.export:
        data = ca.cert_pem(Config.from_env().ca_dir) or b""
        with open(args.export, "wb") as f:
            f.write(data)
        try:
            import os
            os.chmod(args.export, 0o644)
        except OSError:
            pass
        _print({"cert": cert, "exported": args.export}, args.json)
        return 0
    _print({"ca_dir": Config.from_env().ca_dir, "cert": cert}, args.json)
    return 0


def cmd_audit(args) -> int:
    gw = _gateway(args)
    _print(gw.db.recent_audit(args.n), args.json)
    return 0


def cmd_envelope(args) -> int:
    gw = _gateway(args)
    action = args.action
    if action == "sync":
        names = args.entry or None
        _print(gw.sync_envelopes(names), args.json)
        return 0
    if action == "list":
        _print(gw.list_envelopes(), args.json)
        return 0
    if action == "clear":
        _print({"cleared": gw.clear_envelopes()}, args.json)
        return 0
    if action == "pubkey":
        _print({"public_key": gw.envelope_public_key().hex()}, args.json)
        return 0
    print(f"error: unknown envelope action {action!r}", file=sys.stderr)
    return 2


def _read_identity(args) -> str | None:
    import os
    if getattr(args, "identity", None):
        return args.identity
    path = getattr(args, "identity_file", None) or os.environ.get(
        "VAULT_IDENTITY_FILE")
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError as exc:
            print(f"error: cannot read identity file: {exc}", file=sys.stderr)
            return None
    return os.environ.get("VAULT_IDENTITY")


def cmd_deliver(args) -> int:
    """Hand a value to a non-HTTP child via an fd or a 0400 credential file."""
    from . import deliver
    gw = _gateway(args)
    token = _read_identity(args)
    if not token:
        print("error: no identity token (--identity-file, --identity or "
              "VAULT_IDENTITY)", file=sys.stderr)
        return 2
    principal = gw.principal_by_token(token)
    if not principal:
        print("error: unknown or inactive identity", file=sys.stderr)
        return 1
    value, err = gw.fetch_for_delivery(principal, args.entry)
    if value is None:
        print(f"error: delivery denied ({err})", file=sys.stderr)
        return 1
    command = list(getattr(args, "command", []) or [])
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        print("error: no command to run (usage: … -- CMD [ARGS…])",
              file=sys.stderr)
        return 2
    use_credfile = bool(getattr(args, "credfile", False))
    code = deliver.run_delivery(
        command, value, use_credfile=use_credfile,
        credfile_name=getattr(args, "credfile_name", "secret"),
        cwd=getattr(args, "cwd", None))
    return code if isinstance(code, int) else 1


def cmd_serve(args) -> int:
    from .server import serve
    gw = _gateway(args)
    if args.port:
        gw.config.admin_port = args.port
    print(f"vaultgw admin on http://{gw.config.admin_host}:{gw.config.admin_port}"
          f"  (store: {gw.config.store_socket})")
    try:
        serve(gw.config, gw)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_proxy(args) -> int:
    from .proxy import run_proxy
    gw = _gateway(args)
    if args.port:
        gw.config.agent_port = args.port
    if args.host:
        gw.config.agent_host = args.host
    print(f"vaultgw proxy on http://{gw.config.agent_host}:{gw.config.agent_port}"
          f"  (store: {gw.config.store_socket})")
    try:
        run_proxy(gw.config, gw)
    except KeyboardInterrupt:
        pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vaultgw",
                                     description="agent-facing credentials gateway")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create the gateway database + pepper").set_defaults(
        func=cmd_init)
    sub.add_parser("status", help="store + gateway status").set_defaults(
        func=cmd_status)
    sub.add_parser("sync", help="mirror store entry metadata").set_defaults(
        func=cmd_sync)

    p = sub.add_parser("enroll", help="create a principal (human TTY only)")
    p.add_argument("name")
    p.add_argument("--kind", default="agent", choices=["human", "agent", "service"])
    p.add_argument("--tier", default="agent",
                   choices=["trusted", "agent", "service", "none"])
    p.add_argument("--ttl", type=int, default=None, help="seconds until expiry")
    p.set_defaults(func=cmd_enroll)

    sub.add_parser("principals", help="list principals").set_defaults(
        func=cmd_principals)

    p = sub.add_parser("revoke", help="revoke a principal")
    p.add_argument("name")
    p.set_defaults(func=cmd_revoke)

    p = sub.add_parser("mint", help="mint a capability placeholder for a principal")
    p.add_argument("name")
    p.add_argument("entry")
    p.add_argument("--ttl", type=int, default=None)
    p.add_argument("--uses", type=int, default=None,
                   help="limit the placeholder to N uses (default unlimited)")
    p.set_defaults(func=cmd_mint)

    p = sub.add_parser("tokens", help="list capability placeholders")
    p.add_argument("name", nargs="?", default=None)
    p.set_defaults(func=cmd_tokens)

    p = sub.add_parser("revoke-token", help="revoke one capability placeholder")
    p.add_argument("placeholder")
    p.set_defaults(func=cmd_revoke_token)

    sub.add_parser("purge", help="drop expired placeholders and approvals"
                   ).set_defaults(func=cmd_purge)

    sub.add_parser("pending", help="list held requests awaiting approval"
                   ).set_defaults(func=cmd_pending)

    p = sub.add_parser("approve", help="approve a held request")
    p.add_argument("id")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("deny", help="deny a held request")
    p.add_argument("id")
    p.set_defaults(func=cmd_deny)

    p = sub.add_parser("audit", help="recent gateway audit records")
    p.add_argument("-n", type=int, default=20)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("envelope",
                       help="v2 envelope re-wrap: sync/list/clear/pubkey (§4.1)")
    p.add_argument("action", choices=["sync", "list", "clear", "pubkey"])
    p.add_argument("--entry", action="append", default=None,
                   help="sync only these entries (repeatable; default all)")
    p.set_defaults(func=cmd_envelope)

    p = sub.add_parser(
        "deliver",
        help="run a child with an entry delivered via fd/credfile (never env)")
    p.add_argument("--entry", required=True, help="store entry name")
    p.add_argument("--identity-file", default=None,
                   help="file holding the vct_… identity token (0600)")
    p.add_argument("--identity", default=None,
                   help="identity token inline (prefer --identity-file)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--fd", dest="fd", action="store_true",
                      help="deliver via an inherited memfd (default)")
    mode.add_argument("--credfile", dest="credfile", action="store_true",
                      help="deliver via a 0400 file in a 0700 temp dir")
    p.add_argument("--credfile-name", default="secret",
                   help="file name inside the credential dir")
    p.add_argument("--cwd", default=None, help="child working directory")
    p.add_argument("command", nargs=argparse.REMAINDER,
                   help="-- command and arguments for the child")
    p.set_defaults(func=cmd_deliver)

    p = sub.add_parser("ca", help="create/show the MITM CA (public cert only)")
    p.add_argument("--export", default=None,
                   help="write the public cert to this path (never the key)")
    p.set_defaults(func=cmd_ca)

    p = sub.add_parser("serve", help="run the admin/control server")
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("proxy", help="run the agent-facing forward proxy")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--host", default=None)
    p.set_defaults(func=cmd_proxy)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
