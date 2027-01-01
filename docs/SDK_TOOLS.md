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

## 5. Measure a turn: TurnResult

A benchmark or a script that needs more than the answer reads the turn's `TurnResult`
(integrations/python-client/carlegid_sdk/turn_result.py), built from the turn's stream and the engine's own record
of it (the Run page, `GET /api/runs/{chat}/run/{run}`, and the trace list, `GET /api/traces/{chat}`):

```python
from carlegid_sdk import CarlEgidClient, CarlEgidOptions

async with CarlEgidClient(CarlEgidOptions(cwd="~/project", permission_mode="accept_edits")) as client:
    result = await client.measure("Make the failing test pass")
    result.files_changed      # ["calc.py"]
    result.diff               # the turn's patches, one unified diff after another
    result.tests              # the last test run: {"command": "pytest -q", "passed": 4, "failed": 0, "ok": True}
    result.resources          # {"wall_s", "prompt_tokens", "eval_tokens", "model_seconds", "peak_vram_mb"}
    result.traces, result.events, result.run   # trace file names, the raw events, the Run page
```

| Field | From | When the engine did not report it |
|---|---|---|
| `text`, `error` | the stream (as `ResultMessage`) | `""`, `None` |
| `run_id`, `status` | the chat's last run recorded by the task store | `None` |
| `files_changed` | the run state's `files_changed`, else the paths of its patch events | `[]` |
| `diff` | the run timeline's `patch` events | `""` |
| `tests`, `test_runs` | the run timeline's `test` events (command, passed, failed, ok) | `None`, `[]` |
| `resources` tokens / model seconds | the run summary when it recorded model calls, else the stream's activity numbers | `None`, never 0 |
| `resources.peak_vram_mb` | the caller (`measure(prompt, peak_vram_mb=...)`): the engine does not send it | `None` |
| `traces` | `GET /api/traces/{chat}`; `turn_result.trace_file()` reads one as bytes | `None` |

`turn_result.collect(transport, chat_id, events)` builds the same result for a turn read some other way. The coding
benchmark uses it with `python scripts/bench/run_coding_bench.py --transport sdk`: the same rows as the default
httpx transport (tests/tooling/test_bench_transports.py), plus a `turn.json` with the `TurnResult` in each task's
artifacts.
