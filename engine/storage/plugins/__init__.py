"""
Plugins in Claude Code's format, the stored side: reading a plugin folder and keeping the record of the installed ones.

    <plugin>/.claude-plugin/plugin.json   {"name", "version", "description", "author", ...}; optional component paths
    <plugin>/commands/*.md                 file commands, offered as /<plugin>:<command>
    <plugin>/agents/*.md                   agent files, named <plugin>:<agent>
    <plugin>/skills/<name>/SKILL.md        portable skills, named <plugin>:<skill>
    <plugin>/hooks/hooks.json              {"hooks": {...}}: the shape of .claude/settings.json "hooks"
    <plugin>/.mcp.json                     {"mcpServers": {...}}: the shape of a project's .mcp.json

manifest.py reads a folder (no symbolic links, no path leaving it, bounded sizes) and its content digest; registry.py
keeps data/plugins/registry.json (what is installed, enabled, and the owner's consent per group, bound to the
digest) and lists the active plugins the loaders read (file commands, skills, agents, hooks, MCP servers).
Installing, updating and removing them is engine/integrations/plugins/.
"""
