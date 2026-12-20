# brain-run jobs

n8n reaches the Dell through one SSH key. That key is locked to `/usr/local/bin/brain-run`, a dispatcher. A request is a job name and, for some jobs, one argument:

```
ssh agent@<dell> process
ssh agent@<dell> vault-review
```

The dispatcher runs `/usr/local/bin/brain-run.d/<job>` and nothing else. That folder is owned by root, so only scripts that Ansible installs can run. The request must match `^[a-z][a-z-]*( [A-Za-z0-9_-]{1,64})?$`. The one exception is the `cd / ; ` that n8n's SSH node puts in front of every command (its working directory is `/`): the dispatcher drops exactly that and refuses any other directory. A refusal prints what it received, escaped, so you can read it in n8n or Telegram. Spaces, quotes, newlines, dots, slashes and semicolons are refused before anything runs, and the request never reaches a shell.

| Job | What it does | Writes |
|---|---|---|
| `process` | Moves notes from `/srv/inputs` into `make/Input/Clippings`, then runs Claude Code on clippings with an empty summary. Also run hourly by `brain-run.timer`. | Clippings, through Claude (policy in `/etc/brain/claude-headless.json`) |
| `vault-review` | Weekly review of the `make` vault, below. | Nothing in the vault (read-only; it remembers past picks in `~/.cache`) |
| `newsletters` | Handles emails n8n saved from Gmail, see "Newsletters" below. | One file per listed newsletter in `make/Input/` (appends only), `Input/Newsletters.md` (created once), and clippings in the inbox |

## Vault review

n8n runs it every Friday at 08:00 (`n8n-workflows/vault-review-weekly.json`) and sends what it prints to Telegram.

1. A script reads every note and builds the link graph from `[[wikilinks]]` (with aliases, headings, blocks and embeds) and relative `[text](Note.md)` links. Links inside code do not count. A link to a note that does not exist does not count either.
2. It picks one note from `vault_review_folders` (`Resources` and `To Organize`). Notes that look like tool files are never picked: anything matching `vault_review_pick_skip` (by default `SKILL.md`, `CLAUDE.md`, `AGENTS.md`, `README.md`, files starting with `_`, and anything under a `skills` or `Templates…` folder). If nothing is left to pick, the job stops and the Telegram message says so; it does not pick from another folder. Among the rest the pick is random but weighted:
   - a note with no incoming and no outgoing links is 4 times as likely;
   - a note added in the last 30 days is 2 times as likely (the date is the git commit that added it, because Obsidian Sync resets file dates; a note not committed yet uses its file date);
   - a note an earlier review already picked is left out until every note has been picked once, then the history starts again.

   The pick is seeded by the ISO week, and the last pick is remembered, so running it twice in one week gives the same note. The history is a small file at `~agent/.cache/brain-run-vault-review.json`, outside the vault. Delete it to start the rotation over.
3. It builds a shortlist of up to 30 notes that share tags or words with that note, leaving out notes it already links to or from. Claude runs with **no tools** and gets only the chosen note and that shortlist. It answers with up to 5 links and a reason each. Any path that is not on the shortlist is dropped. If Claude fails or answers badly, the digest falls back to the top 3 keyword matches and says so.
4. It prints a short plain-text digest: the note of the week and the suggested links with a reason each. n8n sends that to Telegram. It does not list unlinked notes.

