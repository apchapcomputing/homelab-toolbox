# devloop

Every 30 minutes, `devloop` checks one Todoist project. It refines rough tasks into specs, writes the code, has a separate Claude session review it, fixes what the review finds, and opens a PR into `develop`. You review the PR and merge it into `develop`, run the app, and merge `develop` into `main` when you release. devloop never merges anything.

## The board

devloop reads the Todoist **sections** (columns) of one project. The section names are set in `devloop_sections` and must match the board exactly.

```
MVP Backlog ──refine──▶ Ready ──code, review, fix──▶ Review ──you merge to develop──▶ (still Review)
     ▲                    │                            │                                  │
     │                    └─ coded in the same run ─▶ In Progress while it works           └─ develop → main ─▶ Live Production
     └──── question, failure, or PR closed without merging
```

`v1 Backlog`, `v2 Backlog` and any other section are never touched. Drag a task into **MVP Backlog** when you want it worked on.

**Review** holds a task from the moment its PR opens until the code is released. It means "the next move is yours": review the PR, merge it, run it, release it. A task moves to **Live Production** only once its PR's merge commit is on `main`.

There are no labels. **"Needs your attention" means the task is in MVP Backlog and the newest comment on it is devloop's.** devloop's comments start with `🤖 devloop:`. It skips a backlog task while that comment is the newest, so it never asks twice. To answer, **add a comment**. The next run sees your reply and refines again.

## What it does each run

1. **Sync.** For each task in Review, find the PR from `claude/task-<id>`.
   - Open: nothing.
   - Merged into `develop`: one comment, "Merged into develop". The task stays in Review until `develop` reaches `main`. Tasks that depend on it can start now, since new work branches from `develop`.
   - Merged commit is on `main`: comment, and move to Live Production.
   - Closed without merging, or no PR at all: back to MVP Backlog with a comment.
2. **Refine** (up to 3 per run). MVP Backlog tasks where you have the last word, or nobody has commented. Claude reads the repo read-only and writes the spec: context, acceptance criteria, implementation notes, test plan, dependencies, out of scope, size. devloop writes it into the task description and keeps your original text under `## Original request`. Fully specified → Ready. Something unknown → a comment with numbered questions, each with a suggested default; the task stays in MVP Backlog.
3. **Implement** (1 per run). Ready tasks whose `## Dependencies` are done, including tasks refined a moment ago. For each:
   1. **Code.** A fresh worktree off `develop` (created from `main` the first time). Claude edits and runs the repo's tests. devloop commits.
   2. **Review.** A separate, fresh Claude session reads the diff against `develop`, the spec, `CLAUDE.md` and `REVIEW.md`, and returns findings by severity. It can read and run `git diff/log/show`, but it can't edit anything.
   3. **Fix.** If the review asks for changes (any medium or high finding), another fresh session fixes them and devloop commits the fix. Steps 2 and 3 repeat up to `devloop_max_review_rounds` times (default 2). The last round's fixes are not reviewed again, and the PR says so.
   4. **PR.** devloop pushes `claude/task-<id>` and opens a PR into `develop`. The description holds what was built plus an **Automated review** section: each round, its findings, and what the fix did. The task moves to Review with the PR link as a comment.

   If a review or fix session fails, the PR still opens and says what didn't finish. The code is written, and you review it anyway.

**Usage limits.** When a Claude run is refused for a usage or rate limit, nothing is marked failed. The task goes back to where it was, devloop stops for that run, and the next one tries again. Work already committed is kept: a coding run carries on from it, and a review picks up at the review. Editing the task's description starts it over.

Each Claude run is a new session, so the task has to carry everything. If a coding run fails, devloop puts the task back and stops for that half hour, which keeps usage limits from draining. After 2 failures it comments with the error and the run folder, and leaves the task in MVP Backlog.

**Dependencies.** Refine writes `todoist:<id>` lines under `## Dependencies`, using ids it is shown for the other tasks on the board. A task is skipped while a dependency is still on the board and is neither in Live Production nor merged into `develop`.

Subtasks are ignored. Put what a task needs in its own description.

## Releasing

1. Review the PR on GitHub. Merge it into `develop` (any merge method).
2. Pull `develop`, run it, check it.
3. Open a PR from `develop` into `main` and merge it with a **merge commit**, not a squash. devloop decides a task is released by asking GitHub whether the PR's merge commit is an ancestor of `main`. A squash-merge of `develop` rewrites the commits, so tasks would stay in Review.

## Boundaries

