"""
Claude Code-compatible plugins: installing them (owner only, a preview and an explicit confirmation first) and giving
their contributions to CarlEgid's existing loaders.

Formats (Claude Code's): a plugin is a folder with .claude-plugin/plugin.json and optional commands/, agents/,
skills/, hooks/hooks.json and .mcp.json; a marketplace is a folder or git repository whose
.claude-plugin/marketplace.json lists plugins ({name, source, description, version}; source: a relative folder,
{"source": "github", "repo"}, {"source": "url" | "git", "url"} or an https URL). Reading: engine/storage/plugins/.

Consent:
  - installing (installing.py) is preview -> confirmation with the preview's digest; nothing of the plugin runs;
  - an enabled plugin's commands (/<plugin>:<command>), skills (<plugin>:<skill>) and agents (<plugin>:<agent>)
    join the file commands, the skill library and the agent library;
  - its hooks and its MCP servers stay OFF until the owner approves each group for the plugin's exact files (the
    record keeps the digest approved): an update or an edit of any file asks again. Approved hooks still go through
    the hooks' own run_shell permission; approved servers start on demand and every call asks (mcp_servers.py);
  - network users never reach any of it (the routes are owner only; the loaders skip restricted turns).
CarlEgid's .carlegid.zip packages ship commands and hooks through a plugin of the package (packages/plugin_items.py).
"""
