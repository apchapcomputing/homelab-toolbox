# app-template

What to copy into a new Minimap Studio app repo so [devloop](../apc-homelab/docs/devloop.md) can work on it.
devloop does the work. This folder only holds the files each app repo needs to have.

| File | Job |
|---|---|
| `CLAUDE.md` | Rules for every Claude run in the repo. Fill in the TODO lines. |
| `.github/workflows/ci.yml` | lint, typecheck, test, build. Its job is named `Tests passed`, the check devloop waits for before a PR is ready for review. |
| `.github/pull_request_template.md` | Risk checklist for when you open a PR by hand. devloop writes its own description. |
| `.github/CODEOWNERS` | You own everything, especially `.github/`, `CLAUDE.md` and migrations. |

devloop refuses any change to `.github/`, `CLAUDE.md`, `CODEOWNERS`, `.mcp.json` and `.env*`, so these files stay as you wrote them.

## New app checklist

1. Copy everything in this folder (including the hidden `.github/`) into the new repo, then fill in the TODO lines in `CLAUDE.md`.
2. Add a Claude PR review workflow. Copy `claude-pr-review.yml` and `REVIEW.md` from newsletter2paper, and make it run on PRs into `develop` as well as `main`.
3. Create a `develop` branch from `main`. devloop creates it if it is missing, but branch rules need it to exist.
4. Branch rules on `develop` and `main`: require a PR, require the `Tests passed` check and up-to-date branches, block force pushes and deletions, no bypass for apps or Actions.
5. Actions settings: default workflow permissions read-only. Require approval for workflows from outside collaborators.
6. Vercel: connect the repo. Previews use dev keys for Supabase, PostHog, Resend and Sanity. Never put production keys in the Preview environment.
7. Supabase: a dev project or branch for previews. You apply production migrations yourself.
8. CI env: `ci.yml` has no secrets. If `npm run build` needs public env values, add dummy ones under `env:`.
9. Todoist: a project with the sections `MVP Backlog`, `Ready`, `In Progress`, `Review` and `Live Production`.
10. Add the app to `/etc/devloop/apps.toml` on the homelab and add the repo to devloop's GitHub token. See [Changing or adding apps](../apc-homelab/docs/devloop.md#changing-or-adding-apps).
11. Write `docs/prd.md`. Refine and coding runs read it, and the fewer gaps it has, the fewer questions devloop asks.

## Releasing

Merge devloop's PRs into `develop`. To release, open a PR from `develop` into `main` and merge it with a **merge commit**, not a squash: devloop moves tasks to Live Production by checking that their commits are on `main`.
