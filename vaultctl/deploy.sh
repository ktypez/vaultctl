#!/usr/bin/env bash
# Deploy vaultctl from the dev repo to the service root (no git, runtime files).
# Dev = this git repo; Service = $VAULTCTL_SERVICE_ROOT (default ~/.local/share/vaultctl).
# Data lives in $VAULTCTL_SERVICE_ROOT/data and is never touched by this script.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"                 # .../vaultctl
DST="${VAULTCTL_SERVICE_ROOT:-$HOME/.local/share/vaultctl}"

mkdir -p "$DST"
rsync -a --delete \
  --exclude '.git' \
  --exclude '.blood' \
  --exclude 'data' \
  "$SRC/blood/" "$DST/blood/"
rsync -a "$SRC/systemd/" "$DST/systemd/"

mkdir -p "$DST/data/logs"
echo "deployed: $SRC/blood -> $DST/blood"

# Build and install the Blood CLI (also the server binary).
if [ -x "$SRC/blood/build.sh" ]; then
  "$SRC/blood/build.sh" --install
fi

# run installer if present
if [ -x "$DST/install.sh" ]; then
  VAULTCTL_SERVICE_ROOT="$DST" "$DST/install.sh"
fi
