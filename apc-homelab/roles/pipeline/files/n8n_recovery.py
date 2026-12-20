#!/usr/bin/env python3
"""n8n-recovery: back up the n8n instance, and prove the backup restores.

Runs on the Dell as the pipeline user (installed as /usr/local/bin/n8n-recovery). Everything goes
through `podman exec`, so n8n and Postgres keep running and nothing here needs a password.

  backup         Dump the n8n Postgres database, and export the workflows as sanitized JSON.
                 The encryption key is never written. Only a short fingerprint of it is, so a
                 restore can tell it was given the wrong key before it tries anything.
  restore-test   Restore the newest dump into a throwaway Postgres (a pod with no network), decrypt
                 every credential with the key you give it, check the counts, and import the
                 exported workflows into an empty database. Never starts n8n itself, so no
                 schedule or webhook of the restored copy can run.
  status         Exit 0 only when there is a recent backup and a recent passing restore test.
  check DIR...   Secrets scan of workflow JSON files (also used by CI, and on the PC).

The key comes from, in order: --key-stdin, --key-file, or the Podman secret n8n_encryption_key.
To prove the copy in your password manager works, pipe that copy in with --key-stdin.

Settings (environment): N8N_BACKUP_DIR (/var/backups/n8n), N8N_BACKUP_KEEP (14), N8N_PODMAN
(podman), N8N_PG_CONTAINER (postgres), N8N_APP_CONTAINER (n8n), N8N_KEY_SECRET (n8n_encryption_key),
N8N_RESTORE_N8N_IMAGE / N8N_RESTORE_PG_IMAGE (default: what the running containers use).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

PODMAN = shlex.split(os.environ.get("N8N_PODMAN", "podman"))
PG = os.environ.get("N8N_PG_CONTAINER", "postgres")
APP = os.environ.get("N8N_APP_CONTAINER", "n8n")
KEY_SECRET = os.environ.get("N8N_KEY_SECRET", "n8n_encryption_key")
BACKUP_DIR = Path(os.environ.get("N8N_BACKUP_DIR", "/var/backups/n8n"))
KEEP = int(os.environ.get("N8N_BACKUP_KEEP", "14"))
DB_USER = DB_NAME = "n8n"
MIN_DUMP_BYTES = 2048
TEST_POD = "n8n-restore-test"
BACKUP_MAX_AGE_DAYS = 2
TEST_MAX_AGE_DAYS = 35


def log(msg: str) -> None:
    print(msg, flush=True)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Fail(Exception):
    """A step failed. The message says what to do about it."""


def run(cmd: list[str], *, input: bytes | None = None, env: dict | None = None, timeout: int = 600,
        check: bool = True, what: str = "") -> subprocess.CompletedProcess:
    full_env = {**os.environ, **(env or {})}
    try:
        p = subprocess.run(cmd, input=input, capture_output=True, env=full_env, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Fail(f"{what or cmd[0]}: timed out after {timeout}s") from None
    except FileNotFoundError:
        raise Fail(f"{cmd[0]}: not found") from None
    if check and p.returncode != 0:
        tail = (p.stderr or p.stdout or b"").decode(errors="replace").strip().splitlines()[-3:]
        raise Fail(f"{what or ' '.join(cmd[:3])}: exit {p.returncode}: {' | '.join(tail)[:400]}")
    return p


def podman(*args: str, **kw) -> subprocess.CompletedProcess:
    return run([*PODMAN, *args], **kw)


# ------------------------------------------------------------------ secrets scan and sanitizing

# What a literal secret looks like. Matched values are never printed, only where they were.
SECRET_PATTERNS = {
    "private-key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "bearer-token": re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
    "github-token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "api-key (sk-)": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "slack-token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "aws-key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "telegram-bot-token": re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\."),
    "password-in-url": re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
    "hex-token (40+)": re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{40,}(?![0-9A-Za-z])"),
}
SECRET_KEY_NAMES = re.compile(r"(password|passwd|secret|token|apikey|api_key|privatekey|private_key|"
                              r"authorization|bearer|credential)s?$", re.I)
SECRET_HEADERS = {"authorization", "proxy-authorization", "x-api-key", "api-key", "apikey", "x-auth-token",
                  "cookie", "x-access-token"}
SECRET_QUERY = {"api_key", "apikey", "key", "token", "access_token", "secret", "password"}
PLACEHOLDER = re.compile(r"replace|your[_ -]|<.*>|xxx|example|changeme|\bnone\b|^\*+$", re.I)
VOLATILE = ("staticData", "updatedAt", "createdAt", "versionId", "activeVersionId", "versionCounter",
            "triggerCount", "shared", "homeProject", "isArchived", "parentFolder", "scopes",
            "usedCredentials", "description_", "sharedWithProjects", "projectId")


def _is_expression(v: str) -> bool:
    return v.lstrip().startswith("=")


def _walk(node, path=""):
    """Every (path, key, value) for each leaf in a JSON document."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")
    else:
        yield path, path.rsplit(".", 1)[-1].split("[")[0], node


