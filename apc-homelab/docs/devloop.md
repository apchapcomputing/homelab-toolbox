# devloop

`devloop` works through your Todoist boards with Claude Code, on a daily schedule. It refines rough tasks into specs, writes the code, has read-only reviewers check it, fixes what they find, and opens a draft PR into `develop`. The PR becomes ready for review only when the reviewers approved its exact commit and the repo's own CI passed on that commit. You review the PR and merge it into `develop`, run the app, and merge `develop` into `main` when you release. devloop never merges anything.

## The daily cycle

| When (America/New_York) | Mode | What happens |
|---|---|---|
| 6 PM | `refine` | Specs new MVP Backlog tasks (`max_refine_per_run`, 3 by default), so questions reach you before bed. |
| 11 PM to 7 AM | `build` | Loops every 10 minutes: your Telegram answers, sync, feedback triage, re-refine the tasks you answered (never new ones, so no new questions overnight), implement. Doesn't start coding a task when it could run past 7 AM. After a Claude failure or a usage limit it waits 30 minutes. |
| 7:30 AM | `summary` | What was released, merged and opened, fix tasks made from your feedback, what waits on you, PRs to review with the `develop` preview, and problems. On Telegram, and in the log. |
| Every 15 min | `inbox` | Reads Telegram (answers and feedback), then checks open PRs and deployments on GitHub, which is what sends "ready to test" and "live in production". No Claude. Skipped while a build runs, since the build does the same each cycle. |

Answer the evening questions on the tasks you want built: those get specced and coded that night. To run refine and then build by hand, wait for the first to finish: `sudo systemctl start devloop@refine && sudo systemctl start --no-block devloop@build`.

The times are `devloop_*_at` in `group_vars/all.yml`. Only one mode runs at a time; one that starts while another runs exits at once (the build reads Telegram itself each cycle). There is no "tonight" flag: anything in MVP Backlog and Ready is fair game, so keep tasks you don't want worked on in another section, like `v1 Backlog`.

## The board

devloop reads the Todoist **sections** (columns) of one project. The section names are set in `devloop_sections` and must match the board exactly.

```
MVP Backlog ──refine──▶ Ready ──code, review, fix──▶ Review ──you merge to develop──▶ (still Review)
     ▲                    │                            │                                  │
     │                    └─ coded in the same run ─▶ In Progress while it works           └─ develop → main ─▶ Live Production
     └──── question, failure, or PR closed without merging
```

`v1 Backlog`, `v2 Backlog` and any other section are never touched. Drag a task into **MVP Backlog** when you want it worked on.

**Review** holds a task from the moment its PR opens until the code is released. A draft PR there is still being verified, or is blocked (see "Verification" below). It means "the next move is yours": review the PR, merge it, run it, release it. A task moves to **Live Production** only once its PR's merge commit is on `main` **and** a production deployment of a commit that contains it has succeeded (see "Alerts"). Merging into `main` alone proves the code is there, not that it is live.

There are no labels. **"Needs your attention" means the task is in MVP Backlog and the newest comment on it is devloop's.** devloop's comments start with `🤖 devloop:`. It skips a backlog task while that comment is the newest, so it never asks twice. To answer, **add a comment**, or **reply to the question on Telegram**: devloop posts your reply on the task as a comment starting `📱 From Telegram:`. The next run sees it and refines again.

## What it does each run (or build cycle)

0. **Recover.** Runs never overlap, so a task still in In Progress when a run starts was left there by one that died (a crash, `systemctl stop` at 7 AM, a reboot). devloop writes what each implement has reached (coding, reviewing, PR opened, with the commit and review rounds) to `state.json` as it goes, and uses it to decide:
   - **A PR exists** and the recorded review approved its exact commit: adopted into Review, still waiting for CI like any other PR.
   - **A PR exists** but there's no recorded approval of its commit (no record, or someone pushed): adopted as a blocked draft, and it says why.
   - **No PR, but the branch holds work:** back to Ready, and the next implement continues from that branch (at the review if the code was done) instead of coding again.
   - **Nothing saved, or you edited the spec since:** back to Ready to start over.
   Each says why in a comment on the task. A merged or closed PR goes to Review for the sync below. Comments and fix tasks made from your feedback are safe to retry: devloop doesn't repeat a comment it already made, and an interrupted feedback triage finishes the same list of fix tasks without asking Claude again.