The job is read-only: it writes nothing to the vault (only the pick history above, in the agent's home), and Claude has no tools. Notes in the chosen folders are sent to Claude, as `process` already does for clippings.

Settings are in `group_vars/all.yml`: `vault_review_folders`; `vault_review_pick_skip` (comma-separated patterns; one without `/` is matched against the file name, one with `/` against the whole path, `*` matches anything, case is ignored); and `vault_review_exclude` (top-level folders to leave out entirely, so they are never picked or suggested, for example `Templates`). A skipped tool file can still be suggested as a link target.

Exit codes: 0 done, 2 bad arguments, 3 no note to pick from in the folders, 75 another review is running. The n8n workflow sends a message for every outcome.

### Set it up

1. 💻 On your PC, in this repo's `apc-homelab` folder, with the branch checked out: apply the role.

   ```
   ansible-playbook site.yml -e @local.yml --tags agent --ask-become-pass
   ```

2. 🖥️ On the Dell, as `agent` (type `agent` in your `apc` shell): try each job by hand, the way the dispatcher does.

   ```
   SSH_ORIGINAL_COMMAND=process /usr/local/bin/brain-run
   SSH_ORIGINAL_COMMAND=vault-review /usr/local/bin/brain-run
   ```

   The second one prints the digest. If it says `keyword match only`, Claude did not give a usable answer: the line before it on stderr says why.

3. 💻 In n8n (in your browser): Workflows, Import from file, `apc-homelab/n8n-workflows/vault-review-weekly.json`. Pick the `brain-run on rhel10-dell` SSH credential on the SSH node, add the Telegram credential and your chat id on the last node, press Execute Workflow once, then activate it.

### Not checked yet

The tests (`python3 -m unittest discover -s apc-homelab/roles/agent/tests`) use a stand-in for `claude` and plain-text substitution instead of Jinja. These have not run on the Dell:

- Whether `claude -p --tools ""` with `--restricted` accepts an empty tool list. If it does not, you get the keyword-match fallback, not a failure.
- Whether `agent` may read and delete the `mail-*.txt` files n8n writes into `/srv/inputs` (it already moves `.md` files out of there, so it should).
- Whether Obsidian Sync picks up changes the job makes to `Input/<name>.md` as it does for `process` edits.
- Whether Claude's ideas fit you. The first runs show how well "What I care about" is written.
- Whether SELinux lets the agent run scripts from `/usr/local/bin/brain-run.d` (it should: the folder gets the same label as `brain-run`).

## Newsletters

Label an email "Input Ingestion" in Gmail and the n8n workflow "Gmail label to inbox" (`n8n-workflows/gmail-label-to-inbox.json`, every 8 hours) picks it up:

1. n8n fetches the full email (up to 20 per run, read or unread), writes it to the inbox as `mail-<id>.txt` and removes the label. The file is the queue: if anything later fails, it stays there and the next run retries it.
2. n8n runs `brain-run newsletters`. For each file the job looks at the sender in `Input/Newsletters.md`:
   - **Listed under Sources:** Claude (no tools) reads the email and keeps up to 5 ideas that fit "What I care about". They are appended to one file for that newsletter, `Input/<file name>.md`, inside a `> [!danger] Generated` callout with a link back to the email. The same email is never added twice. If nothing fits, nothing is written.
   - **Not listed:** the email becomes a clipping in the inbox, as before.
3. n8n runs `process`, which files the clippings.

Tracking links and unsubscribe lines are removed before Claude sees an email: query strings are cut from every link, because tokens and tracking live there.

### Add a newsletter

Edit `Input/Newsletters.md` in Obsidian. The job creates it the first time it runs, with Ideabrowser as the first source. No Ansible run is needed.

```
## What I care about
A few lines: your projects, interests, what makes an idea worth keeping. Used for every newsletter.

## Sources
- notifications@mail.ideabrowser.com | Ideabrowser | Business ideas I could build, and what makes them timely
- @example.com | Example Weekly | Tips about writing
```

Each line is `sender | file name | what to look for`. The sender is an address, or a domain such as `@example.com` (an exact address wins over a domain). The file name becomes `Input/<file name>.md`; letters, digits, spaces, `.`, `_`, `(`, `)` and `-` only. A line that does not fit is ignored and the reason is logged. Then label that newsletter's emails "Input Ingestion" in Gmail (a Gmail filter on the sender does it automatically).

The job only appends to files it created (they start with a `newsletter:` property). If `Input/<file name>.md` already exists as one of your own notes, the job refuses to touch it and leaves the email queued, so pick another name. Claude never chooses a path: it only returns titles and reasons, and the file name comes from the sources list.

Exit codes: 0 done, 1 some email could not be handled (it stays for the next run), 2 bad arguments, 75 another run is still going.

## Add a job

1. Write `roles/agent/templates/brain-run-jobs/<name>.sh.j2`. Use lowercase letters and dashes in the name. Check `$#` at the top if the job takes no argument, and take its own lock.
2. Add `<name>` to `brain_run_jobs` in `group_vars/all.yml`.
3. 💻 On your PC, apply the role again (the command in "Set it up", step 1). Ansible also removes scripts for jobs you take off the list.
4. Prefer jobs that print text and let n8n do the writing. A job that writes into the vault should write to one folder and say so in the table above.