- Runs as `devloop_user`, which is the `agent` by default (set it to another name for a separate account, and the users role creates it). The agent has no sudo, but it can reach the vaults and holds SSH keys and a `gh` login, so the service unit hides `vault_root`, `~/.ssh` and `~/.config/gh` from it (`InaccessiblePaths`). devloop also ignores `~/.gitconfig`, and starts Claude without the user settings source, so the agent's own allow rules do not widen what a devloop run may do.
- Claude never gets the GitHub or Todoist tokens. They are root-only files that systemd passes to the service. devloop uses them for git, GitHub and Todoist calls, and starts Claude with a clean environment. Claude writes `result.json`, and devloop does all the writes.
- **git** gets the GitHub token only for clone, fetch and push, and never the path to the token files. Hooks are off, the clone's git config is rewritten before every command, and push runs from the clone, not from the folder Claude edited.
- **Sandbox.** Shell commands, including the app's npm scripts, run in Claude Code's sandbox (`bubblewrap`). They can't read the home folder (so not your Claude login), `/etc/devloop`, the service's credentials or the vaults. They write only to the worktree and a per-task package cache. The network is limited to `sandbox_domains` during implement and fix, and closed otherwise. If the sandbox can't start, the run fails; it never runs without it. Claude's file tools are denied the same places by permission rules.
- Refine runs have no shell: read, search, and write `result.json` only. Review runs can additionally run `git diff`, `log`, `show` and `status`. Implement and fix runs can edit the worktree and run a fixed list of build and test commands (`allowed_bash` in `devloop.py`). devloop refuses any change to `.github/`, `CLAUDE.md`, `CODEOWNERS` or `.env*`.
- devloop refuses to run if the Todoist project is shared, unless `devloop_trusted_uids` lists who it may take instructions from. Anyone who can comment on a task can steer Claude, so keep the project private to you.
- **What is left.** The sandbox limits shell commands. The Claude process itself runs outside it, and an allowed host such as the npm registry could in principle be used to send data out. A Todoist API token has your whole account's access, since Todoist can't scope tokens. If that worries you, make a separate Todoist account, share only the Questward project with it, use its token, and set `devloop_trusted_uids` to your user id. Scope the GitHub token to the one repo, and rely on the rules on `develop` and `main` as the real gate.
- **Protect both branches** in GitHub (require a PR, require the "Tests passed" check, no force pushes). devloop only pushes to `claude/task-*` branches, and it creates `develop` once if it is missing.

## Setup

### 1. GitHub token

Create a **fine-grained** token for the account that will open PRs (your own, or a bot account). Resource owner: `Minimap-Studio`. Repository access: **only** the app repos in `apps.toml` (just `Questward` to start). Permissions: Contents **read and write**, Pull requests **read and write**, Metadata read. If the organization requires approval for fine-grained tokens, an owner approves it once.

A separate bot account is optional. It matters if a branch rule on `develop` requires someone else to approve PRs, since GitHub doesn't let you approve your own.

The repo's CI and Claude PR review workflows must run on PRs **into `develop`**, not only into `main`. Check the `branches:` filter in each workflow.

### 2. Todoist token

Todoist → Settings → Integrations → Developer → API token.

### 3. Install both on the server