1. **Sync.** For each task in Review, find the PR from the task's branch (see "Branch names" below; PRs opened on the old `claude/task-<id>` name are still found).
   - Open, and devloop is waiting on its CI: check the PR's commit (see "Verification" below). Otherwise nothing.
   - Merged into `develop`: one comment, "Merged into develop". The task stays in Review until `develop` reaches `main`. Tasks that depend on it can start now, since new work branches from `develop`.
   - Merged commit is on `main`: one comment saying it waits for the production deployment. Once that deployment succeeds, a comment names the deployed commit and the task moves to Live Production.
   - Closed without merging, or no PR at all: back to MVP Backlog with a comment.
2. **Triage** (build, and `all`). Your Telegram messages that aren't replies to a question are feedback. A read-only Claude run turns them into small fix tasks: specified ones go straight to Ready, unclear ones to MVP Backlog so refine asks you. Fix tasks run before the others. With more than one app, start the message with the app's name (`Questward: the logo is too big`); devloop asks if you don't.
3. **Refine** (up to 3 per run). MVP Backlog tasks where you have the last word, or nobody has commented. Claude reads the repo read-only and writes the spec: context, acceptance criteria, implementation notes, test plan, dependencies, out of scope, size. devloop writes it into the task description and keeps your original text under `## Original request`. Fully specified → Ready. Something unknown → a comment with numbered questions, each with a suggested default, also sent on Telegram; the task stays in MVP Backlog.
4. **Implement** (build and `all`, 1 per cycle). Ready tasks whose `## Dependencies` are done, including tasks refined a moment ago. For each:
   1. **Code.** A fresh worktree off `develop` (created from `main` the first time). Claude edits and runs the repo's tests, and adds any product decision the task settles (a flow, a rule, the data model, copy, an answer you gave) to `docs/prd.md`. devloop commits.
   2. **Review passes.** Separate, fresh, read-only Claude sessions read the diff against `develop`, the spec, `CLAUDE.md` and `REVIEW.md`, each with its own checklist, and return findings by severity:
      - **QE** (always): acceptance criteria, bugs and edge cases, real tests, nothing weakened, scope creep, and `docs/prd.md` updated with the decisions the change makes (missing ones are a medium finding, so the fix adds them).
      - **prodsec** (always): auth and authorization, injection, SSRF, secrets, new dependencies, changed scripts.
      - **devops** (when `package.json`, a lockfile, Docker, Vercel or Next config, migrations or SQL change): still builds and deploys, env vars documented, migrations safe.
      - **UX** (when `.tsx`/`.jsx`/CSS or `components/`, `pages/`, `styles/`, `public/` change): existing components, loading/empty/error states, accessibility, mobile.

      They can read and run `git diff/log/show`, but they can't edit anything. Pick the passes with `devloop_review_passes`.
   3. **Fix, then review again.** If any pass finds a medium or high problem, another fresh session fixes all the findings, devloop commits the fix, and every pass reviews the new commit. Up to `devloop_max_review_rounds` fixes (default 2), so the last commit is always reviewed. Findings still open after the last fix leave the review at "changes requested".
   4. **Draft PR.** devloop pushes the task's branch (like `feat/B003-quest-and-stage-editor`) and opens a **draft** PR into `develop`. The description holds what was built, an **Automated review** section (each round, the commit it reviewed, which passes ran and what each said, the findings, and what the fix did) and a **Verification** section with the commit and the review verdict. The task moves to Review with the PR link as a comment.
   5. **CI.** Each later cycle reads the CI results on the PR's commit. See "Verification" below.

   A review pass that fails is retried once. If it fails again, that round is incomplete: the PR still opens, as a blocked draft, and says which pass didn't finish. The others don't stand in for it.

## Branch names

A task's branch is named from its title: `B003 · Build the quest and stage editor` becomes `feat/B003-quest-and-stage-editor`. A leading code like `B003` is kept, leading filler words (Build, Add, Implement, the...) are dropped, and the slug is capped at about 40 characters. Fix tasks that triage makes (`fix: ...`) get `fix/`. A task without a code gets its Todoist id on the end (`feat/add-login-<id>`) so two tasks never share a branch.

The name is fixed in `state.json` (`_branches`) when work starts, so renaming the task later doesn't orphan its PR. PRs opened before this change keep `claude/task-<id>`: sync looks there when the new name has no PR.