def scan(workflow: dict) -> tuple[list[str], list[str]]:
    """(findings, warnings) for one workflow. A finding means do not commit this file."""
    findings, warnings = [], []
    if workflow.get("staticData"):
        findings.append("staticData: runtime state does not belong in Git")
    for i, node in enumerate(workflow.get("nodes") or []):
        name = node.get("name", f"node{i}")
        for ctype, ref in (node.get("credentials") or {}).items():
            extra = sorted(set(ref) - {"id", "name"}) if isinstance(ref, dict) else ["(not a reference)"]
            if extra:
                findings.append(f"nodes[{name}].credentials.{ctype}: holds {', '.join(extra)}; "
                                f"a credential must be only an id and a name")
        if "webhook" in str(node.get("type", "")).lower() and (node.get("parameters") or {}).get("path"):
            if not (node.get("parameters") or {}).get("authentication", "none") != "none":
                warnings.append(f"nodes[{name}]: webhook with no authentication; its path is the only secret")
        params = node.get("parameters") or {}
        # headers and query strings given as name/value pairs
        for group, wanted in (("headerParameters", SECRET_HEADERS), ("queryParameters", SECRET_QUERY),
                              ("bodyParameters", SECRET_QUERY)):
            for j, pair in enumerate(((params.get(group) or {}).get("parameters")) or []):
                n, v = str(pair.get("name", "")).lower(), pair.get("value")
                if n in wanted and isinstance(v, str) and len(v) >= 8 and not _is_expression(v) \
                        and not PLACEHOLDER.search(v):
                    findings.append(f"nodes[{name}].parameters.{group}[{j}]: literal value for '{n}'")
    for path, key, value in _walk(workflow):
        if not isinstance(value, str) or not value:
            continue
        for rule, rx in SECRET_PATTERNS.items():
            if rx.search(value):
                findings.append(f"{path}: looks like a {rule} ({len(value)} characters)")
        if SECRET_KEY_NAMES.search(key) and len(value) >= 8 and not _is_expression(value) \
                and not PLACEHOLDER.search(value) and "\n" not in value and " " not in value.strip():
            findings.append(f"{path}: literal value in a field named '{key}'")
    return sorted(set(findings)), warnings


def normalize(workflow: dict) -> dict:
    """The same workflow without anything that changes by itself or that belongs to this machine."""
    out = {k: v for k, v in workflow.items() if k not in VOLATILE}
    meta = dict(out.get("meta") or {})
    meta.pop("instanceId", None)
    if meta:
        out["meta"] = meta
    else:
        out.pop("meta", None)
    if isinstance(out.get("tags"), list):
        out["tags"] = [{"id": t.get("id"), "name": t.get("name")} if isinstance(t, dict) else t
                       for t in out["tags"]]
    return out


