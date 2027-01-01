# MCP: CarlEgid as a server and as a client

**The idea.** The Model Context Protocol (MCP) lets an AI client call tools that another program offers. CarlEgid
works on both sides:

- **as an MCP server** (`carlegid mcp-serve`): another agent (Claude Code, Claude Desktop, an editor, your own MCP
  client) calls a chosen subset of CarlEgid's tools, under CarlEgid's permission rules;
- **as an MCP client** (connectors): the tools of MCP servers you configure become tools of CarlEgid's own agent.

How far the server goes: it is a separate process started by the client (stdio) or by you (local HTTP), written with
the Python standard library (`integrations/cli/carlegid_cli/mcp_serve.py`). It does not contain the tools: every call
is forwarded to the **running engine** through two owner-only routes (`engine/integrations/mcp_server.py`,
`/api/mcp-serve/*`). With the engine stopped, the MCP server has nothing to offer.

## Minimal example: give CarlEgid's tools to an MCP client

The client's configuration (Claude Desktop, Claude Code `.mcp.json`, or any client that starts stdio servers):

```json
{ "mcpServers": { "carlegid": { "command": "carlegid", "args": ["mcp-serve", "--folder", "/path/to/project"] } } }
```

The client then sees, by default, a read-only set: `read_file`, `list_directory`, `find_files`, `search_code`,
`file_outline`, `inspect_file`, `git_status`, `git_diff`, `git_log`, `search_documents`, `chart_check`, `pdf_info`. A tool that can change
something is offered only when it is also named in `integrations.mcp_serve.allow_modifying`.

Every call runs through the same path as a chat turn: argument check against the tool's schema (always strict for
MCP), permission policy, path rules, the destructive and deletion guards, secret masking and a line in the action
log. A permission question is sent to the client as an MCP elicitation; a client that cannot answer, or no answer,
is a refusal.

## Minimal example: over local HTTP

```yaml
# config/settings.local.yaml
integrations:
  mcp_serve:
    http: true             # http://127.0.0.1:8789/mcp, loopback only unless http_allow_network is true
```

```bash
carlegid mcp-serve --http --folder ~/project
claude mcp add --transport http carlegid http://127.0.0.1:8789/mcp --header "Authorization: Bearer gk_..."
```

The key is one of your API keys (Settings > Integrations > API keys, scope `full` or `read_only`). OAuth sign-in is
available with `http_oauth: true` ([docs/CLIENTS.md](../CLIENTS.md), "Signing in with OAuth").

## Minimal example: give an MCP server's tools to CarlEgid

```yaml
# config/settings.local.yaml
mcp_servers:
  filesystem:
    enabled: true
    command: npx
    args: ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"]
    permission: ask
```

Or from a terminal: `carlegid mcp add ...` / `carlegid mcp list` (like `claude mcp`), or Settings > Connectors. A
project's `.mcp.json` (Claude Code's format) is offered too, after you approve its server list. Remote tools are
marked "[From MCP server ...]", always count as tools that can change files, and ask before each call unless an allow
rule says otherwise.

## Reference

| Setting (`integrations.mcp_serve`) | Default | Meaning |
|---|---|---|
| `tools` | `[]` | names to offer; empty = the read-only set above |
| `allow_modifying` | `[]` | tools that can change something, offered only when also named here |
| `ask_agent` | `false` | also offer `ask_agent(agent, task)`: one of your custom agents works on the task |
| `prompts` | `true` | your saved prompts and custom agents as MCP prompts |
| `revision_2026` | `true` | also speak the stateless revision 2026-07-28 next to 2024-11-05 ... 2025-11-25 |
| `http`, `http_host`, `http_port` | `false`, `127.0.0.1`, `8789` | the Streamable HTTP transport |

Long jobs (a fine-tuning run started through `finetune_run`) answer with a job handle, or as an MCP task for clients
that declare the tasks extension; results come back as resource links, never as model weights. Details:
[docs/CLIENTS.md](../CLIENTS.md) ("Any MCP client"), [docs/TOOL_MODEL.md](../TOOL_MODEL.md) (the one tool
model, shaped like the MCP descriptor), your own tools as MCP servers in any language: [docs/SDK_TOOLS.md](../SDK_TOOLS.md).