## Verification

devloop doesn't take Claude's word for anything. A Claude run counts only if it exited 0, Claude Code didn't report an error, and it wrote its `result.json` during that run. A "done" from a run that then crashed is a failure.

A PR becomes **ready for review** only when both of these hold for the exact commit at the head of the PR:

1. **The automated review approved that commit.** Every pass the change needs finished, the last round reviewed this commit (not an earlier one), and no medium or high finding is open.
2. **The repo's own CI passed on that commit.** devloop reads the check runs and commit statuses GitHub has for the commit. `devloop_required_checks` names the ones that must pass (default `["Tests passed"]`, the gate job in Questward's `tests.yml`); an app can set its own `required_checks` in `apps.toml`. An empty list means every check on the commit must pass and at least one must run. Lint, typecheck, tests and build belong in that CI, which lives in `.github/`, and Claude can't edit that folder.

Otherwise the PR stays a draft, gets the `devloop: blocked` label, and devloop says why on the PR, on the task and on Telegram:

| Blocked because | What it means |
|---|---|
| the review is incomplete | a pass failed twice |
| the review is missing | no review ran, or a pass the change needs didn't run |
| changes requested | findings were still open after the last fix |
| stale | someone pushed to the branch after devloop reviewed it, so the new commit was neither reviewed nor verified |
| CI failed | a required check failed on the commit |
| CI never reported, or still running | nothing passed within `devloop_checks_timeout_min` (60) |

A blocked PR is yours: fix it and mark it ready yourself, or close it and move the task to Ready to have devloop implement it again. GitHub can't merge a draft, so nothing unverified can be merged by accident. The morning summary lists drafts, verified PRs and blocked PRs separately.

**Require passing checks on `develop` too**, so a PR you mark ready by hand still can't merge on red. 🌐 In the browser: the app repo → Settings → Branches (or Rules → Rulesets) → a rule for `develop` → **Require status checks to pass**, add `Tests passed`, and tick **Require branches to be up to date**. Do the same for `main`.

**Local model.** With `devloop_ollama_url` and `devloop_ollama_model` set, the review passes and triage run on Ollama (through its Anthropic-compatible API), and so do the first coding try and its fixes for size-S tasks (`## Size` in the spec). If Ollama is down or a local run fails, Claude does it: a review or triage right away, a coding try on the next cycle. Each run folder's `backend.txt` says which one ran.

**Usage limits.** When a Claude run is refused for a usage or rate limit, nothing is marked failed. The task goes back to where it was, devloop stops for that run, and the next one tries again. Work already committed is kept: a coding run carries on from it, and a review picks up at the review. Editing the task's description starts it over.

Each Claude run is a new session, so the task has to carry everything. If a coding run fails, devloop puts the task back and stops for that run (the build loop waits 30 minutes), which keeps usage limits from draining. After 2 failures it comments with the error and the run folder, sends it on Telegram, and leaves the task in MVP Backlog.

**Dependencies.** Refine writes `todoist:<id>` lines under `## Dependencies`, using ids it is shown for the other tasks on the board. A task is skipped while a dependency is still on the board and is neither in Live Production nor merged into `develop`.

**The PRD grows with the code.** `docs/prd.md` changes in the same PR as the code it describes, so the PRD on `develop` matches what's built, and every later refine and coding run reads it. Refine stays read-only and never edits it. The fewer gaps the PRD has, the fewer questions refine asks.

Subtasks are ignored. Put what a task needs in its own description.

## Alerts

Telegram is for things you can act on. devloop sends these, and nothing about routine progress (that is the morning summary and the Todoist comments):

| Message | When | What you do |
|---|---|---|
| **Ready to test: task** with the preview URL and the PR | The PR is verified (review approved, CI passed) **and** GitHub has a successful preview deployment for that exact head commit. | Try the preview, review the PR. |
| **Needs you: preview failed** / **no preview appeared** | The preview deployment for that commit failed, or none showed up within `preview_timeout_min` (30). | Fix the deploy, or review from the PR. |
| **Live in production: commit `abc123def456`** with the task titles and URL | A production deployment of that commit succeeded and it contains the tasks' merge commits. One message per deployed commit, however many tasks it carries. The tasks move to Live Production. | Nothing. It is done. |
| **Needs you: the production deployment of commit … failed** | A production deployment of a commit that contains a merged task failed. Once per commit. A later successful deployment of the change goes live as above. | Look at the deploy log. |
| **Needs you: … no successful production deployment** | On `main` for `production_deploy_timeout_min` (30) with no successful deployment. Once per task. | Check that Vercel (or whatever deploys) is connected and building `main`. |
| **Needs you: PR blocked**, **I gave up on …**, and the questions | The PR could not be verified, a task failed twice, or refine/implement needs an answer. | The message says what. |

