#!/usr/bin/env bash
# Run on your PC, from anywhere. Pulls from the Dell (read-only; the Dell never gets a key to your PC):
#   1. the sanitized workflow exports, into apc-homelab/n8n-workflows/ in this repo, after a secrets scan.
#      You review `git diff` and commit them yourself.
#   2. the newest database dump, into a folder OUTSIDE git ($N8N_BACKUP_COPY). A dump holds your
#      credentials (encrypted) and execution data. It must never go in the repo.
# The encryption key is not pulled and is not in either of them. Keep it in your password manager.
set -euo pipefail

HOST="${N8N_HOST:-rhel10-dell}"
SSH_USER="${N8N_SSH_USER:-apc}"
REMOTE="${N8N_BACKUP_DIR:-/var/backups/n8n}"
COPY="${N8N_BACKUP_COPY:-$HOME/homelab-backups/n8n}"
APC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOL="$APC/roles/pipeline/files/n8n_recovery.py"
FLOWS="$APC/n8n-workflows"
TARGET="$SSH_USER@$HOST"

die() { echo "n8n-pull-backup: $*" >&2; exit 1; }

top="$(git -C "$APC" rev-parse --show-toplevel 2>/dev/null || true)"
mkdir -p "$COPY"
copy_abs="$(cd "$COPY" && pwd)"
if [[ -n "$top" && ( "$copy_abs" == "$top" || "$copy_abs" == "$top"/* ) ]]; then
  die "N8N_BACKUP_COPY ($copy_abs) is inside the git repo. Dumps must stay out of git."
fi

echo "== state on the Dell"
for f in last-backup restore-test; do
  ssh "$TARGET" "cat '$REMOTE/$f.json'" 2>/dev/null | python3 -c 'import json, sys
d = json.load(sys.stdin)
print("  %s: %s %s" % (sys.argv[1], d.get("at"), "ok" if d.get("ok") else "FAILED: %s" % (d.get("error") or d.get("export_error"))))' "$f" \
    || echo "  $f: not found (has it run yet?)"
done

echo "== workflow exports -> $FLOWS"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
ssh "$TARGET" "tar -C '$REMOTE/workflows' -cf - ." | tar -xf - -C "$tmp"
python3 -B "$TOOL" check "$tmp" || die "an export looks like it holds a secret. Nothing was copied into the repo."
cp "$tmp"/*.json "$FLOWS"/
git -C "$APC" status --short -- n8n-workflows || true
echo "  Review with: git -C '$top' diff -- apc-homelab/n8n-workflows"

echo "== newest database dump -> $copy_abs/db"
mkdir -p "$copy_abs/db"
chmod 700 "$copy_abs" "$copy_abs/db"
latest="$(ssh "$TARGET" "ls -1 '$REMOTE'/db/n8n-*.dump | tail -n 1")"
[[ -n "$latest" ]] || die "no dump on the Dell yet"
name="$(basename "$latest")"
scp -q "$TARGET:$latest" "$TARGET:$latest.json" "$copy_abs/db/"
want="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$copy_abs/db/$name.json")"
got="$(sha256sum "$copy_abs/db/$name" | cut -d" " -f1)"
[[ "$want" == "$got" ]] || die "$name arrived damaged (checksum $got, expected $want). Run it again."
chmod 600 "$copy_abs/db/$name" "$copy_abs/db/$name.json"
echo "  $name verified ($(du -h "$copy_abs/db/$name" | cut -f1))"
echo "Done. Dumps in $copy_abs/db are not pruned; delete old ones yourself."
