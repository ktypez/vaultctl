#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="${HOME:?HOME must be set}"
SKILL_SRC="$ROOT/skills/vaultctl"
SKILL_DST="$HOME_DIR/.config/opencode/skills/vaultctl"
AGENTS="$HOME_DIR/AGENTS.md"
BEGIN="<!-- vaultctl-managed:start -->"
END="<!-- vaultctl-managed:end -->"

if [[ ! -f "$SKILL_SRC/SKILL.md" ]]; then
  echo "Error: missing $SKILL_SRC/SKILL.md" >&2
  exit 1
fi

mkdir -p "$SKILL_DST"
install -m 0644 "$SKILL_SRC/SKILL.md" "$SKILL_DST/SKILL.md"
touch "$AGENTS"

tmp="$(mktemp)"
awk -v begin="$BEGIN" -v end="$END" '
  $0 == begin { skip=1; next }
  $0 == end { skip=0; next }
  !skip { print }
' "$AGENTS" > "$tmp"
cat >> "$tmp" <<EOF

$BEGIN
For credentials, follow the \`vaultctl\` skill. Use \`vaultctl exec\` only;
never print secrets or request the master password. If the private password
cache is unavailable, ask the user to run \`vaultctl unlock --remember\` in a
terminal. After saving a secret, forget it and never repeat it.
$END
EOF
install -m 0644 "$tmp" "$AGENTS"
rm -f "$tmp"

echo "Installed vaultctl skill and updated $AGENTS"