def dumps(workflow: dict) -> str:
    return json.dumps(workflow, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workflow"


def file_names(workflows: list[dict]) -> dict[str, dict]:
    """A stable file name per workflow: its slug, plus the id when two share a name."""
    counts: dict[str, int] = {}
    for w in workflows:
        counts[slug(w.get("name", ""))] = counts.get(slug(w.get("name", "")), 0) + 1
    out = {}
    for w in workflows:
        s = slug(w.get("name", ""))
        out[f"{s}-{w.get('id')}.json" if counts[s] > 1 else f"{s}.json"] = w
    return out


def load_workflows(text: str) -> list[dict]:
    data = json.loads(text)
    items = data if isinstance(data, list) else [data]
    if not all(isinstance(w, dict) and "nodes" in w for w in items):
        raise Fail("not an n8n workflow export")
    return items


def cmd_check(args) -> int:
    bad = 0
    files = []
    for d in args.paths:
        p = Path(d)
        files += sorted(p.glob("*.json")) if p.is_dir() else [p]
    if not files:
        print("check: no workflow files found")
        return 1
    for f in files:
        try:
            workflows = load_workflows(f.read_text())
        except (OSError, ValueError, Fail) as e:
            print(f"{f}: cannot read as a workflow export: {e}")
            bad += 1
            continue
        for w in workflows:
            findings, warnings = scan(w)
            for m in findings:
                print(f"{f}: {m}")
            for m in warnings:
                print(f"{f}: warning: {m}")
            bad += bool(findings)
    print(f"check: {len(files)} file(s), {bad} with findings")
    return 1 if bad else 0


# ------------------------------------------------------------------ the instance

def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.strip().encode()).hexdigest()[:16]


def read_key(source: str, path: str | None) -> tuple[str, str]:
    """(key, where it came from). Never printed, never written."""
    if source == "stdin":
        key = sys.stdin.readline().strip()
        where = "stdin (the copy you piped in)"
    elif source == "file":
        key = Path(path).read_text().strip()
        where = f"file {path}"
    else:
        out = podman("secret", "inspect", "--showsecret", KEY_SECRET, what=f"read secret {KEY_SECRET}")
        key = json.loads(out.stdout)[0]["SecretData"].strip()
        where = f"Podman secret {KEY_SECRET} on this machine"
    if len(key) < 16:
        raise Fail("the encryption key is empty or too short to be real")
    return key, where


def sql(container: str, query: str) -> list[str]:
    out = podman("exec", container, "psql", "-U", DB_USER, "-d", DB_NAME, "-At", "-F", ",", "-c", query,
                 what="psql")
    return out.stdout.decode().strip().split(",")


def counts(container: str, db: str = DB_NAME) -> tuple[int, int]:
    out = podman("exec", container, "psql", "-U", DB_USER, "-d", db, "-At", "-F", ",", "-c",
                 "SELECT (SELECT count(*) FROM workflow_entity), (SELECT count(*) FROM credentials_entity)",
                 what="counting workflows and credentials").stdout.decode().strip().split(",")
    return int(out[0]), int(out[1])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def image_of(container: str) -> str:
    return podman("inspect", container, "--format", "{{.ImageName}}", what=f"inspect {container}") \
        .stdout.decode().strip()


def dumps_in(db_dir: Path) -> list[Path]:
    return sorted(db_dir.glob("n8n-*.dump"))


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.chmod(tmp, 0o640)
    tmp.replace(path)


