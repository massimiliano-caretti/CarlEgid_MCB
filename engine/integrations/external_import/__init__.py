"""
One-shot import of the owner's Claude Code and Cursor setup (Settings > Import from Claude Code / Cursor).

preview.py reads the home folder's files and builds a PREVIEW of what would change, group by group; nothing is
written until the owner confirms a group (apply_group), and then only that group, exactly as previewed:
  permissions   ~/.claude/settings.json "permissions" -> agent.permission_rules in config/settings.local.yaml
                (local_settings.py; never the versioned settings.yaml)
  mcp           ~/.claude.json and ~/.cursor/mcp.json "mcpServers" -> connectors added DISABLED (mcp_servers.py);
                each one starts only after the owner enables it
  instructions  Cursor's user rules (~/.cursor/rules/*.mdc|*.md, ~/.cursorrules) -> appended to the permanent
                instructions
Shown only, never enabled or copied: the hooks of ~/.claude/settings.json, ~/.claude/agents, ~/.claude/commands,
~/.claude/skills and ~/.claude/CLAUDE.md (CarlEgid reads those folders and that file itself).

The chat history has its own preview (history.py): every Claude Code transcript (claude_history.py) and Cursor chat
(cursor_history.py) with its project, dates and message count; the owner ticks the sessions and only those become
CarlEgid chats (text only, never run), each one once (engine/storage/conversation_import.py).
"""
