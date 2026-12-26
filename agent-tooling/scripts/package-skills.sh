#!/usr/bin/env bash
# Zip skills for upload to claude.ai (Settings > Capabilities > Skills).
# Usage: package-skills.sh [name ...]   (no names: every skill)
# Zips land in agent-tooling/dist/, which git ignores.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="$root/dist"
mkdir -p "$out"

if [ "$#" -eq 0 ]; then
  set --
  for skill in "$root"/skills/*/; do
    [ -f "$skill/SKILL.md" ] && set -- "$@" "$(basename "$skill")"
  done
  [ "$#" -gt 0 ] || { echo "no skills in $root/skills" >&2; exit 0; }
fi

for name in "$@"; do
  [ -f "$root/skills/$name/SKILL.md" ] || { echo "no skill named $name" >&2; exit 1; }
  zip_path="$out/$name.zip"
  rm -f "$zip_path"
  (cd "$root/skills" && zip -qr "$zip_path" "$name" -x '*/.DS_Store')
  echo "$zip_path"
done
