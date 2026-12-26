#!/usr/bin/env bash
# Live switch of the system unit vaultctl.service from Python to Blood.
# Keeps Python unit as vaultctl-python.service for one-command rollback.
set -euo pipefail
BIN=/home/admin/.local/bin/vaultctl-blood
[ -x "$BIN" ] || { echo "missing $BIN"; exit 1; }
curl -sf -o /dev/null -X POST http://127.0.0.1:8787/api/status 2>/dev/null || true

# 0. keep the original python unit for rollback
sudo cp -n /etc/systemd/system/vaultctl.service /etc/systemd/system/vaultctl-python.service
sudo sed -i 's/^Description=.*/Description=Vaultctl (credentials vault) - LEGACY Python store (rollback)/' /etc/systemd/system/vaultctl-python.service
sudo mkdir -p /home/admin/.local/share/vaultctl/data/rollback-$(date +%Y%m%d-%H%M%S)
sudo cp -a /home/admin/.local/share/vaultctl/data/credentials.enc /home/admin/.local/share/vaultctl/data/rollback-$(date +%Y%m%d-%H%M%S)/

# 1. backup live unit then rewrite ExecStart
STAMP=$(date +%Y%m%d-%H%M%S)
sudo cp /etc/systemd/system/vaultctl.service /etc/systemd/system/vaultctl.service.bak-$STAMP
sudo tee /etc/systemd/system/vaultctl.service >/dev/null <<'UNIT'
[Unit]
Description=Vaultctl (credentials vault, Blood)
After=network.target

[Service]
Type=simple
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/home/admin/.local/share/vaultctl/data
User=admin
Group=admin
WorkingDirectory=/home/admin/.local/share/vaultctl
Environment="VAULT_HOST=127.0.0.1"
Environment="VAULT_COOKIE_SECURE=0"
Environment="VAULT_PORT=8787"
Environment="VAULT_DATA_DIR=/home/admin/.local/share/vaultctl/data"
ExecStart=/home/admin/.local/bin/vaultctl-blood server
Restart=on-failure
RestartSec=3
StandardOutput=append:/home/admin/.local/share/vaultctl/data/logs/vault.log
StandardError=append:/home/admin/.local/share/vaultctl/data/logs/vault.log

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl restart vaultctl.service
sleep 1.5
systemctl is-active vaultctl.service
curl -s http://127.0.0.1:8787/api/status; echo
echo "ROLLBACK: sudo cp /etc/systemd/system/vaultctl.service.bak-$STAMP /etc/systemd/system/vaultctl.service && sudo systemctl daemon-reload && sudo systemctl restart vaultctl.service"