```bash
read -rsp 'GitHub token: ' T && printf '%s' "$T" | sudo install -m 600 -o root -g root /dev/stdin /etc/devloop/github-token; unset T; echo
read -rsp 'Todoist token: ' T && printf '%s' "$T" | sudo install -m 600 -o root -g root /dev/stdin /etc/devloop/todoist-token; unset T; echo
```
(Run the playbook in step 4 first if `/etc/devloop` doesn't exist yet.)

### 4. Vars and run

`devloop_apps` in `group_vars/all.yml` already lists the Questward project and repo; it only seeds `/etc/devloop/apps.toml` the first time (see "Changing or adding apps"). Check `devloop_git_name` and `devloop_git_email`, then:
```bash
ansible-playbook site.yml --tags users,devloop --ask-become-pass
```

### 5. Log Claude in as the devloop user

With the default (`agent`), `claude` is already logged in and there is nothing to do. devloop shares that login and its usage limits with your own sessions. For a separate `devloop_user`:
```bash
sudo -iu <devloop_user> ~/.local/bin/claude
```
Follow the login prompt, then type `/exit`.

### 6. Dry run, then turn it on

```bash
sudo systemd-run --wait --pipe -p User=agent -p StateDirectory=devloop \
  -p InaccessiblePaths="-/srv/vaults -/home/agent/.ssh -/home/agent/.config/gh" \
  -p LoadCredential=github-token:/etc/devloop/github-token \
  -p LoadCredential=todoist-token:/etc/devloop/todoist-token \
  /usr/local/bin/devloop --dry-run
```
It prints the task count per section and what it would do. Delete or move any placeholder tasks out of MVP Backlog first, because devloop will try to refine every task there. Then set `start_devloop: true` and re-run `--tags devloop`.

## Changing or adding apps

The Todoist project and GitHub repo live in `/etc/devloop/apps.toml`, not in Ansible. Ansible writes it once from `devloop_apps` and never overwrites it, so you can change it any time without a playbook run:

```bash
sudoedit /etc/devloop/apps.toml
```
```toml
[[apps]]
name = "Questward"
todoist_project_id = "6j7pj4VXmg4GCq4R"   # from the project's Todoist URL
repo = "Minimap-Studio/Questward"

[[apps]]
name = "Next app"
todoist_project_id = "..."
repo = "Minimap-Studio/Next-app"
base_branch = "develop"                    # optional: base_branch, trusted_uids, extra_context, max_review_rounds, [apps.sections]
```

- Entries run in order on each 30-minute run, one after another. A bad entry (typo, shared project, unknown repo) is logged, the others still run, and the unit ends as failed so `systemctl status devloop` shows it.
- If Claude fails (for example a usage limit), devloop stops there and leaves the remaining apps for the next run.
- The GitHub token has to cover every repo in the file. For a fine-grained token, edit its repository list on GitHub; no change on the server. The Todoist token already covers all your projects.
- Each app needs the same sections (`MVP Backlog`, `Ready`, `In Progress`, `Review`, `Live Production`), or its own names under `[apps.sections]`. Each repo needs its own `CLAUDE.md`, tests and branch rules.
- Without `apps.toml`, devloop falls back to `todoist_project_id` and `repo` in `config.toml`.
- Check an edit without changing anything: `sudo systemctl start devloop` does a real run, so use the dry run in step 6 instead.

## Day to day

- Start a run now: `sudo systemctl start devloop.service`
- Log: `journalctl -u devloop -n 100`
- Each Claude run's prompt, output and result (code, review and fix sessions each get a folder): `/var/lib/devloop/runs/` (kept 30 days)
- Pause: `sudo systemctl stop devloop.timer`
- Answering a question: add a comment on the task. Nothing else.
- Sending a task back for more work: move it to MVP Backlog and add a comment (even "go"), since devloop waits while its own comment is the newest.
- Throughput: at most 1 implement and 3 refines per 30 minutes (`devloop_max_*`). One implement is up to 5 Claude sessions (code, then up to 2 review and 2 fix), and the usage limits are shared with your own Claude use. Lower `devloop_max_review_rounds` to 1 to cut that.

## Not verified

The test ran devloop against a fake Todoist, a fake GitHub, a local git remote and stand-in `claude` sessions, and covered refine, ask and reply, code, review, fix, a crashing review session, dependencies, merge into `develop`, release to `main`, closed PR and repeated failure. It has not run against real Todoist, GitHub or Claude Code. Check these on the first real run:
- The Todoist calls match the API v1 docs (`/api/v1`): `POST /tasks/{id}/move` with `section_id`, `POST /comments`, the `results`/`next_cursor` paging, and an `is_shared` field on the project. If devloop exits with an HTTP 4xx, the first line of the error says which call.
- The GitHub compare call (`/compare/main...<sha>`, status `behind` or `identical`) is what marks a task as released.
- The `claude` flags: `--tools`, `--allowedTools`, `--disallowedTools`, `--permission-mode dontAsk`, `--strict-mcp-config`. They match the flags `brain-run` uses. The review run is the first to give Claude `Bash` with only read-only `git` patterns, so check that `git diff` works there.
- That a fine-grained token can open PRs and push branches on Questward.
- **The sandbox with a real run.** It has not run yet: `bubblewrap` wasn't installed when this was written. On the first implement, check the run folder (`claude.json`, `claude.err`) for blocked commands. A host that npm or a test needs goes in `sandbox_domains` for that app in `apps.toml` (the list replaces the default one in `devloop.py`). Check too that no stray empty dotfiles end up in the PR.
- **The usage-limit message.** The docs don't say what headless output looks like at a subscription limit. devloop matches HTTP 429/529 and the documented "You've hit your … limit" text. If a limit still shows up as a failure, copy `claude.json` from the run folder into an issue.
- That `npm ci` and the test commands in `allowed_bash` are enough for your apps. Add patterns to `DEFAULTS["allowed_bash"]` in `devloop.py` if Claude reports a blocked command.
