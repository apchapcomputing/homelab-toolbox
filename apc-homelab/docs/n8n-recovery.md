# n8n recovery: backups, the key, and the restore test

The n8n instance holds the capture workflow, the Todoist and SSH credentials, and (later) approvals.
This page says what is backed up, where each piece lives, and how to prove a restore works **before**
capture or approvals depend on it.

Every command block below is labelled with the machine it runs on. Never paste a block meant for one
machine into the other.

## The rule

Do not switch capture on, and do not let approvals depend on this instance, until this is true:

🖥️ On the Dell

```bash
sudo machinectl shell pipeline@
n8n-recovery status
exit
```

`status` exits 0 only when there is a database backup less than 2 days old **and** a passing restore
test less than 35 days old. Ansible runs the same check at the end of the `pipeline` role and prints a
warning ("n8n recovery is NOT proven yet") while it fails.

## What is kept, and where

| Piece | Where | In Git? | Why |
|---|---|---|---|
| Workflows (sanitized JSON) | `n8n-workflows/` in this repo, pulled from the live instance | **Yes** | Reviewable history of what runs. Credentials appear only as `{id, name}`; a secrets scan blocks anything else. |
| Database dump (`pg_dump -Fc`) | Dell: `/var/backups/n8n/db/`, 14 newest kept. A copy on your PC outside the repo. | **Never** | It holds credentials (encrypted), execution data and the users table. |
| Encryption key | Podman secret `n8n_encryption_key` on the Dell, and your password manager | **Never** | Without it the credentials in the dump cannot be read. |
| Key fingerprint | Beside every dump (`.dump.json`) and printed by a passing restore test | n/a | The first 16 hex characters of the key's SHA-256. It identifies a key; it cannot recover one. Store it beside the key in the password manager. |

The key is kept **separately** from the dump on purpose: a stolen backup alone is useless, and a
lost Dell alone does not lose the credentials. Neither the backup job, the pull script, nor the
restore test ever writes the key to disk, to a log, or to a command line. The restore test hands it
to the throwaway containers through the environment of the `podman` process.

## What runs by itself

User units of the `pipeline` user, installed by Ansible (`--tags pipeline`):

| Timer | When | What |
|---|---|---|
| `n8n-backup.timer` | daily 03:30 (`n8n_backup_at`) | `n8n-recovery backup` |
| `n8n-restore-test.timer` | Sunday 04:30 (`n8n_restore_test_at`) | `n8n-recovery restore-test` |

`backup` dumps the database, checks the dump can be read (`pg_restore --list`), compares workflow and
credential counts before and after, writes a checksum sidecar, prunes old dumps, then exports the
workflows, strips volatile fields, scans them for secrets, and only then publishes them to
`/var/backups/n8n/workflows/`.

`restore-test` restores the newest dump into a **throwaway pod with no network** (Postgres on tmpfs
plus an n8n container that is only used for its CLI), then checks:

1. the dump's checksum;
2. the key's fingerprint against the one recorded at backup time;
3. the restore itself (`pg_restore --exit-on-error`) and the counts against the backup's;
4. that every credential **decrypts** with the key, and that a wrong key is refused (so the check can fail);
5. that the exported workflows match the count, pass the secrets scan, and import into an empty database.

It never starts the n8n server, so a restored schedule or webhook cannot fire. The pod is always removed.

🖥️ On the Dell

```bash
sudo machinectl shell pipeline@
systemctl --user list-timers 'n8n-*'
n8n-recovery backup                  # run one now (takes seconds)
n8n-recovery restore-test            # about a minute; prints PASS or the first thing that failed
n8n-recovery status
journalctl --user -u n8n-backup -u n8n-restore-test --no-pager -n 40
exit
```

## First time: make it pass

Do this once, after step 10 of `runbook.md` (credentials and workflows exist in n8n).

1. Run a backup and a restore test with the key from the Podman secret (block above). Expect `PASS`.
2. Prove the **password-manager copy** of the key, which is the one you will actually have after a
   disaster. Copy the key from the password manager, then:

   🖥️ On the Dell

   ```bash
   sudo machinectl shell pipeline@
   n8n-recovery restore-test --key-stdin     # paste the key, press Enter, then Ctrl-D
   exit
   ```

   A wrong or mistyped key stops at the fingerprint check, before anything is restored.
3. Store the fingerprint it prints beside the key in the password manager.
4. `n8n-recovery status` exits 0. Only now activate the capture workflow.

If the fresh instance has no credentials yet, `restore-test` refuses to pass (a restore that decrypts
nothing proves nothing). Add `--allow-no-credentials` only for a deliberate dry run.

## Pull the exports into Git, and a dump copy to the PC

The Dell never gets a key to your PC, so you pull.

💻 On your PC

```bash
cd ~/homelab-toolbox
apc-homelab/scripts/n8n-pull-backup.sh
git diff --stat apc-homelab/n8n-workflows
git diff apc-homelab/n8n-workflows        # read it
```

The script: prints the Dell's backup and restore-test status; pulls the workflow exports, runs the
secrets scan, and **only if it is clean** copies them into `apc-homelab/n8n-workflows/`; then pulls the
newest dump and its checksum into `~/homelab-backups/n8n/db` (mode 600; old ones are not pruned) and verifies it. It refuses a copy
folder inside the repo. Settings, if yours differ: `N8N_HOST`, `N8N_SSH_USER`, `N8N_BACKUP_DIR`,
`N8N_BACKUP_COPY`.

