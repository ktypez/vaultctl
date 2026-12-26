# Deployment

vaultctl separates **source** from **runtime**: edit this repo, build the Blood
binary, deploy to a service root, and let systemd manage it.

## Source vs. service root

- Source (this repo): `~/projects/vaultctl`
- Service root (default): `~/.local/share/vaultctl`
- Data lives in `$VAULTCTL_SERVICE_ROOT/data` and is **never** touched by
  `deploy.sh`.

## Build

```bash
./vaultctl/blood/build.sh             # Blood binary → vaultctl/blood/vaultctl
./vaultctl/blood/build.sh --install   # also installs to ~/.local/bin/vaultctl
```

Build needs the Blood toolchain (`~/.blood/bin`) and clang (`~/clang-local`);
`build.sh` wires both into `PATH`/`LD_LIBRARY_PATH` itself. One binary is
both the store (`vaultctl server`) and the CLI.

## Deploy

```bash
./vaultctl/deploy.sh         # sync source, build+install binary, install unit and restart service
```

`deploy.sh` runs `blood/build.sh --install` and then the installer, which
installs and restarts `vaultctl.service`. A service restart clears in-memory
sessions; if no private password cache exists, run
`vaultctl unlock --remember` interactively to restore convenient CLI access.

## Service management

```bash
sudo systemctl status vaultctl
sudo systemctl stop vaultctl
sudo systemctl restart vaultctl
journalctl -u vaultctl -f
```

The installed unit runs from the service root with `VAULT_DATA_DIR` pointed at
its own `data/` directory, so the production service never executes out of a
dev checkout. `ExecStart` runs the same `~/.local/bin/vaultctl` binary with
the `server` argument.

## Rollback to the Python store (this host)

The pre-Blood Python unit is kept as `vaultctl-python.service` and a stamped
backup at `/etc/systemd/system/vaultctl.service.bak-*`. To fall back:

```bash
sudo cp /etc/systemd/system/vaultctl.service.bak-<stamp> /etc/systemd/system/vaultctl.service
sudo systemctl daemon-reload
sudo systemctl restart vaultctl.service
```

The vault file format is identical between implementations, so no data step is
needed.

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
