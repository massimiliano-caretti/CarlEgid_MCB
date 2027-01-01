# carlegid-sdk (carlegid_sdk and carlegid_client)

One distribution, **carlegid-sdk** (the old name carlegid-client stays as an alias), with two packages, standard
library only, Python 3.10+:

- `carlegid_client`: a small client of CarlEgid's HTTP API, the same routes the web interface and the `carlegid`
  command use (below, "carlegid_client");
- `carlegid_sdk`: CarlEgid from scripts, other projects, folders and notebooks: typed messages, sessions, the
  permission callback, custom tools in Python, structured answers (next section; the design is docs/SDK_PLAN.md),
  and `carlegid_sdk.graph`: graphs of steps over turns, recipes and tools, with a checkpoint after every step,
  resume after a crash and pauses the owner decides in a CarlEgid permission dialog (docs/GRAPH_API.md).

Every call of both goes through the engine's HTTP API: permissions, sandbox, network gate and confirmations stay
the engine's.

carlegid-sdk is at **1.2.0** and follows semantic versioning (below, "Versioning"). Ready-to-run examples (run a
task, stream events, approve a permission step, batch): [EXAMPLES.md](EXAMPLES.md).

## Install

Nothing to download: use the folder directly, or install it into your own environment from this folder.

```bash
PYTHONPATH=integrations/python-client python my_script.py
# or, in your virtual environment:
pip install ./integrations/python-client
# the old distribution name too (an alias with no code of its own):
pip install ./integrations/python-client ./integrations/python-client/carlegid-client-alias
```

Installed, it gives the `carlegid-sdk` command (own tools, below); without installing, `python -m carlegid_sdk`.

## Use

```python
from carlegid_client import CarlEgidClient

client = CarlEgidClient()                  # this computer's engine, https then http (CARLEGID_URL / CARLEGID_TOKEN if set)
client.login("username", "password")       # accounts are mandatory: once, when no token is given (code="123456"
                                           # when it answers {"totp_required": True})
print(client.health())

answer = client.ask("Summarise the file notes.md", computer_access=True)
print(answer.text)                         # the answer
print(answer.conversation_id)              # the chat it went into (it appears in CarlEgid's history)

# Follow-up in the same chat, streaming the events yourself
for event in client.chat("Now in three bullet points", answer.conversation_id):
    if event["type"] == "token":
        print(event["text"], end="", flush=True)
```

### Permissions

CarlEgid asks before sensitive actions. `chat()` / `ask()` answer those requests with your `on_permission`
callback; without one, every request is **denied** (nothing runs without an explicit choice):

```python
def decide(event):
    print(event["summary"])
    if event.get("destructive"):           # deleting / overwriting: only an explicit "confirm_destructive" counts
        return "deny"
    return "allow_once"                    # or "allow_always" (this chat), "deny"

client.ask("Run the tests of ~/project", computer_access=True, on_permission=decide)
```

### Other calls

| Method | Route |
|---|---|
| `health()` | `GET /api/health` |
| `models()` | `GET /api/models` |
| `conversations(project_id=None)`, `conversation(id)`, `create_conversation(title, model, project_id)` | `/api/conversations` |
| `stop(conversation_id)` | `POST /api/chat/{id}/stop` |
| `resolve_permission(request_id, decision)` | `POST /api/permissions/{id}` |
| `tasks()` | `GET /api/tasks` |
| `loop(conversation_id, "2m check the build until it passes")` | `POST /api/loops/command` |
| `request(method, path, body)`, `stream(path, body)` | any other route |

