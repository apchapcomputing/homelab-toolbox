# agent-tooling

The one place for the skills, subagents and MCP server configs I use with Claude, and the record of where each one is installed.
This folder is the source of truth: edit a skill here, then install or upload it.

```
agent-tooling/
├── skills/<name>/SKILL.md   skills I wrote (never copies of Anthropic's or anyone else's)
├── agents/<name>.md         Claude Code subagent definitions
├── mcp/servers.md           every MCP server: what it is for, who uses it, how it signs in
├── mcp/<name>.mcp.json      configs, with secrets as ${ENV_VAR} only
└── scripts/
    ├── install-skills.sh    links skills into ~/.claude/skills (Claude Code)
    └── package-skills.sh    zips a skill for upload to claude.ai
```

**This repo is public.** No tokens, keys, private hostnames or vault contents in any file here.
A skill that only makes sense with private data belongs in the vault, not here.

## Skills

| Skill | What it does | Installed in |
|---|---|---|
| _none yet_ | | |

"Installed in" is any of: **claude.ai** (uploaded in Settings → Capabilities), **Claude Code** (`~/.claude/skills` on a machine, named), **homelab agent**, **devloop**.
A skill uploaded to claude.ai is a copy: after editing it here, run `package-skills.sh` and upload the zip again.

### Add a skill

1. Make `skills/<name>/SKILL.md` with `name` and `description` front matter. `<name>` is lowercase with hyphens and matches the `name` field. Supporting files go next to it.
2. Add a row to the table above.
3. Install it where you use it:
   - Claude Code: `agent-tooling/scripts/install-skills.sh` (links every skill; re-run after adding one).
   - claude.ai: `agent-tooling/scripts/package-skills.sh <name>`, then upload the zip.

## Subagents

| Agent | What it does | Installed in |
|---|---|---|
| _none yet_ | | |

Claude Code reads subagents from `~/.claude/agents/` or a repo's `.claude/agents/`. Copy or link the file there.

## MCP servers

See [mcp/servers.md](mcp/servers.md).
