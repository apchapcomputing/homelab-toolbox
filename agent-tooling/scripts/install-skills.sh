#!/usr/bin/env bash
# Link every skill in agent-tooling/skills/ into ~/.claude/skills/ for Claude Code.
# A link means edits here take effect at once. Existing files or folders with the same name
# are left alone and reported, never overwritten.
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")/../skills" && pwd)"
dest="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}"
mkdir -p "$dest"

linked=0
for skill in "$src"/*/; do
  [ -f "$skill/SKILL.md" ] || continue
  name="$(basename "$skill")"
  target="$dest/$name"
  if [ -L "$target" ] && [ "$(readlink "$target")" = "${skill%/}" ]; then
    continue
  elif [ -e "$target" ] || [ -L "$target" ]; then
    echo "skip $name: $target already exists and is not a link to this repo" >&2
    continue
  fi
  ln -s "${skill%/}" "$target"
  echo "linked $name"
  linked=$((linked + 1))
done
echo "$linked new link(s) in $dest"
