#!/usr/bin/env bash
# Install the vaultctl systemd unit from the service root.
set -euo pipefail

ROOT="${VAULTCTL_SERVICE_ROOT:-$(cd "$(dirname "$0")" && pwd)}"
SYSD=/etc/systemd/system
UNIT_SRC="$ROOT/systemd/vaultctl.service"

if [ ! -f "$UNIT_SRC" ]; then
  echo "Error: $UNIT_SRC not found"
  exit 1
fi

echo "installing vaultctl.service"
sudo install -m 0644 "$UNIT_SRC" "$SYSD/vaultctl.service"

# Retire legacy units if present.
for legacy in kinko.service vaultweb.service vaultgw.service vaultgw-serve.service; do
  if [ -f "$SYSD/$legacy" ]; then
    sudo systemctl disable --now "$legacy" 2>/dev/null || true
    sudo rm -f "$SYSD/$legacy" "$SYSD/multi-user.target.wants/$legacy"
    echo "removed legacy $legacy"
  fi
done

sudo systemctl daemon-reload
sudo systemctl enable vaultctl.service
sudo systemctl restart vaultctl.service
echo "vaultctl: $(sudo systemctl is-active vaultctl.service)"
