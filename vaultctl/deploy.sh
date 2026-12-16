#!/usr/bin/env bash
# Deploy vaultctl from the dev repo to the service root (no git, runtime files).
# Dev = this git repo; Service = $VAULTCTL_SERVICE_ROOT (default ~/.local/share/vaultctl).
# Data lives in $VAULTCTL_SERVICE_ROOT/data and is never touched by this script.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"                 # .../vaultctl
REPO="$(cd "$SRC/.." && pwd)"                        # repo root (holds vaultgw/)
DST="${VAULTCTL_SERVICE_ROOT:-$HOME/.local/share/vaultctl}"

mkdir -p "$DST"
# 'vaultgw' + docs/gateway.md are shipped by the gateway deploy (master
# deploy.sh block below) or installed manually; never let this rsync delete
# them — without vaultgw/*.py the vaultgw units fail with
# "No module named vaultgw.__main__" and flap (Dec 2026 incident).
rsync -a --delete \
  --exclude '.git' \
  --exclude 'node_modules' \
  --exclude '__pycache__' \
  --exclude 'data' \
  --exclude 'venv' \
  --exclude 'cli/vaultctl' \
  --exclude 'vaultgw' \
  --exclude '/docs/gateway.md' \
  "$SRC/" "$DST/"

# `rsync -a` mirrors the source directory mode, and a mode change resets the
# POSIX ACL mask. Keep the service root group-traversable so supplementary
# readers (the gateway user) can still reach their code after a deploy.
chmod g+rx "$DST" 2>/dev/null || true

# The gateway is a sibling package at the repo root; ship it into the service
# root so `python -m vaultgw` (the systemd units' ExecStart) resolves.
if [ -d "$REPO/vaultgw" ]; then
  rsync -a --delete --exclude '__pycache__' "$REPO/vaultgw/" "$DST/vaultgw/"
  echo "deployed gateway: $REPO/vaultgw -> $DST/vaultgw"
fi

mkdir -p "$DST/data/logs"
echo "deployed: $SRC -> $DST"

# Install the vaultctl CLI onto PATH (idempotent).
# The CLI is the Go binary (built here): one static binary that provides
# every command plus the `vaultctl ui` dashboard.
if [ -x "$SRC/build-cli.sh" ]; then
  "$SRC/build-cli.sh" --install
elif [ -x "$SRC/vaultctl" ]; then
  install -m 0755 "$SRC/vaultctl" "$HOME/.local/bin/vaultctl"
  mkdir -p "$HOME/.opencode/bin"
  ln -sf "$HOME/.local/bin/vaultctl" "$HOME/.opencode/bin/vaultctl"
  echo "installed: vaultctl -> $HOME/.local/bin/vaultctl"
fi

# run installer if present
if [ -x "$DST/install.sh" ]; then
  VAULTCTL_SERVICE_ROOT="$DST" "$DST/install.sh"
fi
