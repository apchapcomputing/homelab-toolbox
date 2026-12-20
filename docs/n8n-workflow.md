# n8n workflow: Todoist to inbox

`apc-homelab/n8n-workflows/todoist-to-inbox.json` is the whole capture pipeline in n8n.
Import it once; credentials are created by hand in the n8n UI and never go in this repo.

## What it does

Every 5 minutes:

1. Reads open tasks in the **Input Ingestion** Todoist project (`6hv2jrpWj9QgvfR4`), following
   Todoist's `next_cursor` until the last page (200 per page, at most 50 pages).
2. Takes the URL from each task. Both `[title](url)` (iOS share sheet) and a bare URL work.
   Tasks labelled `failed`, `saved` or `capturing` are skipped.
3. For each task, one at a time, **claims** it: reads the task again, and if nobody else has it,
   adds the `capturing` label. A fetch can take an hour, so the next run starts while this one
   is still busy; the claim is what keeps the two from fetching the same task. The re-read matters
   because the list was taken at the start of the run and can be hours old by the time a task is reached.
4. Asks the fetcher (`http://127.0.0.1:8080/fetch`) for the note.
5. Writes it to `/inbox/<filename>.md` (the host's `/srv/inputs`), swaps `capturing` for `saved`
   and comments **"Saved to the vault inbox: ..."**. From here the capture counts as done.
6. Runs `brain-run` over SSH. That moves the note into `make/Input/Clippings` and has Claude fill
   the summary and tags. Then a second comment says either **"Summarized in Obsidian."** or
   **"Not summarized yet: ... The note is safe in the inbox"**, and the task is completed either way.

### Labels

| Label | Meaning | Who removes it |
|---|---|---|
| `capturing` | A run holds this task. | The run. A claim older than 6 hours (by the task's `updated_at`) is treated as left by a dead run and taken over. |
| `saved` | The note is in the inbox; only the summary report is left. Never fetched again. | Nothing. Todoist keeps it on the completed task. If a run died before completing, the task stays open with this label and its first comment. Complete it by hand. |
| `failed` | Gave up. The comment says why. | You, to retry. |

Your other labels are kept.

### Failures

The fetcher's answer decides what happens:

- **Temporary** (no answer, `408`, `409` already fetching that URL, `425`, `429`, `5xx`): wait and try
  again, up to 4 tries in all, with waits of about 30 s, 2 min and 8 min (each x4, +-20% jitter; a
  `Retry-After` header is honoured up to 15 min). The claim is held the whole time. After the last
  try the task gets `failed` and a comment that says how many attempts were made.
- **Permanent** (`400`, `422` refused, `200` without a note, other `4xx`): `failed` straight away.
  This is about that one link, so it is only a Todoist comment.
- **Writing to the inbox fails:** `failed`, with the reason. The fetched note is not kept, so retrying fetches again.
- **Summary fails:** the task is still completed. The note is saved and the hourly `brain-run.timer`
  retries the summary. The comment says so, so it does not look like a lost capture.

**Telling you.** The failures that mean an integration is down end the run with an n8n error, which the
`Alert on error` workflow below turns into one Telegram message: the fetcher not answering or out of
retries, the inbox write failing, the summary step failing, and the Todoist task list failing after its
3 tries. A bad link does not. The run stops at the first such failure, and the next poll (5 minutes
later) carries on with the remaining tasks, since the failed one is labelled and skipped.

Todoist's own calls (list, claim, comments, labels) retry 3 times, 5 s apart.
If a claim cannot be written, the task is left alone until the next run.

Task text is only ever used to pull out a URL. The fetcher refuses private addresses.

## Alert on error

`apc-homelab/n8n-workflows/alert-on-error.json` is one workflow with an Error Trigger. Any workflow that
names it as its error workflow sends one Telegram message when it fails:

> **Needs you:** Todoist to inbox failed at Get open tasks
> Request failed with status code 401: Unauthorized
> A token or password was probably refused. Check it under Credentials in n8n.
> https://&lt;your n8n&gt;/workflow/…/executions/…

It is throttled: the same workflow failing at the same node is reported once per 6 hours, so a 5-minute
schedule that breaks sends one message, not twelve. The quiet period starts only after Telegram confirms
the message; if Telegram refuses it, the alert workflow itself fails (visible in n8n's executions) and the
next failure tries again.

Nothing is exposed for this: n8n sends to Telegram, and nothing calls n8n.

Setup:

1. **Credential.** Credentials, Add, Telegram API, named `Telegram bot`. Use the devloop bot's token (the one
   in `/etc/devloop/telegram-token`) so alerts arrive in the same chat. Two programs sending with one bot
   is fine; only devloop reads its updates.
2. **Import** the JSON. Open **Send to Telegram**, pick the credential and replace
   `REPLACE_WITH_YOUR_TELEGRAM_CHAT_ID` with `devloop_telegram_chat_id` from `group_vars/all.yml`.
3. **Test.** Press Execute Workflow. It runs on a pinned sample failure and sends a real message that says
   "Test alert: nothing is wrong". If it arrives, delivery works. Pinned data is used only for manual runs.
4. **Point workflows at it.** Open `Todoist to inbox`, then Settings (the three dots, top right), **Error
   workflow**, choose `Alert on error`. Do the same for every future workflow. This is per workflow;
   n8n has no global setting for it.

The Error Trigger only fires for runs that started on their own (a schedule or a webhook). Executing a
workflow by hand in the editor shows the error on screen and sends nothing.

## One-time setup

1. **SSH key.** On the Dell, as `pipeline`: `ssh-keygen -t ed25519 -f ~/n8n_agent_key -N ""`.
   Put the `.pub` line in `n8n_ssh_pubkey` (group_vars) and run the playbook. Paste the private
   key into n8n, then delete the file.
2. **n8n credentials** (Credentials, Add):
   - *Header Auth* named `Todoist API token`: name `Authorization`, value `Bearer <token>`.
     Token from Todoist Settings, Integrations, Developer.
   - *SSH* (private key) named `brain-run on rhel10-dell`: host `host.containers.internal`,
     port 22, user `agent`, the private key.
3. **Import** the JSON (Workflows, Import from file), then open each node that shows a
   credential warning and pick the credentials above.
4. **Test.** Run it manually with one task in the project and watch the executions.
5. **Activate** the workflow.

## Backups and recovery

The files in `apc-homelab/n8n-workflows/` are exports of the **live** instance, pulled with
`apc-homelab/scripts/n8n-pull-backup.sh` after a secrets scan, so Git shows what is really running.
Edits made in the n8n UI reach Git only through that pull; edits made to the files here reach n8n only
through an import. The database backup, the encryption key and the restore test are in
`apc-homelab/docs/n8n-recovery.md`.

## Known unknowns

Not run against a live n8n or the Todoist API yet. The node settings follow n8n 2.x and
Todoist API v1 (`api.todoist.com/api/v1`); if import or a call complains, check those first.
The Code nodes were run against stand-in data, which checks the decisions but not the n8n wiring.

Things to check on the first real run:

- **Alert throttling is stored in the alert workflow's static data**, which n8n saves for runs that start on
  their own. If you see the same alert every 5 minutes, it is not being saved.
- **`$('Failure').item`, `$('Summary result').item`** and the other paired-item lookups in the new nodes.

- **The claim is not atomic.** Todoist has no compare-and-set, so two runs that read the same task within
  the same second could both claim it. The re-read narrows that to a gap of a second or so, and the fetcher
  answers `409` to a second fetch of the same URL, which this workflow retries rather than treating as a
  failure. In the worst case a note is written twice (`brain-run` keeps both).
- **`updated_at` moves when the label is added.** The 6-hour takeover relies on it. If it does not,
  a dead run's `capturing` label is never reclaimed; remove it by hand.
- **Pagination** with `cursor`/`next_cursor` and the `limit` of 200.
- **`$('Node').item`** lookups in the Code nodes follow n8n's paired items through the retry loop.
  If a node reports "Can't get data for expression", that is the place to look.
