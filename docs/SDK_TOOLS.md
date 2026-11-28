# Own tools for CarlEgid in any language (MCP)

CarlEgid's agent uses tools written by the owner through the Model Context Protocol: each tool is a program of its
own (an MCP server), so an error there cannot break the engine, and CarlEgid applies to its tools the same
permission rules as to every MCP tool (every call asks unless an allow rule says otherwise).

For Python and TypeScript, `carlegid-sdk tool new <name> --lang python|typescript` writes the skeleton, its test and
its instructions (integrations/python-client/README.md, "Own tools"). Any other language with an MCP library works
the same way; this page is the short version.

## 1. What the program must do

- Speak MCP over **stdio**: read one JSON-RPC message per line on stdin, write one answer per line on stdout, and
  nothing else on stdout (diagnostics go to stderr). Over **HTTP** (Streamable HTTP) works too, for a server you keep
  running yourself.
- Answer `initialize` (protocol version, `capabilities: {"tools": {}}`, `serverInfo`), `tools/list` (name,
  description, JSON schema of the arguments) and `tools/call` (a result `{"content": [{"type": "text", "text":
  ...}], "isError": false}`; a failure of the tool is `isError: true`, not a crash). Ignore notifications (no `id`),
  and answer an unknown method with the JSON-RPC error -32601.
- Read secrets from environment variables, never from the arguments.

The official MCP libraries do all of that: use the one of your language (list: modelcontextprotocol.io, "SDKs":
C#, Go, Java, Kotlin, PHP, Ruby, Rust, Swift, ...). Installing a library is the owner's choice: CarlEgid's own
commands never install one.

## 2. The manifest

Put a `carlegid-tool.json` in the tool's folder, so `carlegid-sdk tool register` knows how to start it:

```json
{"name": "wordcount", "language": "go", "transport": "stdio", "command": "./wordcount", "args": [],
 "build": "go build -o wordcount ."}
```

`command` and `args` are as you would type them in the tool's folder: arguments naming a file of the folder (it
exists, or it is a script such as `dist/server.js`) are made absolute when registered; `build` is only shown when
the program is missing. `env` (an object) adds environment variables; `${VAR}` takes one of the engine's.

## 3. Register it

```bash
carlegid-sdk tool register ./wordcount --project ~/my-project    # stdio: into ~/my-project/.mcp.json, approved by you
carlegid-sdk tool register ./wordcount --url http://127.0.0.1:9000/mcp   # HTTP: a connector of every chat
```

The stdio form is the project's `.mcp.json` (Claude Code's format) plus your approval of its server list, recorded
through the engine (the same approval CarlEgid's chat asks): the tools are offered in the chats of that folder,
started at their first call, every call asks, and any change of the file asks the approval again. Without the SDK,
write the `.mcp.json` entry yourself (`{"mcpServers": {"wordcount": {"command": "/abs/path/wordcount", "args": []}}}`)
and approve it in the chat's dialog the next time you open that folder. The HTTP form is the "Remote MCP server"
entry of Settings > Connectors. Its tools are named `mcp__<connector>__<tool>` in permission rules.

## 4. Test it

Test the tool's logic directly, then one stdio round trip as CarlEgid does it: start the program, send
`initialize`, the `notifications/initialized` notification and `tools/list`, and check the answers (the generated
Python and TypeScript tests do exactly this). For a server registered with `--url`, Settings > Connectors >
Diagnose shows the handshake, the tool list and the timing.
