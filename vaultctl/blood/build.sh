#!/usr/bin/env bash
# Build the vaultctl binary (Blood) from the repo source.
# Options: --install   also copy the binary to ~/.local/bin/vaultctl
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"                 # .../vaultctl/blood
OUT="${2:-$SRC/vaultctl}"

export PATH="$HOME/.blood/bin:$HOME/clang-local/bin:$PATH"
export LD_LIBRARY_PATH="$HOME/clang-local/usr/lib/llvm-21/lib:$HOME/clang-local/usr/lib/aarch64-linux-gnu:${LD_LIBRARY_PATH:-}"

command -v blood >/dev/null || { echo "blood toolchain not found (~/.blood/bin)"; exit 1; }
cd "$SRC"
blood build -o "$OUT"
echo "built: $OUT"

if [ "${1:-}" = "--install" ]; then
  install -m 0755 "$OUT" "$HOME/.local/bin/vaultctl"
  mkdir -p "$HOME/.opencode/bin"
  ln -sf "$HOME/.local/bin/vaultctl" "$HOME/.opencode/bin/vaultctl"
  echo "installed: $OUT -> $HOME/.local/bin/vaultctl (+ .opencode/bin symlink)"
fi