The answers to your own Telegram messages ("Got it", "Noted", "Your feedback is now … fix tasks") are replies, not alerts, and are unchanged.

**How devloop knows.** It polls GitHub outbound, from the `inbox` timer (every 15 minutes) and during each build cycle. Nothing listens for webhooks, so n8n and the box stay behind Tailscale. Vercel's GitHub integration posts a *deployment* with a status on each commit it builds; devloop reads `/deployments?sha=<commit>` for the exact commit:

- **Preview:** a deployment of the PR's head commit, in any environment other than `production_environment`. Statuses `success` with an `environment_url` is ready; `failure` or `error` is failed. A preview of an earlier commit never counts, and a push to the PR after devloop verified it drops the announcement, because that is no longer the commit devloop checked.
- **Production:** the deployments in `production_environment` (default `Production`). One counts when it succeeded and its commit is the task's merge commit or a descendant of it (GitHub's compare API), so a release that deployed the task's code announces it, and one that only deployed older commits does not.

Per app, in `apps.toml`: `production_environment` (a Vercel monorepo names it like `Production – web`), `require_production_deploy = false` for an app that does not report deployments to GitHub (its tasks then go to Live Production on merge, as before, and devloop does not claim they are deployed), `preview_timeout_min` and `production_deploy_timeout_min`.

If GitHub cannot be reached, devloop tries again on the next poll. If Telegram is down, the alert is sent on the next poll instead of being lost.

**n8n failures** are a separate workflow, `alert-on-error` (see [n8n-workflow.md](n8n-workflow.md)), sent to the same Telegram chat.

## Releasing

1. Review the PR on GitHub. Merge it into `develop` (any merge method).
2. Pull `develop`, run it, check it.
3. Open a PR from `develop` into `main` and merge it with a **merge commit**, not a squash. devloop decides a task is on `main` by asking GitHub whether the PR's merge commit is an ancestor of `main`. A squash-merge of `develop` rewrites the commits, so tasks would stay in Review.
4. Wait for the production deployment. devloop tells you when a deployment of that exact commit succeeded, and moves the tasks to Live Production. See "Alerts".

## Boundaries

- Runs as `devloop_user`, which is the `agent` by default (set it to another name for a separate account, and the users role creates it). The agent has no sudo, but it can reach the vaults and holds SSH keys and a `gh` login, so the service unit hides `vault_root`, `~/.ssh` and `~/.config/gh` from it (`InaccessiblePaths`). devloop also ignores `~/.gitconfig`, and starts Claude without the user settings source, so the agent's own allow rules do not widen what a devloop run may do.
- Claude never gets the GitHub or Todoist tokens. They are root-only files that systemd passes to the service. devloop uses them for git, GitHub and Todoist calls, and starts Claude with a clean environment. Claude writes `result.json`, and devloop does all the writes.
- **git** gets the GitHub token only for clone, fetch and push, and never the path to the token files. Hooks are off, the clone's git config is rewritten before every command, and push runs from the clone, not from the folder Claude edited.
- **Sandbox.** Shell commands, including the app's npm scripts, run in Claude Code's sandbox (`bubblewrap`). They can't read the home folder (so not your Claude login), `/etc/devloop`, the service's credentials or the vaults. They write only to the worktree and a per-task package cache. The network is limited to `sandbox_domains` during implement and fix, and closed otherwise. If the sandbox can't start, the run fails; it never runs without it. Claude's file tools are denied the same places by permission rules.
- Refine runs have no shell: read, search, and write `result.json` only. Review runs can additionally run `git diff`, `log`, `show` and `status`. Implement and fix runs can edit the worktree and run a fixed list of build and test commands (`allowed_bash` in `devloop.py`). devloop refuses any change to `.github/`, `.husky/`, `.git/`, `.claude/`, `CLAUDE.md`, `CODEOWNERS`, `.mcp.json` or `.env*`, at any depth (so `apps/web/.env.local` counts). Triage runs are read-only like refine.
- **Telegram:** only messages from `devloop_telegram_user_id` in `devloop_telegram_chat_id` are read; everything else is dropped. The bot token is a root-only file passed like the others. Claude never sees it.
- **Ollama:** a local run sends the prompt and the files Claude reads to the Ollama host. Keep that host on your tailnet.
- devloop refuses to run if the Todoist project is shared, unless `devloop_trusted_uids` lists who it may take instructions from. Anyone who can comment on a task can steer Claude, so keep the project private to you.
- **What is left.** The sandbox limits shell commands. The Claude process itself runs outside it, and an allowed host such as the npm registry could in principle be used to send data out. A Todoist API token has your whole account's access, since Todoist can't scope tokens. If that worries you, make a separate Todoist account, share only the Questward project with it, use its token, and set `devloop_trusted_uids` to your user id. Scope the GitHub token to the one repo, and rely on the rules on `develop` and `main` as the real gate.
- **Protect both branches** in GitHub (require a PR, require the "Tests passed" check, no force pushes). devloop force-pushes only the branch it made for a task (`feat/<code>-<title>` or `fix/<title>-<id>`, never `develop` or `main`), and it creates `develop` once if it is missing.

