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
| `vault-review` | Weekly review of the `make` vault, below. | Nothing (read-only) |

## Vault review

n8n runs it every Friday at 08:00 (`n8n-workflows/vault-review-weekly.json`) and sends what it prints to Telegram.

1. A script reads every note and builds the link graph from `[[wikilinks]]` (with aliases, headings, blocks and embeds) and relative `[text](Note.md)` links. Links inside code do not count. A link to a note that does not exist does not count either.
2. **Unlinked** means no incoming and no outgoing links.
3. It picks one note, at random, from `vault_review_folders` (`Resources` and `To Organize`). The pick is seeded by the ISO week, so running it twice in one week gives the same note.
4. It builds a shortlist of up to 30 notes that share tags or words with that note, leaving out notes it already links to or from. Claude runs with **no tools** and gets only the chosen note and that shortlist. It answers with up to 5 links and a reason each. Any path that is not on the shortlist is dropped. If Claude fails or answers badly, the digest falls back to the top 3 keyword matches and says so.
5. It prints a short plain-text digest: the note of the week, the suggested links with reasons, and how many notes are unlinked (with the first 10). n8n sends that to Telegram.

The job is read-only: it writes nothing to the vault, and Claude has no tools. Notes in the chosen folders are sent to Claude, as `process` already does for clippings.

Settings are in `group_vars/all.yml`: `vault_review_folders` and `vault_review_exclude` (top-level folders to leave out of the link graph, comma-separated, for example `Templates`).

Exit codes: 0 done, 2 bad arguments, 3 no notes in the folders, 75 another review is running. The n8n workflow sends a message for every outcome.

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
- Whether SELinux lets the agent run scripts from `/usr/local/bin/brain-run.d` (it should: the folder gets the same label as `brain-run`).

## Add a job

1. Write `roles/agent/templates/brain-run-jobs/<name>.sh.j2`. Use lowercase letters and dashes in the name. Check `$#` at the top if the job takes no argument, and take its own lock.
2. Add `<name>` to `brain_run_jobs` in `group_vars/all.yml`.
3. 💻 On your PC, apply the role again (the command in "Set it up", step 1). Ansible also removes scripts for jobs you take off the list.
4. Prefer jobs that print text and let n8n do the writing. A job that writes into the vault should write to one folder and say so in the table above.