def make_dump(db_dir: Path) -> tuple[Path, int, int]:
    """pg_dump into a file, prove pg_restore can read it, and return it with the counts it holds."""
    for attempt in (1, 2):
        before = counts(PG)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        final, part = db_dir / f"n8n-{stamp}.dump", db_dir / f"n8n-{stamp}.dump.partial"
        with open(part, "wb") as f:
            p = subprocess.run([*PODMAN, "exec", PG, "pg_dump", "-U", DB_USER, "-d", DB_NAME, "-Fc", "--no-owner"],
                               stdout=f, stderr=subprocess.PIPE, timeout=1800)
        if p.returncode != 0:
            part.unlink(missing_ok=True)
            raise Fail(f"pg_dump: exit {p.returncode}: {p.stderr.decode(errors='replace').strip()[-300:]}")
        if part.stat().st_size < MIN_DUMP_BYTES:
            part.unlink(missing_ok=True)
            raise Fail(f"pg_dump wrote only {part.stat().st_size} bytes; refusing to keep it")
        toc = podman("exec", "-i", PG, "pg_restore", "--list", input=part.read_bytes(),
                     what="pg_restore --list on the new dump").stdout.decode()
        if "TABLE DATA public workflow_entity" not in toc:
            part.unlink(missing_ok=True)
            raise Fail("the dump does not contain n8n's workflow table; refusing to keep it")
        after = counts(PG)
        if before == after or attempt == 2:
            part.replace(final)
            os.chmod(final, 0o640)
            return final, *(before if before == after else (-1, -1))
        part.unlink(missing_ok=True)
        log("backup: n8n changed while the dump ran; dumping again")
    raise Fail("unreachable")


def export_workflows(dest: Path) -> int:
    """n8n's own export, sanitized and scanned. Replaces dest only when the scan is clean."""
    work = "/tmp/n8n-recovery-export"
    podman("exec", APP, "sh", "-c", f"rm -rf {work} && mkdir -p {work}", what="prepare export dir")
    try:
        podman("exec", APP, "n8n", "export:workflow", "--all", f"--output={work}/all.json",
               what="n8n export:workflow", timeout=300)
        raw = podman("exec", APP, "cat", f"{work}/all.json", what="read the export").stdout.decode()
    finally:
        podman("exec", APP, "rm", "-rf", work, check=False)
    workflows = [normalize(w) for w in load_workflows(raw)]
    problems = []
    for w in workflows:
        findings, _ = scan(w)
        problems += [f"{w.get('name')}: {m}" for m in findings]
    if problems:
        raise Fail("a workflow holds something that looks like a secret, so no export was published. "
                   "Move it into an n8n credential:\n  " + "\n  ".join(problems))
    stage = dest.with_name(dest.name + ".new")
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    for name, w in file_names(workflows).items():
        (stage / name).write_text(dumps(w))
        os.chmod(stage / name, 0o640)
    os.chmod(stage, 0o750)
    old = dest.with_name(dest.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        dest.rename(old)
    stage.rename(dest)
    shutil.rmtree(old, ignore_errors=True)
    return len(workflows)


def prune(db_dir: Path) -> None:
    for old in dumps_in(db_dir)[:-KEEP] if KEEP > 0 else []:
        old.unlink(missing_ok=True)
        old.with_name(old.name + ".json").unlink(missing_ok=True)


def cmd_backup(args) -> int:
    db_dir, wf_dir = BACKUP_DIR / "db", BACKUP_DIR / "workflows"
    db_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o750)
    os.chmod(db_dir, 0o750)
    status = {"at": now_iso(), "ok": False}
    try:
        try:
            key, _ = read_key("secret", None)
            fp = key_fingerprint(key)
        except (Fail, KeyError, ValueError, IndexError):
            fp = None
            log("backup: warning: could not read the encryption key secret, so no key fingerprint was stored")
        dump, wfs, creds = make_dump(db_dir)
        write_json(dump.with_name(dump.name + ".json"), {
            "created": now_iso(), "dump": dump.name, "sha256": sha256_file(dump), "size": dump.stat().st_size,
            "workflows": wfs if wfs >= 0 else None, "credentials": creds if creds >= 0 else None,
            "key_fingerprint": fp, "n8n_image": image_of(APP), "postgres_image": image_of(PG)})
        prune(db_dir)
        log(f"backup: {dump.name} ({dump.stat().st_size} bytes, {wfs} workflows, {creds} credentials)")
        status.update(ok=True, dump=dump.name)
        write_json(BACKUP_DIR / "last-backup.json", status)
        n = export_workflows(wf_dir)
        log(f"backup: {n} workflow export(s) in {wf_dir}")
        return 0
    except Fail as e:
        status["error"] = str(e)
        if status.get("dump"):          # the dump is good; only the export failed
            status["export_error"] = status.pop("error")
        write_json(BACKUP_DIR / "last-backup.json", status)
        log(f"backup: FAILED: {e}")
        return 1