## Setup

### 1. GitHub token

Create a **fine-grained** token for the account that will open PRs (your own, or a bot account). Resource owner: `Minimap-Studio`. Repository access: **only** the app repos in `apps.toml` (just `Questward` to start). Permissions: Contents **read and write**, Pull requests **read and write**, Checks **read**, Commit statuses **read**, Deployments **read**, Metadata read. devloop needs Checks and Commit statuses to see CI results on a PR's commit (without them every PR stays a blocked draft), and Deployments to see previews and production deploys (without it there are no "ready to test" or "live" alerts; the summary also shows no preview link). If the organization requires approval for fine-grained tokens, an owner approves it once.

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

### 3b. Telegram (optional)

1. In Telegram, message @BotFather, send `/newbot`, and copy the token.
2. Send your new bot any message, then open `https://api.telegram.org/bot<token>/getUpdates` in a browser. Your chat id is `message.chat.id` and your user id is `message.from.id` (the same number in a private chat).
3. On the server:
   ```bash
   read -rsp 'Telegram token: ' T && printf '%s' "$T" | sudo install -m 600 -o root -g root /dev/stdin /etc/devloop/telegram-token; unset T; echo
   ```
4. Set `devloop_telegram_chat_id` and `devloop_telegram_user_id` in `local.yml`, and re-run the playbook (step 4) so the service picks up the token.

How to use it: **reply** to a question message to answer it ("defaults are fine" works). Any other message is feedback for the next build.

### 3c. Ollama (optional)

