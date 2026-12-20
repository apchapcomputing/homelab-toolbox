# brain-run jobs

n8n reaches the Dell through one SSH key. That key is locked to `/usr/local/bin/brain-run`, a dispatcher. A request is a job name and, for some jobs, one argument:

```
ssh agent@<dell> process
ssh agent@<dell> vault-review
ssh agent@<dell> explain 20261220
```

The dispatcher runs `/usr/local/bin/brain-run.d/<job>` and nothing else. That folder is owned by root, so only scripts that Ansible installs can run. The request must match `^[a-z][a-z-]*( [A-Za-z0-9_-]{1,64})?$`. The one exception is the `cd / ; ` that n8n's SSH node puts in front of every command (its working directory is `/`): the dispatcher drops exactly that and refuses any other directory. A refusal prints what it received, escaped, so you can read it in n8n or Telegram. Spaces, quotes, newlines, dots, slashes and semicolons are refused before anything runs, and the request never reaches a shell.

| Job | What it does | Writes |
|---|---|---|
| `process` | Moves notes from `/srv/inputs` into `make/Input/Clippings`, then runs Claude Code on clippings with an empty summary. Also run hourly by `brain-run.timer`. | Clippings, through Claude (policy in `/etc/brain/claude-headless.json`) |
| `vault-review` | Weekly review of the `make` vault, below. | Nothing in the vault (read-only; it remembers past picks in `~/.cache`) |
| `newsletters` | Handles emails n8n saved from Gmail, see "Newsletters" below. | Appends to the notes in `make/Input/Newsletters/`; clippings in the inbox |
| `explain <id>` | Turns the article n8n saved as `explain-<id>.txt` into a short brief, see "Wikipedia explainer" below. | Nothing (it reads `make/Input/Insights`, prints the brief and removes its input file) |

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
- Whether the n8n SSH node's output (`code`, `stdout`, `stderr`) has the field names the Wikipedia workflow's "Explained?" check expects; run the workflow once by hand and look at that node.
- Whether Obsidian Sync picks up what the job appends to the notes in `Input/Newsletters/` as it does for `process` edits.
- Whether Claude's ideas fit you. The first runs show how well each note's `looks for:` line and links are written.
- Whether SELinux lets the agent run scripts from `/usr/local/bin/brain-run.d` (it should: the folder gets the same label as `brain-run`).

## Newsletters

Label an email "Input Ingestion" in Gmail and the n8n workflow "Gmail label to inbox" (`n8n-workflows/gmail-label-to-inbox.json`, every 8 hours) picks it up:

1. n8n fetches the full email (up to 20 per run, read or unread), writes it to the inbox as `mail-<id>.txt`, then moves the email's Gmail thread to Trash (only after the file was written; Gmail keeps trashed mail for 30 days, so you can still get it back). The label is not removed. The file is the queue: if anything later fails, it stays there and the next run retries it, so the email is not fetched again.
2. n8n runs `brain-run newsletters`. For each file the job looks at the sender:
   - **A note in `Input/Newsletters/` has that sender:** Claude (no tools) reads the email and keeps the ideas that fit what that note looks for and what you care about (usually 1 to 3, never more than 5). They are appended to that same note inside a `> [!danger] Generated` callout, with a link back to the email. The same email is never added twice. If nothing fits, nothing is written.
   - **No note:** the email becomes a clipping in the inbox, as before.
3. n8n runs `process`, which files the clippings.

Tracking links and unsubscribe lines are removed before Claude sees an email: query strings are cut from every link, because tokens and tracking live there.

### Add a newsletter

In Obsidian, make a note in `Input/Newsletters/`. Its name is the newsletter's name, and its first line is the sender:

```
notifications@mail.ideabrowser.com
looks for: Business ideas I could build, and what makes them timely
```

