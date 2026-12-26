# MCP servers

Every MCP server I use, wherever it is configured. Add a row when you connect one, and remove it when you disconnect it.

| Server | What it is for | Used by | Configured in | Signs in with |
|---|---|---|---|---|
| Playwright (`@playwright/mcp`) | Browser checks of PR previews | devloop preview QA | `apc-homelab/roles/devloop` (installed by Ansible, version pinned in `tasks/main.yml`; devloop writes the per-run `mcp.json`) | nothing |

**Used by** is any of: claude.ai (connector), Claude Code on a named machine, homelab agent, devloop, n8n.
**Signs in with** names the kind of credential (OAuth, API token in an env var) and where it is stored, never the value.

## Rules

- Headless runs on the homelab (`brain-run` jobs, vault review, devloop) use `--strict-mcp-config`, so they only ever see the servers their own config names. Adding a server here does not give it to them.
- A config file in this folder references secrets as `${ENV_VAR}`. The value lives in the environment of whoever runs it.
- Pin versions (`@playwright/mcp@0.0.88`, not `@latest`) for anything a headless run uses.
