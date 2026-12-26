# homelab-toolbox

Config and starter kits I use for my homelab and AI-assisted development. Each folder is self-contained, with its own README.

| Folder | What it is |
|---|---|
| [`apc-homelab/`](apc-homelab/) | Ansible roles and Podman Quadlet files for `rhel10-dell`, a RHEL laptop server: n8n, Postgres, Whisper and the fetcher in a rootless pod, Tailscale, Obsidian Sync, a sandboxed Claude Code agent that processes notes into the Obsidian vaults, and devloop, which builds apps from Todoist tasks. Docs are in [`apc-homelab/docs/`](apc-homelab/docs/). |
| [`app-template/`](app-template/) | What to copy into a new app repo so devloop can work on it: `CLAUDE.md`, CI with the `Tests passed` check, PR template, `CODEOWNERS`, and the setup checklist. |
| [`agent-tooling/`](agent-tooling/) | Skills, subagents and MCP server configs I use with Claude, and where each one is installed. |

Hostnames, tailnet names and repo URLs in these files are placeholders (`your-tailnet.ts.net`, `youruser/your-vault.git`). Replace them with your own.

The workflows under `app-template/.github/` are templates and do not run in this repo. They only take effect once copied into a repo's own `.github/` folder.

## Where things go

- Code and docs for something that runs on the homelab: `apc-homelab/`, as a role, with its doc in `apc-homelab/docs/`.
- Files every app repo needs: `app-template/`.
- A skill, subagent or MCP config: `agent-tooling/`.
- An app itself: its own repo, never a folder here.

No new top-level folder without a row in the table above.