On the GPU PC, run Ollama 0.14 or newer, reachable over Tailscale, with a tool-calling model and a context window of 64k or more (Ollama's Claude Code guide uses `qwen3.5`). Set `devloop_ollama_url` (for example `http://<gpu-pc>:11434`) and `devloop_ollama_model`.

### 4. Vars and run

`devloop_apps` in `group_vars/all.yml` already lists the Questward project and repo; it only seeds `/etc/devloop/apps.toml` the first time (see "Changing or adding apps"). Check `devloop_git_name` and `devloop_git_email`, then:
```bash
ansible-playbook site.yml -e @local.yml --tags users,devloop --ask-become-pass
```

### 5. Log Claude in as the devloop user

With the default (`agent`), `claude` is already logged in and there is nothing to do. devloop shares that login and its usage limits with your own sessions. For a separate `devloop_user`:
```bash
sudo -iu <devloop_user> ~/.local/bin/claude
```
Follow the login prompt, then type `/exit`.

### 6. Dry run, then turn it on

```bash
sudo systemctl reset-failed devloop-dryrun 2>/dev/null
sudo systemd-run --unit=devloop-dryrun --wait -p User=agent -p StateDirectory=devloop \
  -p InaccessiblePaths="-/srv/vaults -/home/agent/.ssh -/home/agent/.config/gh" \
  -p LoadCredential=github-token:/etc/devloop/github-token \
  -p LoadCredential=todoist-token:/etc/devloop/todoist-token \
  /usr/local/bin/devloop --dry-run
sudo journalctl -u devloop-dryrun -n 100 --no-pager -o cat
```
Don't add `--pipe`: it fails with `status=208/STDIN`. The output goes to the journal, which the last command shows. It prints the task count per section and what it would do. Add `--mode build` (or `refine`, `summary`) to see one mode; a dry build does one cycle. Delete or move any placeholder tasks out of MVP Backlog first, because devloop will try to refine every task there. Then set `start_devloop: true` in `local.yml` and re-run `--tags devloop`.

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
base_branch = "develop"                    # optional: base_branch, trusted_uids, extra_context, max_review_rounds, required_checks, [apps.sections]
required_checks = ["Tests passed"]         # optional: the CI checks that must pass before a PR is ready for review
```

- Entries run in order on each run or build cycle, one after another. A bad entry (typo, shared project, unknown repo) is logged, the others still run, and the unit ends as failed so `systemctl status 'devloop@*'` shows it.
- If Claude fails (for example a usage limit), devloop stops there and leaves the remaining apps for the next run.
- The GitHub token has to cover every repo in the file. For a fine-grained token, edit its repository list on GitHub; no change on the server. The Todoist token already covers all your projects.
- Each app needs the same sections (`MVP Backlog`, `Ready`, `In Progress`, `Review`, `Live Production`), or its own names under `[apps.sections]`. Each repo needs its own `CLAUDE.md`, tests and branch rules.
- Without `apps.toml`, devloop falls back to `todoist_project_id` and `repo` in `config.toml`.
- Check an edit without changing anything: `sudo systemctl start devloop@all` does a real run, so use the dry run in step 6 instead.
- With more than one app, start Telegram feedback with the app's `name`.

## Day to day

- Start a mode now: `sudo systemctl start devloop@all` (one pass of everything), or `devloop@refine`, `devloop@build`, `devloop@summary`, `devloop@inbox`. `build` runs until 7 AM; stop it with `sudo systemctl stop devloop@build`.
- Schedule: `systemctl list-timers 'devloop-*'`
- Log: `journalctl -u 'devloop@*' -n 100`
- Each Claude run's prompt, output and result (code, each review pass and fix session get a folder): `/var/lib/devloop/runs/` (kept 30 days)
- Pause: `sudo systemctl stop 'devloop-*.timer'`, or set `start_devloop: false` in `local.yml` and re-run `--tags devloop`.
- Answering a question: add a comment on the task, or reply to the Telegram message. Nothing else.
- Sending a task back for more work: move it to MVP Backlog and add a comment (even "go"), since devloop waits while its own comment is the newest.
- Throughput: at most 1 implement and 3 refines per 10-minute build cycle (`devloop_max_*`). One implement is up to 15 Claude sessions, more when a pass is retried (code, then up to 3 rounds of 2 to 4 review passes with 2 fixes between them), and the usage limits are shared with your own Claude use. Lower `devloop_max_review_rounds` to 1, trim `devloop_review_passes`, or point reviews at Ollama to cut that. Watch the first few summaries to see how much fits in a night.

## Not verified

- **Deployments on GitHub.** The alerts need Vercel's GitHub integration to post deployments and statuses, which is its default for a connected repo. Check once, on your PC: `gh api "repos/Minimap-Studio/Questward/deployments?per_page=5"` should list `Preview` and `Production` deployments with the commit `sha`. If the environment names differ, set `production_environment`; if nothing is listed, set `require_production_deploy = false` for the app and expect "no preview appeared" messages. The token needs the **Deployments: read** permission (see Setup, step 1); add it to an existing token on GitHub, no change on the server.
- **The alert logic ran against fakes** only (`DeploymentReading` and `Alerts` in the tests): the response shapes follow GitHub's documented deployments and statuses API. The compare call for a deployed sha uses the same endpoint as the release check.

The test ran devloop against a fake Todoist, a fake GitHub, a local git remote and stand-in `claude` sessions, and covered refine, ask and reply, code, review, fix, a crashing review session, dependencies, merge into `develop`, release to `main`, closed PR and repeated failure. It has not run against real Todoist, GitHub or Claude Code. Check these on the first real run:
- The Todoist calls match the API v1 docs (`/api/v1`): `POST /tasks/{id}/move` with `section_id`, `POST /comments`, the `results`/`next_cursor` paging, and an `is_shared` field on the project. If devloop exits with an HTTP 4xx, the first line of the error says which call.
- The GitHub compare call (`/compare/main...<sha>`, status `behind` or `identical`) is what marks a task as released.
- The `claude` flags: `--tools`, `--allowedTools`, `--disallowedTools`, `--permission-mode dontAsk`, `--strict-mcp-config`. They match the flags `brain-run` uses. The review run is the first to give Claude `Bash` with only read-only `git` patterns, so check that `git diff` works there.
- That a fine-grained token can open PRs and push branches on Questward.
- **The sandbox with a real run.** It has not run yet: `bubblewrap` wasn't installed when this was written. On the first implement, check the run folder (`claude.json`, `claude.err`) for blocked commands. A host that npm or a test needs goes in `sandbox_domains` for that app in `apps.toml` (the list replaces the default one in `devloop.py`). Check too that no stray empty dotfiles end up in the PR.
- **The usage-limit message.** The docs don't say what headless output looks like at a subscription limit. devloop matches HTTP 429/529 and the documented "You've hit your … limit" text. If a limit still shows up as a failure, copy `claude.json` from the run folder into an issue.
- The schedule, Telegram polling, feedback triage, the review passes and the Ollama fallback ran only against fakes (`roles/devloop/tests/`, `python3 -m unittest discover -s apc-homelab/roles/devloop/tests`). The test for the `claude` command line uses a stand-in binary.
- Claude Code against Ollama with `-p` and tool use: Ollama documents interactive use; headless use is expected to work but is not documented.
- Todoist `POST /tasks` with `project_id` and `section_id`, which triage uses to add fix tasks.
- The verification gate against real GitHub: opening a PR as a draft (`"draft": true`), the GraphQL `markPullRequestReadyForReview` and `convertPullRequestToDraft` calls, reading `/commits/<sha>/check-runs` and `/status` with a fine-grained token, and adding the `devloop: blocked` label. The response shapes of the two reads were checked against this repo's runs; the rest ran against fakes.
- That `npm ci` and the test commands in `allowed_bash` are enough for your apps. Add patterns to `DEFAULTS["allowed_bash"]` in `devloop.py` if Claude reports a blocked command.

## Preview QA

After CI passes, the next build cycle tests the PR's Vercel preview, signed in as a test user, in two steps:

1. **Browser check** (no Claude). It opens `/dashboard` and every same-site page linked from it, and fails on a server error (any 5xx), a failed Supabase request, an uncaught page error, a page that answers 4xx, or error text such as "Could not load". It only loads pages; it clicks nothing.
2. **QA session** (only when step 1 is clean). A separate Claude session uses the app in a browser against the task's spec. It has the browser and nothing else.

The full report is a comment on the Todoist task (the PR only says passed or blocked, since it may be public). A medium or high problem gets one fix session with the usual review, then CI and QA again. A second failure blocks the PR. Only PRs devloop opened and verified are tested.

It is off until you do all of this:

1. **A database.** A separate test project is safest. To use the live one during development, set `allow_production_db = true` below. The test user's records stay in it, and the QA session is told to change only records named "QA...", which is an instruction rather than a guarantee; row-level security is what keeps it out of other users' data. With a shared database, a PR that adds a migration can fail because the migration is not applied yet: devloop reports that and does not try to fix it.
2. **A test user** in that project with an email and password (Supabase dashboard, Authentication, Add user, auto-confirm). The app needs no password form: devloop signs in and sets the session cookie.
3. **The Vercel bypass secret** (project, Deployment Protection, Protection Bypass for Automation).
4. On the server, as root, put the two secrets in `/etc/devloop/qa-password` and `/etc/devloop/qa-vercel-bypass` (mode 0600).
5. Set `devloop_qa: true` in `local.yml` and run the playbook with `-e @local.yml`. It installs the Playwright MCP server, Chromium and the libraries Chromium needs on RHEL (which Playwright does not officially support).
6. Add this under the app's entry in `/etc/devloop/apps.toml`:

```toml
[apps.qa]
supabase_url = "https://<ref>.supabase.co"
anon_key = "<that project's anon key>"
email = "qa@example.com"
preview_host_suffix = "-<your vercel team slug>.vercel.app"
production_supabase_ref = "<production ref>"
# allow_production_db = true            # supabase_url may be the production project
# paths = ["/dashboard"]                # where the browser check starts
# journeys = "Optional extra journeys to run on every PR."
```

The browser runs outside Claude's sandbox and can reach the internet.
