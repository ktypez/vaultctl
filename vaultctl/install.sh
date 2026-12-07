#!/usr/bin/env bash
# Install the Vaultctl systemd units from the service root.
#
# The store unit is always installed. The two gateway units are installed only
# when the dedicated `vaultgw` user exists (see docs/gateway.md §14 — the uid
# split), and the optional web unit when the source tree has it. Enabling a unit
# whose prerequisites are missing would only leave it crash-looping, so we guard
# on the prerequisite instead.
set -euo pipefail

ROOT="${VAULTCTL_SERVICE_ROOT:-$(cd "$(dirname "$0")" && pwd)}"
SYSD=/etc/systemd/system

install_unit() {  # $1 = source .service path
  if [ ! -f "$1" ]; then
    echo "skip: $1 not found"
    return 0
  fi
  echo "installing $(basename "$1")"
  sudo install -m 0644 "$1" "$SYSD/$(basename "$1")"
}

# Store (required).
if [ ! -f "$ROOT/systemd/vaultctl.service" ]; then
  echo "Error: $ROOT/systemd/vaultctl.service not found"
  exit 1
fi
install_unit "$ROOT/systemd/vaultctl.service"

# Gateway (needs the `vaultgw` user/group from the uid-split setup).
HAVE_GW=0
if id vaultgw >/dev/null 2>&1; then
  # Shared gateway environment, read by both units (EnvironmentFile=) and by the
  # `vaultgw-run` helper. Readable by the vaultgw group, not the world.
  if [ -f "$ROOT/systemd/vaultgw.env" ]; then
    sudo install -d -m 0755 /etc/vaultctl
    sudo install -m 0640 -o root -g vaultgw \
         "$ROOT/systemd/vaultgw.env" /etc/vaultctl/gateway.env
    echo "installed /etc/vaultctl/gateway.env"
  fi
  install_unit "$ROOT/systemd/vaultgw.service"
  install_unit "$ROOT/systemd/vaultgw-serve.service"
  HAVE_GW=1
else
  echo "note: no vaultgw user — skipping gateway units (see docs/deployment.md)"
fi

# Web frontend (optional).
install_unit "$ROOT/web/systemd/vaultweb.service"

# Retire the old kinko.service if present.
if [ -f "$SYSD/kinko.service" ]; then
  sudo systemctl disable kinko.service 2>/dev/null || true
  sudo rm -f "$SYSD/kinko.service" "$SYSD/multi-user.target.wants/kinko.service"
fi

sudo systemctl daemon-reload

sudo systemctl enable vaultctl.service
sudo systemctl restart vaultctl.service
echo "vaultctl: $(sudo systemctl is-active vaultctl.service)"

if [ "$HAVE_GW" = 1 ]; then
  sudo systemctl enable vaultgw.service vaultgw-serve.service
  sudo systemctl restart vaultgw.service vaultgw-serve.service
  echo "vaultgw: $(sudo systemctl is-active vaultgw.service)"
  echo "vaultgw-serve: $(sudo systemctl is-active vaultgw-serve.service)"
fi

if [ -f "$SYSD/vaultweb.service" ]; then
  sudo systemctl enable vaultweb.service
  sudo systemctl restart vaultweb.service
  echo "vaultweb: $(sudo systemctl is-active vaultweb.service)"
fi