Commit the workflow changes yourself, only after reading the diff. The first pull will rewrite the
hand-authored files (n8n assigns ids, keys are sorted); that one diff is expected.

CI runs the same scan on `apc-homelab/n8n-workflows/` for every push, so a secret that gets past you
fails the build. If a real secret ever reached Git, rotate it first; deleting it from the file does
not remove it from history.

The PC copy of the dump is a second place to keep the data if the Dell's disk dies. Put it on an
encrypted disk. It is not a substitute for the key.

## Disaster: rebuild the instance

The dump, plus the key from the password manager, is everything. This is the same `pg_restore` the
weekly test runs, so it is not a new, untried path.

1. **Rebuild the host with Ansible, pipeline off.** `start_pipeline: false` in `group_vars/all.yml`.

   💻 On your PC

   ```bash
   cd ~/homelab-toolbox/apc-homelab
   ansible-playbook site.yml -e @local.yml --tags pipeline --ask-become-pass
   ```

2. **Put the dump on the Dell.**

   💻 On your PC

   ```bash
   scp ~/homelab-backups/n8n/db/n8n-<stamp>.dump ~/homelab-backups/n8n/db/n8n-<stamp>.dump.json apc@rhel10-dell:/tmp/
   ```

3. **Create the secrets.** The encryption key must be the **old** one, from the password manager.
   The Postgres password can be new, because the dump does not contain it.

   🖥️ On the Dell

   ```bash
   sudo machinectl shell pipeline@
   openssl rand -hex 32 | tr -d '\n' | podman secret create postgres_password -
   podman secret create n8n_encryption_key -      # paste the old key, press Ctrl-D
   ```

4. **Check the dump before using it**, with the same key. This verifies the checksum, the fingerprint
   and the decryption in a throwaway pod, without touching the real database.

   🖥️ On the Dell (still as `pipeline`)

   ```bash
   n8n-recovery restore-test --dump /tmp/n8n-<stamp>.dump
   ```

   Stop if it fails. A failure here is the reason to try the next-newest dump, not to go on.

5. **Start Postgres only, and restore into the empty database.** n8n must not have run yet. If it
   has, drop and recreate the `n8n` database first.

   🖥️ On the Dell (still as `pipeline`)

   ```bash
   systemctl --user start postgres
   podman exec postgres pg_isready -U n8n -d n8n
   podman exec -i postgres pg_restore -U n8n -d n8n --no-owner --exit-on-error < /tmp/n8n-<stamp>.dump
   ```

6. **Start n8n and look.**

   🖥️ On the Dell (still as `pipeline`)

   ```bash
   systemctl --user start n8n whisper fetcher
   curl -s http://127.0.0.1:5678/healthz
   exit
   ```

   Open n8n over Tailscale. Workflows and credentials should be there. Open one credential and press
   Test. Execute `Todoist to inbox` by hand once before leaving the schedule on.

7. Run `n8n-recovery backup`, then `n8n-recovery restore-test`, then `status`. Delete `/tmp/n8n-*.dump*`.

If only the **workflows** survive (no dump): import the files from Git (`n8n-workflows/`) in the n8n UI,
then create the credentials again by hand (runbook step 10). Credentials never come back from Git.

If the **key** is lost but the dump survives: the credentials in it cannot be decrypted, by anyone.
Restore the dump anyway for the workflows and users, then re-enter every credential by hand. This is
why the key goes in the password manager before anything else (runbook step 6).

## Alerts, and what cannot be alerted

The `Alert on error` workflow ([n8n-workflow.md](n8n-workflow.md)) reports failed integrations. It runs inside n8n,
so it cannot report that n8n itself is down, or that the backup timer did not run. Two cheap guards:

- Ansible prints the "NOT proven yet" warning on every run while `n8n-recovery status` fails.
- Run `apc-homelab/scripts/n8n-pull-backup.sh` from time to time. Its first lines show the time and
  result of the Dell's last backup and last restore test. It prints them; it does not fail on an old
  timestamp, so read the dates.

A systemd failure notification for the two units is a reasonable next step; it is not built.

## When to repeat the drill

`apc-homelab/roles/pipeline/tests/e2e_restore.sh` builds its own throwaway n8n and Postgres (names
starting `drill-`, no network) and exercises backup, restore, a wrong key, damaged dumps, and a rebuild
into a fresh n8n that is then started on the restored data. It needs Podman and the pinned images, and
does not touch the real containers or secrets.

💻 On your PC (or any machine with Podman)

```bash
cd ~/homelab-toolbox
apc-homelab/roles/pipeline/tests/e2e_restore.sh
```

Run it before changing `n8n_version` or `postgres_image` in `group_vars/all.yml`, and after editing
`n8n_recovery.py`. The unit tests (`roles/pipeline/tests/test_n8n_recovery.py`) run in CI; this drill
does not, because it needs container images.

## Not verified

- The systemd units and Ansible tasks have been checked for syntax only. They have not yet run on the Dell.
- The drill ran against the pinned n8n and Postgres images, not against your real data.
- A restored n8n can still need its Todoist token to be valid, and its SSH credential to reach the
  Dell; the restore test proves the credentials decrypt, not that the services behind them accept them.
