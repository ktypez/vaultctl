# Deployment

vaultctl separates **source** from **runtime**: edit this repo, deploy a clean
copy to a service root, and let systemd manage it.

## Source vs. service root

- Source (this repo): `~/projects/vaultctl`
- Service root (default): `~/.local/share/vaultctl`
- Data lives in `$VAULTCTL_SERVICE_ROOT/data` and is **never** touched by
  `deploy.sh`.

## Deploy

```bash
./deploy.sh                  # rsyncs source → service root (excl. .git, data, cli build)
# then manage the service:
sudo systemctl restart vaultctl
```

`deploy.sh` also builds the Go CLI (`build-cli.sh`) and installs it onto
`~/.local/bin/vaultctl`, symlinking it into `~/.opencode/bin`, so a single
deploy updates both the service and the client. Build the binary alone with
`./build-cli.sh` (or `--install` to put it on PATH). A Go toolchain is needed
on the machine that runs `deploy.sh`.

## Service management

```bash
sudo systemctl status vaultctl
sudo systemctl stop vaultctl
sudo systemctl restart vaultctl
journalctl -u vaultctl -f
```

The installed unit runs from the service root with `VAULT_DATA_DIR` pointed at
its own `data/` directory, so the production service never executes out of a
dev checkout. `deploy.sh` also ships the `vaultgw/` gateway package into the
service root, and `install.sh` installs the gateway and web units when their
prerequisites are present.

## Gateway (uid split)

The credentials gateway (`vaultgw/`) runs as its own unprivileged user, so a
gateway compromise does not yield the master key. One-time host setup (as
root):

```bash
sudo groupadd --system vaultgw
sudo useradd --system --gid vaultgw --home-dir /var/lib/vaultgw \
     --shell /usr/sbin/nologin vaultgw
sudo install -d -o vaultgw -g vaultgw -m 0700 /var/lib/vaultgw

# The store chgrp's its internal socket/token to the `vaultgw` group, so the
# store's user must be a member. The gateway also needs to read its own code
# and the venv under the service root; grant traverse + read (plus a default
# ACL so later `deploy.sh` runs inherit it). `data/` stays 0700 — never exposed.
sudo usermod -aG vaultgw "$USER"
sudo setfacl -m u:vaultgw:rx  "$HOME" "$HOME/.local" \
     "$HOME/.local/share" "$HOME/.local/share/vaultctl"
sudo setfacl -m  d:u:vaultgw:rx "$HOME/.local/share/vaultctl"
sudo setfacl -R -m u:vaultgw:rX \
     "$HOME/.local/share/vaultctl/venv" "$HOME/.local/share/vaultctl/vaultgw"

# Service unlock: the store reads this once at start. It must be root-owned
# with no group/other bits, or the store refuses it and stays locked.
sudo install -d -m 0700 /etc/vaultctl
sudo install -m 0400 /dev/stdin /etc/vaultctl/master_password   # paste, ^D
```

Then deploy as usual (`./deploy.sh`). Initialise the gateway as its own user
with the `vaultgw-run` helper, which loads the same environment the units use
(the `gateway.db`, HMAC pepper and MITM CA live in `/var/lib/vaultgw`):

```bash
ROOT="$HOME/.local/share/vaultctl"
sudo -u vaultgw -H "$ROOT/vaultgw-run" init
sudo -u vaultgw -H "$ROOT/vaultgw-run" sync
```

Enrollment is the root of trust and needs a real TTY, so run it from your own
terminal. It prints the `vct_…` identity exactly once:

```bash
sudo -u vaultgw -H "$ROOT/vaultgw-run" enroll <name> --tier agent
```

Operate the approval queue over loopback with the CLI (`vaultctl pending`,
`vaultctl approve <id>`) or as the gateway user, or use the optional web console
(`vaultctl/web`, port `8788`) with a trusted `vct_…` token. The admin server
stays loopback-only; see [gateway.md](gateway.md) for the full spec.

## Backups

`credentials.enc` is fully encrypted — safe to copy into any backup system.
Restore = drop the file back into `data/` and restart. Lose both the file
*and* the master password and there is no recovery path.

`audit.jsonl` is plain JSONL (no secrets) and can be backed up or rotated
freely.

For offsite protection there is an optional weekly job that wraps
`credentials.enc` in a second GPG AES-256 envelope and pushes it to a private
GitHub repository:

```bash
./vaultctl/install-backup.sh          # install engine + weekly user timer
./vaultctl/install-backup.sh --verify # check the installation
```

See [Backups](backup.md) for installation, operation, restore, and security.
