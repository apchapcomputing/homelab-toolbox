# devloop

`devloop` builds one feature a night from a GitHub Project with Claude Code. You plan with Claude in a normal chat, it creates the issues, and devloop takes it from there. You step in to answer questions (on Telegram), to test the feature in the morning, and to merge it into `main`.

## The daily cycle

| When (America/New_York) | Mode | What happens |
|---|---|---|
| 6 PM | `refine` | Specs tonight's stories. Questions go to Telegram so you can answer before bed. |
| 11 PM to 7 AM | `build` | Loops every 10 minutes: your answers, merges, feedback triage, refine, implement. Stops starting new stories when one might run past 7 AM. Ends early when nothing is left. |
| 7:30 AM | `summary` | Telegram: what merged, PRs opened, fix stories from your feedback, what waits on you, problems, and the epic PR and preview to test. |
| Every 15 min | `inbox` | Reads Telegram only: answers and feedback. No Claude. |

**Your day:** test the epic's preview, and send feedback on Telegram or as comments on the epic PR. In the evening, answer questions and set tomorrow's stories to **Night = Tonight**. Merge the epic PR into `main` when you're happy. devloop never merges into `main`.

**Tonight.** The Project's **Night** field (single select: `Tonight`, `Later`) picks what refine and build work on. Without the field, every story is fair game.

**Stacking.** Story PRs go into the epic branch and devloop merges each one once all its checks are green and no review asks for changes. Only one story per epic is in flight at a time, so each story starts from code that already has the previous one. A PR with no checks at all is never merged, so add CI to the app repo first. Red CI sends the story back to Ready with the failing checks; the next implement run fixes it on the same branch. After 2 fixes it goes to Needs human.

**Epic PR.** After the first story merges into an epic, devloop opens a draft PR from the epic into `main`. That's where you test (the preview deployment) and comment.

**Feedback.** Each build cycle collects your comments on epic PRs and the Telegram messages that aren't replies to a question. A triage run turns them into small fix stories, labeled `feedback`, set to Tonight, in the epic you tested. Fix stories always run before other stories. Telegram notes go to tonight's epic, or to the last epic devloop built.

**Review passes.** After implement and before the commit, read-only reviewers look at the diff: QE (acceptance criteria and tests) and prodsec (auth, injection, secrets, dependencies) always; devops when dependency, build, deploy or migration files change; UX when UI files change. Findings get one fix run, then the reviews run again. Anything still open is listed in the PR body. A reviewer that fails doesn't block the PR; it's noted in the PR body.

**Local model.** With `devloop_ollama_url` and `devloop_ollama_model` set, triage and reviews run on Ollama (through its Anthropic-compatible API), and so does the first implement try for size-S stories. If Ollama is down, or a local try failed, Claude on your Pro plan does it. Each run's `backend.txt` says which one ran.

## What it does each cycle

```
Status:  Needs refinement ──refine──▶ Ready ──implement──▶ In progress ──▶ In review ──PR merged──▶ Done
                 │                      │                                      │
                 └──── question ───▶ Needs human ◀──── question / 2 failures ──┘
                       (@mentions you; you answer, then set Status back)
```

1. **Inbox.** Telegram replies to a question become a comment on that issue and move it back to Needs refinement. Other messages are queued as feedback.
2. **Sync.** For each story In review, find the PR from `claude/issue-<n>`. Merged → Done, and the issue is closed. GitHub only closes issues for merges into the default branch, so devloop does it. Closed without merging → Needs human. Open into an epic → merge when green, or back to Ready when red (see Stacking).
3. **Triage** (build only). Feedback → fix stories.
4. **Refine** (up to 3 per cycle). Claude reads the repo read-only and writes the spec: context, acceptance criteria, implementation notes, test plan, dependencies, out of scope, size. devloop puts the spec in the issue body and keeps your original text in a collapsed section. Fully specified → Ready. Something unknown → numbered questions, each with a suggested default, on the issue (@mention) and on Telegram → Needs human.
5. **Implement** (build only, 1 per cycle). Ready stories whose `## Dependencies` are all closed and whose epic has nothing else in flight. devloop makes a fresh worktree from the story's epic branch and runs Claude, which edits code and runs tests. The review passes run. devloop then commits, pushes `claude/issue-<n>` and opens a PR into the epic branch. The PR opening starts your CI and Claude review workflows, the same as newsletter2paper's.

Each Claude run is a new session, so the issue has to carry everything. If a run fails, the story goes back to its previous status and the build loop waits 30 minutes, which keeps usage limits from draining. After 2 failures, the story goes to Needs human with the error, on the issue and on Telegram.

Stories with no **Epic branch** value get PRs into the default branch. You merge those yourself. If the epic branch doesn't exist yet, devloop creates it from the default branch.

## Boundaries

- Runs as its own `builder` user. It has no sudo and no access to the vaults.
- Claude never gets the GitHub token. The token is a root-only file that systemd passes to the service. devloop uses it for git and API calls and starts Claude with a clean environment. Claude writes `result.json`, and devloop does the GitHub writes.
- Refine runs have no shell: read, search, and write `result.json` only. Implement runs can edit the worktree and run a fixed list of build and test commands (`allowed_bash` in `devloop.py`). devloop refuses any change to `.github/`, `.husky/`, `.git/`, `CLAUDE.md`, `CODEOWNERS` or `.env*`, at any depth (so `apps/web/.env.local` counts). Review passes get no shell beyond `git diff`, `git status` and `git log`.
- Telegram: only messages from `devloop_telegram_user_id` in `devloop_telegram_chat_id` are read. Everything else is dropped.
- devloop merges only story PRs into epic branches, and only when checks are green. It never merges into `main`.
- Only issues opened by `devloop_trusted_authors`, and only comments from them, reach Claude. Fix stories from triage are opened by the bot, so the bot account must be in that list. That matters for public repos, where anyone can comment.
- **Not a boundary:** an implement run executes the app's npm scripts as `builder`. A Claude run could read anything `builder` can read, and in principle that includes the running service's copy of the token. Keep the token scoped to the app repos, and rely on the rules on `main` (below) as the real gate.