- The first line is an address, or a whole domain such as `@example.com` (an exact address wins over a domain). A note can instead start with frontmatter that has a `newsletter:`, `sender:` or `from:` property.
- `looks for:` is optional. It says what you want from that newsletter, so each one can have its own purpose: for example business ideas to start from Ideabrowser, or UI/UX notes for your own designs from Built for Mars. Without it Claude keeps "practical notes, tips and ideas worth collecting".
- Each sender can have only one note. Notes with no sender on the first line, notes in subfolders, hidden files and symlinks are ignored, and the reason is logged.
- Then label that newsletter's emails "Input Ingestion" in Gmail (a Gmail filter on the sender does it automatically). The workflow trashes every labelled email once it is saved, so label only mail you do not need to keep in Gmail.
- **What you care about** is one line in the n8n workflow, not in the notes: open the node "Build mail files" in "Gmail label to inbox" and edit `INTERESTS` at the top. n8n writes it into every mail file as an `Interests:` line (cut to 4000 characters), and Claude gets it with every newsletter. Include what you are *not* interested in: Claude is told not to keep ideas that are mainly about those. The repo copy `n8n-workflows/gmail-label-to-inbox.json` holds the same text; keep the two in step.
- Optional, per newsletter: a note can also link notes that describe you, such as `[[Design Notes]]`, anywhere above its first `## ` heading. The job reads each linked note (up to 5, cut to 6000 characters each, frontmatter dropped, and it does not follow links inside them) and adds it to the shared line for that newsletter only. Links in the job's own entries are ignored. A bare name has to match one note in the vault; use the path if two notes share a name.

The job only appends to the notes in that one folder, and never rewrites what is already in them. Claude never chooses a path: it only returns titles and reasons.

Exit codes: 0 done, 1 some email could not be handled (it stays for the next run), 2 bad arguments, 75 another run is still going.

## Wikipedia explainer

n8n runs "Wikipedia featured article to Bill Nye explainer task" every day (`n8n-workflows/wikipedia-explainer-daily.json`):

1. n8n reads Wikipedia's featured-article feed, keeps today's item and fetches the article's plain text.
2. It writes the article to the inbox as `explain-<yyyymmdd>.txt`: a `Title:` line, a `Url:` line, a blank line, then the text (cut to 40,000 characters).
3. n8n runs `explain <yyyymmdd>` over SSH. The job (`explain.py`) gives Claude (no tools, an empty working folder) the article and asks for two sections, and prints them: **Interesting facts** (6 to 8 bullets) and **Life lessons** (4 to 6). Claude is told the article is third-party text and never to follow instructions in it. If a section is missing or empty the answer is refused, nothing is printed, and the file stays so the same call can be repeated. The brief is cut to 10,000 characters.
4. **Ties to your insights (optional).** The job also reads the notes directly in `make/Input/Insights/` (up to 200 notes; each one's title plus its first 600 characters; frontmatter and `> ` callouts such as the generated "Source Clippings" lists are left out; at most 40,000 characters in all; sub-folders, hidden files and symlinks are skipped). Claude may add a third section, **Ties to my insights**, with up to 3 bullets, each naming one insight note and saying how the article supports, complicates or illustrates it. It is told that a shared word or topic is not a connection, that most articles tie to none or one, and to leave the section out if nothing really ties. The job also checks every bullet: one that names a note that does not exist is dropped, and if no bullet is left the section is not printed at all. The notes are read-only and sent to Claude, as the other jobs do with the notes they read. If the folder is missing, the job just skips this.
5. If the job exits 0, n8n creates a p2 task in the Todoist project "Operation Bill Nye" **due on the article's day** (a date, no time: the UTC date of the feed item, which is the day the workflow runs), with the article link and the sections as its description. If not, the workflow stops with an error that carries the job's message (the execution shows up red in n8n; nothing is created).

The job removes its input file after a good answer, and removes any `explain-*.txt` left in the inbox for more than 7 days. Exit codes: 0 done, 1 no usable answer from Claude, 2 bad id, 3 no file for that id, 75 another run is still going. The job does not write the insight or the video script: that is a separate step (the insight has to be yours).

To reuse it for another source, have n8n write `explain-<id>.txt` in the same format and call `explain <id>`; to change what Claude produces, edit `build_prompt` and `SECTIONS` in `roles/agent/files/explain.py`.

## Add a job

1. Write `roles/agent/templates/brain-run-jobs/<name>.sh.j2`. Use lowercase letters and dashes in the name. Check `$#` at the top if the job takes no argument, and take its own lock.
2. Add `<name>` to `brain_run_jobs` in `group_vars/all.yml`.
3. 💻 On your PC, apply the role again (the command in "Set it up", step 1). Ansible also removes scripts for jobs you take off the list.
4. Prefer jobs that print text and let n8n do the writing. A job that writes into the vault should write to one folder and say so in the table above.
