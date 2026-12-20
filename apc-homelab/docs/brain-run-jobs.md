# brain-run jobs

n8n reaches the Dell through one SSH key. That key is locked to `/usr/local/bin/brain-run`, a dispatcher. A request is a job name and, for some jobs, one argument:

```
ssh agent@<dell> process
ssh agent@<dell> vault-review
```

The dispatcher runs `/usr/local/bin/brain-run.d/<job>` and nothing else. That folder is owned by root, so only scripts that Ansible installs can run. The request must match `^[a-z][a-z-]*( [A-Za-z0-9_-]{1,64})?$`. Spaces, quotes, newlines, dots, slashes and semicolons are refused before anything runs, and the request never reaches a shell.

| Job | What it does | Writes |
|---|---|---|
| `process` | Moves notes from `/srv/inputs` into `make/Input/Clippings`, then runs Claude Code on clippings with an empty summary. Also run hourly by `brain-run.timer`. | Clippings, through Claude (policy in `/etc/brain/claude-headless.json`) |
| `vault-review` | Weekly review of the `make` vault, below. | Only a report in `make/Reviews/` |

## Vault review

n8n runs it every Friday at 08:00 (`n8n-workflows/vault-review-weekly.json`) and sends what it prints to Telegram.

1. A script reads every note and builds the link graph from `[[wikilinks]]` (with aliases, headings, blocks and embeds) and relative `[text](Note.md)` links. Links inside code do not count. A link to a note that does not exist does not count either.
2. **Unlinked** means no incoming and no outgoing links.
3. It picks one note, at random, from `vault_review_folders` (`Resources` and `To Organize`). The pick is seeded by the ISO week, so running it twice in one week gives the same note.
4. It builds a shortlist of up to 30 notes that share tags or words with that note, leaving out notes it already links to or from. Claude runs with **no tools** and gets only the chosen note and that shortlist. It answers with up to 5 links and a reason each. Any path that is not on the shortlist is dropped. If Claude fails or answers badly, the report falls back to the top 3 keyword matches and says so.
5. It writes `Reviews/<year>-W<week> vault review.md` and prints a short digest.

It never edits an existing note. The `Reviews/` folder is left out of the link graph, so a report cannot hide an unlinked note. Notes in the chosen folders are sent to Claude, as `process` already does for clippings.

Settings are in `group_vars/all.yml`: `vault_review_folders`, `vault_review_out_dir`, `vault_review_exclude` (more top-level folders to ignore, comma-separated).

Exit codes: 0 done, 1 could not write the report, 2 bad arguments, 3 no notes in the folders, 75 another review is running. The n8n workflow sends a message for every outcome.

### Set it up

1. On the Dell, as `apc`: apply the role.

   ```
   ansible-playbook site.yml --tags agent
   ```

2. On the Dell, as `agent` (type `agent` in your `apc` shell): try each job by hand, the way the dispatcher does.

   ```
   SSH_ORIGINAL_COMMAND=process /usr/local/bin/brain-run
   SSH_ORIGINAL_COMMAND=vault-review /usr/local/bin/brain-run
   ```

   Look in `make/Reviews/` for the report. If the digest says `keyword match only`, Claude did not give a usable answer: the line before it on stderr says why.

3. In n8n: Workflows, Import from file, `apc-homelab/n8n-workflows/vault-review-weekly.json`. Pick the `brain-run on rhel10-dell` SSH credential on the SSH node, add the Telegram credential and your chat id on the last node, press Execute Workflow once, then activate it.

### Not checked yet

The tests (`python3 -m unittest discover -s apc-homelab/roles/agent/tests`) use a stand-in for `claude` and plain-text substitution instead of Jinja. These have not run on the Dell:

- Whether `claude -p --tools ""` with `--restricted` accepts an empty tool list. If it does not, you get the keyword-match fallback, not a failure.
- Whether SELinux lets the agent run scripts from `/usr/local/bin/brain-run.d` (it should: the folder gets the same label as `brain-run`).
- Whether Obsidian Sync picks up the new `Reviews/` folder and its group-writable mode.

## Add a job

1. Write `roles/agent/templates/brain-run-jobs/<name>.sh.j2`. Use lowercase letters and dashes in the name. Check `$#` at the top if the job takes no argument, and take its own lock.
2. Add `<name>` to `brain_run_jobs` in `group_vars/all.yml`.
3. Run `ansible-playbook site.yml --tags agent`. Ansible also removes scripts for jobs you take off the list.
4. Prefer jobs that print text and let n8n do the writing. A job that writes into the vault should write to one folder and say so in the table above.