## Setup

### 1. A bot account (recommended)

Create a second GitHub account, for example `youruser-bot`. Add it as a collaborator with write access on each app repo and on the Project.

Why: GitHub doesn't notify you about mentions in your own comments, and it doesn't let you approve your own PRs. With your own token, you'd never get pinged, and a rule requiring your approval on `main` would block every epic PR.

### 2. Token

On the bot account, create a **classic** personal access token with the `repo` and `project` scopes. Fine-grained tokens can't write to Projects owned by a personal account. For a Project owned by an organization, a fine-grained token with the repos plus Projects read and write works.

On the server:
```bash
read -rsp 'GitHub token: ' T && printf '%s' "$T" | sudo install -m 600 -o root -g root /dev/stdin /etc/devloop/github-token; unset T; echo
```

### 3. Project fields

In the GitHub Project:
- **Status** (single select) needs these options: `Needs refinement`, `Needs human`, `Ready`, `In progress`, `In review`, `Done`. Rename them in `devloop_status` if you prefer other names.
- **Epic branch** (text), for example `feature/billing`.
- **Night** (single select): `Tonight` and `Later`. Optional; without it devloop works on every story.
- **Size** (single select or text): `S`, `M`. Optional; devloop also reads `## Size` from the spec. Only size-S stories try the local model.

Phase and Track fields are for you and the planning chat. devloop ignores them.

In each app repo, add CI that runs on PRs into `feature/*`. devloop only merges story PRs whose checks are all green, and waits forever on a PR that has none.

### 3b. Telegram

1. In Telegram, message @BotFather, send `/newbot`, and copy the token.
2. Send your new bot any message, then open `https://api.telegram.org/bot<token>/getUpdates` in a browser. Your chat id is `message.chat.id` and your user id is `message.from.id` (the same number in a private chat).
3. On the server:
   ```bash
   read -rsp 'Telegram token: ' T && printf '%s' "$T" | sudo install -m 600 -o root -g root /dev/stdin /etc/devloop/telegram-token; unset T; echo
   ```
4. Set `devloop_telegram_chat_id` and `devloop_telegram_user_id` in `group_vars/all.yml`.

How to use it: **reply** to a question message to answer it ("defaults" works). Any other message is feedback for tonight.

### 3c. Ollama (optional)

On the GPU PC, run Ollama 0.14 or newer, reachable over Tailscale, with a tool-calling model and a context window of 64k or more (Ollama's Claude Code guide uses `qwen3.5`). Set `devloop_ollama_url` (for example `http://<gpu-pc>:11434`) and `devloop_ollama_model`.

### 4. Vars and run

Edit the `devloop_*` lines in `group_vars/all.yml`: project owner and number, your login, trusted authors, git identity. Then:
```bash
ansible-playbook site.yml --tags users,devloop --ask-become-pass
```

### 5. Log Claude in as the devloop user

```bash
sudo -iu builder ~/.local/bin/claude
```
Follow the login prompt, then type `/exit`.

### 6. Dry run, then turn it on

```bash
sudo systemd-run --wait --pipe -p User=builder -p StateDirectory=devloop \
  -p LoadCredential=github-token:/etc/devloop/github-token \
  /usr/local/bin/devloop --dry-run
```
It prints the counts per status and what it would run. Add `--mode build` (or `refine`, `summary`) to see one mode; a dry build does one cycle. Then set `start_devloop: true` and re-run `--tags devloop`.

## Day to day

- Start a mode now: `sudo systemctl start devloop@refine` (or `build`, `summary`, `inbox`). `build` runs until 7 AM; stop it with `sudo systemctl stop devloop@build`.
- Schedule: `systemctl list-timers 'devloop-*'`
- Log: `journalctl -u 'devloop@*' -n 100`
- Each Claude run's prompt, output and result: `/var/lib/devloop/runs/` (kept 30 days)
- Pause: `sudo systemctl stop 'devloop-*.timer'`, or set `start_devloop: false` and re-run `--tags devloop`.
- Answering a question: reply to the Telegram message. Or reply in the issue and set Status to `Needs refinement` yourself.
- Throughput: at most 1 implement and 3 refines per 10-minute build cycle (`devloop_max_*`), and stories in one epic go one at a time. Usage limits are shared with your own Claude use. Watch the first few summaries to see how many stories fit in a night, then size tomorrow's Tonight list to match.

## Not verified

The test in this session ran devloop against a fake GitHub, a local git remote and a stand-in `claude` binary. It has not run against real GitHub or real Claude Code. Check these on the first real run:
- The `claude` flags: `--tools`, `--allowedTools`, `--disallowedTools`, `--permission-mode dontAsk`, `--strict-mcp-config`. They match the flags `brain-run` uses.
- That a classic token on the bot account can update the Project's Status field.
- Telegram polling, the auto-merge into epic branches, the draft epic PR, and the review passes ran only against fakes (`roles/devloop/tests/`).
- Claude Code against Ollama with `-p` and tool use: Ollama documents interactive use; headless use is expected to work but is not documented.
- That `npm ci` and the test commands in `allowed_bash` are enough for your apps. Add patterns to `DEFAULTS["allowed_bash"]` in `devloop.py` if Claude reports a blocked command.
