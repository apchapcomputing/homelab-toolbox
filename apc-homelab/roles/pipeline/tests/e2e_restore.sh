#!/usr/bin/env bash
# End-to-end recovery drill, by hand. Needs podman and the pinned images (it pulls them if missing).
# Run it before bumping n8n_version or postgres_image, and whenever n8n-recovery changes.
#
# It builds its OWN throwaway n8n + Postgres (own pod, own container names, own key secret, no
# network), fills them through n8n's CLI, then runs the real tool against them:
#   backup -> restore-test (secret key, password-manager key, wrong key, damaged dumps)
#   -> a rebuild into a fresh n8n that has already run, then starts n8n and checks it.
# It never touches the real `postgres` and `n8n` containers or the real secret.
#
# Works files stay in $E2E_WORK (a test dump only). Pods and the secret are removed on exit.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APC="$(cd "$HERE/../../.." && pwd)"
TOOL="$HERE/../files/n8n_recovery.py"
export N8N_PODMAN="${PODMAN:-podman}"
read -r -a P <<<"$N8N_PODMAN"
pm() { "${P[@]}" "$@" 2> >(grep -v "pause process" >&2); }

N8N_VERSION="$(sed -n 's/^n8n_version: *"\{0,1\}\([^"# ]*\).*/\1/p' "$APC/group_vars/all.yml")"
PG_IMAGE="${PG_IMAGE:-$(sed -n 's/^postgres_image: *//p' "$APC/group_vars/all.yml" | awk '{print $1}')}"
N8N_IMAGE="${N8N_IMAGE:-docker.n8n.io/n8nio/n8n:$N8N_VERSION}"
export N8N_RESTORE_N8N_IMAGE="$N8N_IMAGE" N8N_RESTORE_PG_IMAGE="$PG_IMAGE"

E2E_WORK="${E2E_WORK:-$(mktemp -d)}"
export N8N_BACKUP_DIR="$E2E_WORK/backups"
export N8N_PG_CONTAINER=drill-src-pg N8N_APP_CONTAINER=drill-src-n8n N8N_KEY_SECRET=drill-key
KEY="$(openssl rand -hex 32)"
WRONG="$(openssl rand -hex 32)"
SRC=drill-src REC=drill-rec
fails=0
pass() { echo "  PASS  $*"; }
fail() { echo "  FAIL  $*"; fails=$((fails + 1)); }
expect_ok()   { local what="$1"; shift; if "$@" >"$E2E_WORK/out.txt" 2>&1; then pass "$what"; else fail "$what"; sed 's/^/        /' "$E2E_WORK/out.txt" | tail -8; fi; }
expect_fail() { local what="$1" pat="$2"; shift 2; if "$@" >"$E2E_WORK/out.txt" 2>&1; then fail "$what (it passed)"; elif grep -q "$pat" "$E2E_WORK/out.txt"; then pass "$what"; else fail "$what (failed, but not for the expected reason)"; sed 's/^/        /' "$E2E_WORK/out.txt" | tail -5; fi; }
cleanup() {
  pm pod rm -f -t 0 "$SRC" "$REC" >/dev/null 2>&1 || true
  pm secret rm "$N8N_KEY_SECRET" >/dev/null 2>&1 || true
  echo "work files (a test dump only) are in $E2E_WORK; delete them when you are done"
}
trap cleanup EXIT
mkdir -p "$E2E_WORK"
echo "n8n $N8N_IMAGE, postgres $PG_IMAGE"

wait_pg() { for _ in $(seq 90); do pm exec "$1" pg_isready -h 127.0.0.1 -U n8n -d n8n >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
start_pg() { # pod name
  pm run -d --pod "$1" --name "$2" --tmpfs /var/lib/postgresql/data:rw,mode=0755 \
    -e POSTGRES_USER=n8n -e POSTGRES_DB=n8n -e POSTGRES_PASSWORD=drillpw "$PG_IMAGE" >/dev/null
  wait_pg "$2"
}
n8n_env=(-e DB_TYPE=postgresdb -e DB_POSTGRESDB_HOST=127.0.0.1 -e DB_POSTGRESDB_USER=n8n
         -e DB_POSTGRESDB_DATABASE=n8n -e DB_POSTGRESDB_PASSWORD=drillpw -e N8N_DIAGNOSTICS_ENABLED=false)

echo "== source instance (what the Dell has)"
pm pod create --name "$SRC" --network none >/dev/null
start_pg "$SRC" drill-src-pg
N8N_ENCRYPTION_KEY="$KEY" pm run -d --pod "$SRC" --name drill-src-n8n --entrypoint sleep "${n8n_env[@]}" -e N8N_ENCRYPTION_KEY "$N8N_IMAGE" infinity >/dev/null
cat >"$E2E_WORK/creds.json" <<JSON
[{"id":"drillcred00000001","name":"Todoist API token","type":"httpHeaderAuth","data":{"name":"Authorization","value":"Bearer DRILL-todoist-0123456789abcdef"}},
 {"id":"drillcred00000002","name":"Telegram bot","type":"telegramApi","data":{"accessToken":"123456789:DRILL-telegram-abcdefghijklmnopqrstu"}}]
JSON
pm cp "$E2E_WORK/creds.json" drill-src-n8n:/tmp/creds.json
pm exec drill-src-n8n n8n import:credentials --input=/tmp/creds.json >/dev/null 2>&1
for f in "$APC"/n8n-workflows/*.json; do
  pm cp "$f" "drill-src-n8n:/tmp/$(basename "$f")"
  pm exec drill-src-n8n n8n import:workflow --input="/tmp/$(basename "$f")" >/dev/null 2>&1
done
printf %s "$KEY" | pm secret create "$N8N_KEY_SECRET" - >/dev/null

echo "== backup"
expect_ok "backup runs" python3 -B "$TOOL" backup
DUMP="$(ls "$N8N_BACKUP_DIR"/db/n8n-*.dump | tail -1)"
expect_ok "workflow exports pass the secrets scan" python3 -B "$TOOL" check "$N8N_BACKUP_DIR/workflows"
expect_ok "the key is not in the backup directory" bash -c "! grep -rqF '$KEY' '$N8N_BACKUP_DIR' && ! grep -qaF '$KEY' '$DUMP'"
expect_ok "the DRILL tokens are not in plain text in the dump" bash -c "! grep -qa 'DRILL-todoist' '$DUMP' && ! grep -qa 'DRILL-telegram' '$DUMP'"

echo "== restore test"
expect_ok   "restore-test, key from the Podman secret" python3 -B "$TOOL" restore-test
expect_ok   "restore-test, key from the password manager (stdin)" bash -c "printf '%s\n' '$KEY' | python3 -B '$TOOL' restore-test --key-stdin"
expect_fail "a wrong key is rejected" "not the encryption key" bash -c "printf '%s\n' '$WRONG' | python3 -B '$TOOL' restore-test --key-stdin"
mkdir -p "$E2E_WORK/bad"
cp "$DUMP" "$E2E_WORK/bad/n8n-1.dump"; cp "$DUMP.json" "$E2E_WORK/bad/n8n-1.dump.json"
python3 -c "
p='$E2E_WORK/bad/n8n-1.dump'; b=bytearray(open(p,'rb').read()); b[5000]^=255; open(p,'wb').write(b)"
expect_fail "a damaged dump is rejected" "damaged" python3 -B "$TOOL" restore-test --dump "$E2E_WORK/bad/n8n-1.dump"
head -c 300000 "$DUMP" >"$E2E_WORK/bad/n8n-2.dump"
python3 -c "
import json,hashlib
m=json.load(open('$DUMP.json')); m['sha256']=hashlib.sha256(open('$E2E_WORK/bad/n8n-2.dump','rb').read()).hexdigest()
json.dump(m,open('$E2E_WORK/bad/n8n-2.dump.json','w'))"
expect_fail "a truncated dump with a matching checksum is rejected" "pg_restore" python3 -B "$TOOL" restore-test --dump "$E2E_WORK/bad/n8n-2.dump"
cp "$DUMP" "$E2E_WORK/bad/n8n-3.dump"
python3 -c "
import json
m=json.load(open('$DUMP.json')); m['key_fingerprint']=None; json.dump(m,open('$E2E_WORK/bad/n8n-3.dump.json','w'))"
expect_fail "no fingerprint on file, wrong key: decrypting catches it" "could not be decrypted" \
  bash -c "printf '%s\n' '$WRONG' | python3 -B '$TOOL' restore-test --dump '$E2E_WORK/bad/n8n-3.dump' --key-stdin"
expect_ok   "a passing restore test is on record (status)" bash -c "python3 -B '$TOOL' restore-test >/dev/null 2>&1; python3 -B '$TOOL' status"

echo "== rebuild into a fresh n8n that has already run (the real disaster path)"
pm pod create --name "$REC" --network none >/dev/null
start_pg "$REC" drill-rec-pg
N8N_ENCRYPTION_KEY="$KEY" pm run -d --pod "$REC" --name drill-rec-n8n "${n8n_env[@]}" -e N8N_ENCRYPTION_KEY "$N8N_IMAGE" >/dev/null
healthy() { for _ in $(seq 120); do pm exec drill-rec-n8n wget -qO- http://127.0.0.1:5678/healthz 2>/dev/null | grep -q ok && return 0; sleep 1; done; return 1; }
expect_ok "a brand new n8n starts and creates its own schema" healthy
pm stop -t 10 drill-rec-n8n >/dev/null
expect_ok "stop n8n, empty the database" bash -c "${P[*]} exec drill-rec-pg dropdb -U n8n --force n8n 2>/dev/null && ${P[*]} exec drill-rec-pg createdb -U n8n n8n 2>/dev/null"
expect_ok "restore the dump into it" bash -c "${P[*]} exec -i drill-rec-pg pg_restore -U n8n -d n8n --no-owner --exit-on-error 2>/dev/null <'$DUMP'"
pm start drill-rec-n8n >/dev/null
expect_ok "n8n starts on the restored database with the old key" healthy
expect_ok "no encryption key complaint in n8n's log" bash -c "! ${P[*]} logs drill-rec-n8n 2>&1 | grep -qi 'mismatch\|could not be decrypted'"
expect_ok "workflows are there" bash -c "${P[*]} exec drill-rec-pg psql -U n8n -d n8n -At -c 'select count(*) from workflow_entity' 2>/dev/null | grep -qx $(ls "$APC"/n8n-workflows/*.json | wc -l)"
expect_ok "credentials decrypt in the running instance" bash -c "${P[*]} exec drill-rec-n8n n8n export:credentials --all --decrypted --output=/tmp/c.json >/dev/null 2>&1 && ${P[*]} exec drill-rec-n8n sh -c 'grep -q DRILL-todoist /tmp/c.json'"

echo
if [[ $fails -eq 0 ]]; then echo "DRILL PASSED"; else echo "DRILL FAILED: $fails check(s)"; exit 1; fi
