#!/usr/bin/env bash
# Deploy the Blood vault store in stages, with a one-command rollback.
# Run on the host (this session's sandbox cannot reach the systemd user bus).
set -euo pipefail
HERE=$(dirname "$0")
ACTION=${1:-stage1}

stage1() {
  echo "=== Stage 1: validation instance on :18788 using a COPY of the vault"
  mkdir -p "$HOME/.local/share/vaultblood/data"
  cp -a "$HOME/.local/share/vaultctl/data/credentials.enc" \
        "$HOME/.local/share/vaultblood/data/credentials.enc"
  chmod 600 "$HOME/.local/share/vaultblood/data/credentials.enc"
  cp "$HERE/systemd/vaultctl-blood.service" "$HOME/.config/systemd/user/"
  systemctl --user daemon-reload
  systemctl --user enable --now vaultctl-blood.service
  sleep 1
  echo "--- status:"
  curl -s http://127.0.0.1:18788/api/status; echo
  echo
  echo "Try it with the REAL Go CLI (reads the vault copy):"
  echo "  VAULT_URL=http://127.0.0.1:18788 vaultctl status"
  echo "  VAULT_URL=http://127.0.0.1:18788 vaultctl unlock --remember"
  echo "  VAULT_URL=http://127.0.0.1:18788 vaultctl list"
  echo
  echo "When satisfied: ./deploy.sh stage2    To abort: ./deploy.sh abort"
}

stage2() {
  echo "=== Stage 2: swap the live :8787 service to the Blood store"
  cp "$HERE/systemd/vaultctl-blood-live.service" "$HOME/.config/systemd/user/"
  systemctl --user daemon-reload
  systemctl --user stop vaultctl.service
  systemctl --user disable vaultctl.service
  systemctl --user enable --now vaultctl-blood-live.service
  sleep 1
  echo "--- live status:"
  curl -s http://127.0.0.1:8787/api/status; echo
  systemctl --user stop vaultctl-blood.service || true
  echo
  echo "Rollback: ./deploy.sh rollback"
}

rollback() {
  echo "=== Rollback: Python store back on :8787"
  systemctl --user stop vaultctl-blood-live.service || true
  systemctl --user disable vaultctl-blood-live.service || true
  systemctl --user enable --now vaultctl.service
  sleep 1
  curl -s http://127.0.0.1:8787/api/status; echo
}

abort() {
  echo "=== Abort validation: stop :18788, leave :8787 (Python) untouched"
  systemctl --user stop vaultctl-blood.service || true
  systemctl --user disable vaultctl-blood.service || true
  rm -rf "$HOME/.local/share/vaultblood/data"
}

case "$ACTION" in
  stage1) stage1 ;;
  stage2) stage2 ;;
  rollback) rollback ;;
  abort) abort ;;
  *) echo "usage: ./deploy.sh stage1|stage2|rollback|abort"; exit 2 ;;
esac