# ------------------------------------------------------------------ restore test

def check_credentials(decrypted: str, expected: int | None) -> tuple[int, list[str]]:
    """Every credential decrypted (it has a data object with something in it). Values are not shown."""
    items = json.loads(decrypted)
    if not isinstance(items, list):
        raise Fail("n8n export:credentials did not return a list")
    empty = [c.get("name", "?") for c in items if not isinstance(c.get("data"), dict) or not c["data"]]
    if empty:
        raise Fail(f"credentials without readable data: {', '.join(empty)}")
    if expected is not None and len(items) != expected:
        raise Fail(f"the restored database has {len(items)} credentials; the backup recorded {expected}")
    return len(items), sorted({c.get("type", "?") for c in items})


def cmd_restore_test(args) -> int:
    result = {"at": now_iso(), "ok": False, "steps": []}

    def step(msg: str) -> None:
        result["steps"].append(msg)
        log(f"restore-test: {msg}")

    pod = f"{TEST_POD}-{os.getpid()}"
    try:
        db_dir = BACKUP_DIR / "db"
        dump = Path(args.dump) if args.dump else (dumps_in(db_dir)[-1:] or [None])[0]
        if not dump or not dump.is_file():
            raise Fail(f"no dump to test in {db_dir}. Run n8n-recovery backup first.")
        meta_path = dump.with_name(dump.name + ".json")
        meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
        result["dump"] = dump.name
        if not meta.get("sha256"):
            raise Fail(f"{meta_path.name} is missing, so the dump cannot be checked for damage")
        if sha256_file(dump) != meta["sha256"]:
            raise Fail(f"{dump.name} does not match the checksum recorded when it was made: it is damaged")
        step(f"{dump.name} matches its checksum")

        source = "stdin" if args.key_stdin else "file" if args.key_file else "secret"
        key, where = read_key(source, args.key_file)
        fp = key_fingerprint(key)
        result.update(key_source=where, key_fingerprint=fp)
        if meta.get("key_fingerprint") and meta["key_fingerprint"] != fp:
            raise Fail(f"this is not the encryption key the backup was made under (yours {fp}, "
                       f"the backup's {meta['key_fingerprint']}). Find the right one; do not make a new one.")
        step(f"encryption key from {where}, fingerprint {fp}")

        n8n_image = os.environ.get("N8N_RESTORE_N8N_IMAGE") or meta.get("n8n_image") or image_of(APP)
        pg_image = os.environ.get("N8N_RESTORE_PG_IMAGE") or meta.get("postgres_image") or image_of(PG)
        result.update(n8n_image=n8n_image, postgres_image=pg_image)

        # Leftovers of an earlier run that was killed.
        for old in podman("pod", "ls", "--format", "{{.Name}}", check=False).stdout.decode().split():
            if old.startswith(TEST_POD + "-"):
                podman("pod", "rm", "-f", "-t", "0", old, check=False)

        pw = secrets.token_hex(16)
        podman("pod", "create", "--name", pod, "--network", "none", what="create the test pod")
        podman("run", "-d", "--pod", pod, "--name", f"{pod}-pg", "--tmpfs", "/var/lib/postgresql/data:rw,mode=0755",
               "-e", f"POSTGRES_USER={DB_USER}", "-e", f"POSTGRES_DB={DB_NAME}", "-e", "POSTGRES_PASSWORD",
               pg_image, what="start the throwaway Postgres", env={"POSTGRES_PASSWORD": pw})
        pg = f"{pod}-pg"
        for _ in range(90):
            if podman("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", DB_USER, "-d", DB_NAME, check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise Fail("the throwaway Postgres did not become ready")
        step("throwaway Postgres is up (its own pod, no network)")

        podman("exec", "-i", pg, "pg_restore", "-U", DB_USER, "-d", DB_NAME, "--no-owner", "--exit-on-error",
               input=dump.read_bytes(), what="pg_restore", timeout=1800)
        wfs, creds = counts(pg)
        step(f"database restored: {wfs} workflows, {creds} credentials")
        if meta.get("workflows") is not None and (wfs, creds) != (meta["workflows"], meta["credentials"]):
            raise Fail(f"restored {wfs} workflows and {creds} credentials; the backup recorded "
                       f"{meta['workflows']} and {meta['credentials']}")
        if wfs == 0:
            raise Fail("the restored database holds no workflows")
        if int(sql(pg, "SELECT count(*) FROM migrations")[0]) == 0:
            raise Fail("the restored database has no migration history, so it is not a complete n8n database")

        # An n8n CLI container next to it. It reads the key from its environment, never from a command line.
        cli = f"{pod}-cli"
        podman("run", "-d", "--pod", pod, "--name", cli, "--entrypoint", "sleep",
               "-e", "DB_TYPE=postgresdb", "-e", "DB_POSTGRESDB_HOST=127.0.0.1", "-e", f"DB_POSTGRESDB_USER={DB_USER}",
               "-e", f"DB_POSTGRESDB_DATABASE={DB_NAME}", "-e", "DB_POSTGRESDB_PASSWORD", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
               "-e", "N8N_ENCRYPTION_KEY", n8n_image, "infinity", what="start the n8n CLI container",
               env={"DB_POSTGRESDB_PASSWORD": pw, "N8N_ENCRYPTION_KEY": key})

        def n8n(*a: str, key_env: str | None = None, check: bool = True, database: str | None = None):
            envs = []
            if key_env is not None:
                envs += ["-e", "N8N_ENCRYPTION_KEY"]
            if database:
                envs += ["-e", f"DB_POSTGRESDB_DATABASE={database}"]
            return podman("exec", *envs, cli, "n8n", *a, check=check, what=f"n8n {a[0]}", timeout=600,
                          env={"N8N_ENCRYPTION_KEY": key_env} if key_env is not None else None)

        if creds:
            n8n("export:credentials", "--all", "--decrypted", "--output=/tmp/creds.json")
            plain = podman("exec", cli, "cat", "/tmp/creds.json", what="read decrypted credentials").stdout.decode()
            podman("exec", cli, "rm", "-f", "/tmp/creds.json", check=False)
            n, types = check_credentials(plain, meta.get("credentials"))
            del plain
            step(f"all {n} credentials decrypt with that key ({', '.join(types)})")
            # The test must be able to fail: the same export with a different key has to be refused.
            wrong = hashlib.sha256(key.encode()).hexdigest()
            bad = n8n("export:credentials", "--all", "--decrypted", "--output=/tmp/never.json",
                      key_env=wrong, check=False)
            leaked = podman("exec", cli, "test", "-s", "/tmp/never.json", check=False).returncode == 0
            if bad.returncode == 0 and leaked:
                raise Fail("a wrong key also decrypted the credentials, so this test proves nothing. "
                           "Check the n8n version before trusting it.")
            step("a wrong key is refused, so the check above is real")
        elif not args.allow_no_credentials:
            raise Fail("the instance holds no credentials, so the key cannot be tested. Add the real "
                       "credentials first, or pass --allow-no-credentials for a first dry run.")
        else:
            step("no credentials stored; the key was not exercised")

        n8n("export:workflow", "--all", "--output=/tmp/wf.json")
        raw = podman("exec", cli, "cat", "/tmp/wf.json", what="read workflows").stdout.decode()
        exported = load_workflows(raw)
        if len(exported) != wfs:
            raise Fail(f"export lists {len(exported)} workflows; the database has {wfs}")
        problems = [f"{w.get('name')}: {m}" for w in exported for m in scan(normalize(w))[0]]
        if problems:
            raise Fail("workflows in the restored database hold secret-looking values:\n  " + "\n  ".join(problems))
        step(f"{len(exported)} workflows export cleanly with no secret-looking values")

        # The Git side: the exported files must import into an empty n8n. This is the fallback
        # if only the exports survive.
        exports = BACKUP_DIR / "workflows"
        if exports.is_dir() and list(exports.glob("*.json")):
            podman("exec", pg, "createdb", "-U", DB_USER, "n8n_import", what="create an empty database")
            podman("cp", str(exports), f"{cli}:/tmp/exports", what="copy the exports in")
            imp = n8n("import:workflow", "--separate", "--input=/tmp/exports", database="n8n_import", check=False)
            if imp.returncode != 0:
                raise Fail("the exported workflow files do not import into an empty n8n: "
                           + imp.stderr.decode(errors="replace").strip()[-300:])
            got = counts(pg, "n8n_import")[0]
            want = len(list(exports.glob("*.json")))
            if got != want:
                raise Fail(f"imported {got} of {want} exported workflow files into an empty n8n")
            step(f"the {want} exported workflow files import into an empty n8n")
        else:
            step("no workflow exports found; the Git side was not tested")

        result["ok"] = True
        result.update(workflows=wfs, credentials=creds)
        return 0
    except Fail as e:
        result["error"] = str(e)
        log(f"restore-test: FAILED: {e}")
        return 1
    finally:
        podman("pod", "rm", "-f", "-t", "0", pod, check=False)
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            write_json(BACKUP_DIR / "restore-test.json", result)
        except OSError as e:
            log(f"restore-test: could not write the result file: {e}")
        if result["ok"]:
            log(f"restore-test: PASSED. Key fingerprint {result.get('key_fingerprint')}: write it next to "
                f"the key in your password manager.")


def cmd_status(args) -> int:
    def read(name: str) -> dict:
        try:
            return json.loads((BACKUP_DIR / name).read_text())
        except (OSError, ValueError):
            return {}

    def age_days(iso: str | None) -> float | None:
        try:
            return (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(iso)).total_seconds() / 86400
        except (TypeError, ValueError):
            return None

    b, t = read("last-backup.json"), read("restore-test.json")
    problems = []
    ba, ta = age_days(b.get("at")), age_days(t.get("at"))
    if not b:
        problems.append("no backup has run")
    elif not b.get("ok"):
        problems.append(f"the last backup failed: {b.get('error') or b.get('export_error')}")
    elif ba is None or ba > BACKUP_MAX_AGE_DAYS:
        problems.append(f"the last good backup is {ba:.1f} days old" if ba is not None else "backup time unknown")
    if not t:
        problems.append("the restore has never been tested")
    elif not t.get("ok"):
        problems.append(f"the last restore test failed: {t.get('error')}")
    elif ta is None or ta > TEST_MAX_AGE_DAYS:
        problems.append(f"the last passing restore test is {ta:.0f} days old" if ta is not None else "test time unknown")
    print(f"backup:       {b.get('at', 'never')} {'ok' if b.get('ok') else 'NOT ok'} {b.get('dump', '')}")
    print(f"restore test: {t.get('at', 'never')} {'ok' if t.get('ok') else 'NOT ok'} "
          f"({t.get('workflows', '?')} workflows, {t.get('credentials', '?')} credentials, key {t.get('key_fingerprint', '?')})")
    for p in problems:
        print(f"PROBLEM: {p}")
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="n8n-recovery", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup", help="dump the database and export the workflows")
    rt = sub.add_parser("restore-test", help="restore the newest dump into a throwaway database and check it")
    rt.add_argument("--dump", help="a dump to test instead of the newest")
    k = rt.add_mutually_exclusive_group()
    k.add_argument("--key-stdin", action="store_true", help="read the key from one line on stdin")
    k.add_argument("--key-file", help="read the key from a file")
    rt.add_argument("--allow-no-credentials", action="store_true")
    sub.add_parser("status", help="exit 0 only if a recent backup and a recent passing restore test exist")
    ck = sub.add_parser("check", help="scan workflow JSON files for secrets")
    ck.add_argument("paths", nargs="+")
    args = ap.parse_args()
    return {"backup": cmd_backup, "restore-test": cmd_restore_test, "status": cmd_status,
            "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