Errors raise `CarlEgidError` (`status` 0 = CarlEgid not reachable; `detail` = the engine's message).

## Access

From this computer no token is needed. From another device (multi-user network access) pass the session token of
your account or an API key from Settings > Integrations: `CarlEgidClient("https://192.168.1.10:8780", token="...")`.
A network account never gets access to the computer, whatever the client asks. A self-signed engine certificate is
accepted only for loopback addresses.

For tools that already speak the OpenAI or Anthropic API, the compatible endpoints under `/v1` remain the simpler
choice (see docs/CLIENTS.md).

## carlegid_sdk

### One query

```python
import asyncio
from carlegid_sdk import AssistantMessage, CarlEgidOptions, ResultMessage, ToolUse, query

async def main():
    options = CarlEgidOptions(cwd="~/project", permission_mode="accept_edits", max_turns=30,
                              allowed_tools=["Bash(pytest:*)", "Read(src/**)"], disallowed_tools=["WebFetch"],
                              append_system_prompt="Keep the public API unchanged.")
    async for message in query("Fix the failing test in tests/test_calc.py", options):
        if isinstance(message, ToolUse):
            print("tool:", message.name, message.input)
        elif isinstance(message, AssistantMessage):
            print(message.text)
        elif isinstance(message, ResultMessage):
            print(message.duration_s, "s,", message.usage.output_tokens, "tokens,", message.num_turns, "steps")

asyncio.run(main())
```

Messages: `SystemMessage` (the chat in use), `TextDelta` (with `include_partial_messages=True`), `AssistantMessage`,
`ToolUse`, `ToolResult`, `PermissionRequest` (with the decision sent), `StatusMessage`, `ErrorMessage`, and last
`ResultMessage` (`result`, `conversation_id`, `is_error`, `error`, `interrupted`, `denied`, `duration_s`, `usage`,
`num_turns`, `model`, `total_cost_usd` = 0 with local models). Any other engine event arrives as `RawEvent`
(a new event type never breaks a script). Every message keeps the engine's event in `raw`.

### Options

| Option | Meaning |
|---|---|
| `model`, `effort` | the model (`"auto"`: CarlEgid chooses) and the effort (`fast`, `normal`, `deep`, `heavy`) |
| `permission_mode` | `ask` (default), `accept_edits`, `plan`, `full` |
| `allowed_tools`, `disallowed_tools` | rules of this request: names or Claude Code rules (`"Bash(git status:*)"`, `"mcp__calc__add"`), applied by the ENGINE: they only restrict, or allow within the policy, never past a dialog that always asks |
| `policy` | `Policy(allow=[...], deny=[...], otherwise="ask_me" or "deny")` |
| `system_prompt`, `append_system_prompt` | appended to CarlEgid's system prompt for this chat (never replacing it) |
| `max_turns` | at most N agent steps per turn |
| `cwd` | the chat's code folder |
| `resume`, `continue_conversation` | continue the chat with this id / the most recent chat |
| `can_use_tool`, `permission_fallback` | the permission callback; without one `"ask"` (the owner, in CarlEgid's interface) or `"deny"` |
| `mcp_servers` | custom tools (below) |
| `extra` | any other field of POST /api/chat as it is: `arena_attempts`, `tree_search`, `verification`, `harness`, `freeze_memory`, `autonomous`, `agent`, `temporary`, `time_budget_s`... |
| `base_url`, `token`, `timeout` | the engine (CARLEGID_URL / CARLEGID_TOKEN / this computer's engine by default) |

### A session

```python
from carlegid_sdk import CarlEgidClient, CarlEgidOptions

async with CarlEgidClient(CarlEgidOptions(model="qwen3")) as client:
    await client.query("Read README.md and list the setup steps")
    async for message in client.receive_response():      # ends with the ResultMessage
        ...
    await client.set_permission_mode("plan")              # from the next turn
    result = await client.ask("Now plan the migration")   # same chat (client.conversation_id)
    # from another task: await client.interrupt()         POST /api/chat/{id}/stop
```

`AsyncCarlEgid` is the same class (the name of docs/SDK_PLAN.md).

### Permissions

```python
from carlegid_sdk import Allow, CarlEgidOptions

def can_use_tool(tool, arguments, context):          # or an async function
    if tool == "run_shell" and arguments.get("command", "").startswith("pytest"):
        return "allow"                               # allow_once; Allow(always=True): the rest of this chat
    if tool.startswith("mcp__calc__"):
        return Allow()
    if context.destructive:
        return "ask"                                 # an allow would be turned into "ask" anyway
    return "deny"                                    # or "ask": the dialog stays for you in CarlEgid's interface

options = CarlEgidOptions(can_use_tool=can_use_tool)
```

The answer goes through POST /api/permissions/{id} for that chat, which only its own account can answer (owner
only). Hard limits no script passes: a destructive request (deleting or overwriting your files) is never approved by
a script; the protected paths, the sandbox, the network gate and the dialogs that always ask stay. A callback that
raises denies the request at once (the engine is never left waiting) and the error reaches your script.

### Custom tools

```python
from carlegid_sdk import CarlEgidOptions, create_mcp_server, query, tool

@tool("add", "Add two numbers", {"a": float, "b": float})
def add(args):
    return str(args["a"] + args["b"])

@tool("lookup", "A record of my database", {"type": "object", "properties": {"id": {"type": "string"}}})
async def lookup(args):                               # coroutines work too
    return {"id": args["id"], "status": "active"}     # text, JSON values or an MCP result {"content": [...]}

tools = create_mcp_server("mine", [add, lookup])
options = CarlEgidOptions(mcp_servers={"mine": tools}, allowed_tools=["mcp__mine__add"])
```

The SDK serves them as a small MCP server (Streamable HTTP, JSON answers) on a random 127.0.0.1 port with a random
bearer token, from the session's start to its end; the chat request registers it for THAT chat only
(engine/integrations/mcp_chat.py): owner only, loopback addresses only, every call asks (your allow rules or
`can_use_tool` answer), the tools leave CarlEgid when the turn ends. They are named `mcp__<server>__<tool>`. A server
of another language works the same way: pass `{"url": "http://127.0.0.1:PORT/mcp", "headers": {...}}`. After a tool
result (external content) the chat's next calls ask again: answer them with `can_use_tool`.

### Structured answers, folders, notebooks, runs

```python
from carlegid_sdk import ask_structured, for_each_file, compare, repeatable, trace

verdict = await ask_structured("Classify this spectrum report: ...", {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["ok", "bad"]}}, "required": ["verdict"]})   # or a pydantic model
verdict.value, verdict.raw, verdict.attempts          # one repair turn on a wrong answer, then StructuredOutputError

report = await for_each_file("~/notes", "*.md", "Summarise {name} in three lines", state_file="~/notes.state.json")
report.summary()                                      # "12 done, 30 skipped, 0 failed": files done before are skipped

job = await for_each_file("~/invoices", "*.pdf", "Extract date, total, supplier", when="tonight")   # or tonight(...)
job.status; await job.files(); await job.wait(poll_s=300)   # the engine's nightly batch job: the script may exit

options = repeatable(CarlEgidOptions(model="qwen3"), seed=42)  # frozen memory, nobody asked, fixed effort, one seed
view = await trace(client.transport, chat_id)         # the latest turn trace: calls, tools, events, seconds, seeds
view.seeds                                            # [42, 42, ...]: every model call sampled with the seed
compare({("qwen3", "plain"): r1, ("qwen3", "tree"): r2})   # a table (text, and HTML in Jupyter)
```

A `ResultMessage` shows itself as HTML in Jupyter. `carlegid_sdk.runs` reads a chat's runs, one run's record, its
checkpoints (and restores one) and its worktree state through the typed routes.

`await client.measure(prompt)` runs one turn and returns its `TurnResult` (carlegid_sdk/turn_result.py): the answer,
`files_changed`, `diff`, `tests` (the last test run: command, passed, failed, ok) and `test_runs`, `resources`
(wall seconds, prompt / eval tokens and model seconds of the recorded calls, the peak VRAM you pass), the trace
names and the raw events. What the engine did not report is `None`, never 0. `turn_result.collect(transport, chat,
events)` builds it for a turn read some other way (the coding benchmark's `--transport sdk` does).

### Own tools (a program of their own, registered in CarlEgid)

The custom tools above live as long as the script. A tool CarlEgid keeps is its own MCP server, made and
registered with the `carlegid-sdk` command (nothing is ever installed by it):

```bash
carlegid-sdk tool new wordcount --lang python          # wordcount/: server.py, test_server.py, README.md, carlegid-tool.json
cd wordcount && python -m unittest discover -s . -p "test_*.py"
carlegid-sdk tool register wordcount --project ~/my-project      # into ~/my-project/.mcp.json, approved by you

carlegid-sdk tool new wordcount-ts --lang typescript   # package.json lists @modelcontextprotocol/sdk: NOT installed;
                                                       # it prints `npm install` for you to run (your choice)
carlegid-sdk tool register ./my-http-server --url http://127.0.0.1:9000/mcp   # a server over HTTP you keep running
```

The Python skeleton is a `create_mcp_server(...)` of `@tool` functions served over stdio (`serve_stdio()`).
`register` writes the server into the code folder's `.mcp.json` with absolute paths and records your approval of
that list through the engine (GET /api/mcp/project, POST /api/mcp/project/consent: the same approval the chat's
dialog asks; it lists every server of the file first, `--yes` skips the question). The tools are then offered in
the chats of that folder, started at their first call, and every call asks permission; any later change of the
file asks the approval again. `--url` adds a running HTTP server as a connector of every chat (the "remote" entry
of Settings > Connectors, permission "ask"). Other languages: docs/SDK_TOOLS.md.

## Versioning

carlegid-sdk has its own version, `carlegid_sdk.__version__` (also `carlegid_client.__version__` and
`carlegid-sdk version`), independent of the app's (G:001.xxxx). It follows semantic versioning, MAJOR.MINOR.PATCH:

| Step | What it means for your scripts |
|---|---|
| **patch** (1.0.0 -> 1.0.1) | fixes only: nothing to change, upgrade freely |
| **minor** (1.0.x -> 1.1.0) | something new (a function, an optional parameter, a field, a message type, a command option); everything that worked still works. An old spelling may start to give a DeprecationWarning that names the new one |
| **major** (1.x -> 2.0.0) | something was removed or changed incompatibly: the CHANGELOG says what, under "Breaking", and how to update. Deprecated spellings go away only here |

What is public, and so kept within a major version: the names in `__all__` of `carlegid_sdk`, `carlegid_client`,
`carlegid_sdk.compat`, `carlegid_sdk.runs`, `carlegid_sdk.turn_result` and `carlegid_sdk.graph`, with their signatures (parameter names,
order, kinds and defaults), the fields of the messages and results, the public methods and attributes of the
classes, the engine events each message type comes from, and the `carlegid-sdk` command's options. Anything else
(other modules, helpers not listed) is internal, even without a leading underscore, and may change in any release.

The public API is frozen in [public_api.json](public_api.json). The repository's test
tests/clients/test_sdk_public_api.py fails on any removal or incompatible change and says how to go on; an addition
is recorded with a minor version (`python scripts/dev/sdk_public_api.py --write`, which refuses to record a
difference the version was not raised for). The same test checks that every route the SDK calls exists in the
engine's docs/openapi.json with its method, and that every event field it reads is in docs/stream_events.schema.json.

Against the engine: at the first call of a session the engine's version (GET /api/version) is compared with the one
the SDK was written for (G:001); a mismatch, or an engine too old to say it, gives a `CarlEgidCompatibilityWarning`
(never a stop). Renamed options keep their old form, with a DeprecationWarning naming the new one
(`carlegid_sdk.compat.renamed` / `accept_renamed`): today `CarlEgidOptions(max_steps=...)` and
`system_prompt_append=...`, the chat request's own spellings, accepted until 2.0.0. What changed in each version:
[CHANGELOG.md](CHANGELOG.md).

## Tests

```bash
python -m pytest integrations/python-client/tests -q
```

They run against a small fake HTTP server; CarlEgid does not need to be running. The SDK's tests are in the
repository suite (tests/clients/test_sdk_*.py, with the in-memory engine transport of tests/support/in_memory_engine.py)
and tests/unit/integrations/test_mcp_chat.py (the engine side of the custom tools); among them the compatibility
suite (test_sdk_public_api.py, also `python scripts/dev/sdk_public_api.py`) and the examples (test_sdk_examples.py).
Against a running engine:
`python scripts/release/smoke_live.py --scenario 9` (the SDK's scenario of the live smoke round; exit code 2, nothing
run, when no engine answers).
