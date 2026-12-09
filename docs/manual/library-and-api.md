# Library and HTTP API

**The idea.** Everything CarlEgid does goes through the engine's HTTP API. The web interface, the `carlegid` command,
the editor extensions and the Python library are all clients of that one API, so a script can do what the interface
does, under the same permissions. There are three ways to use it from code:

| Way | What it is | Needs |
|---|---|---|
| `carlegid_sdk` / `carlegid_client` | a Python package (`integrations/python-client`, standard library only, Python 3.10+) | a running engine |
| `/v1` | OpenAI- and Anthropic-compatible endpoints: chat, responses, messages, completions, embeddings, images, audio, video, files, fine-tuning jobs | a running engine |
| `engine.app.main.create_app()` | the engine itself as a FastAPI (ASGI) application, the object `python -m engine.main` serves | the repository and the engine environment |

What it is not: the engine is not published as a package on PyPI, and its internal modules (`engine.*`) are not a
stable programming interface; they change between versions. The stable surfaces are the HTTP API
([docs/openapi.json](../openapi.json), [docs/stream_events.schema.json](../stream_events.schema.json)) and the SDK,
which warns when the engine's version differs from the one it was written for.

## Minimal example: Python

```bash
pip install ./integrations/python-client           # or: PYTHONPATH=integrations/python-client
```

```python
import asyncio
from carlegid_sdk import AssistantMessage, CarlEgidOptions, ResultMessage, ToolUse, query

async def main():
    options = CarlEgidOptions(cwd="~/project", permission_mode="accept_edits", max_turns=30)
    async for message in query("Fix the failing test in tests/test_calc.py", options):
        if isinstance(message, ToolUse):
            print("tool:", message.name, message.input)
        elif isinstance(message, AssistantMessage):
            print(message.text)
        elif isinstance(message, ResultMessage):
            print(message.num_turns, "steps,", message.duration_s, "s")

asyncio.run(main())
```

Without a permission callback every permission request is **denied**: nothing runs without an explicit choice. Give
one with `CarlEgidOptions(can_use_tool=...)`; a destructive action (deleting or overwriting your files) is never
approved by a script.

## Minimal example: any OpenAI or Anthropic client

```bash
curl http://127.0.0.1:8780/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model": "carlegid", "messages": [{"role": "user", "content": "Summarise README.md in ~/project"}]}'
```

`model: "carlegid"` runs the full agent (the chat appears in the history); any other model name (for example
`qwen3.5:4b`) is forwarded to that local model with the client's own tools. From another device of the network, or
when `integrations.openai_api.api_key` is set, an API key is required. Actions that would ask a permission are denied
for external clients unless `integrations.openai_api.auto_approve` is true.

## Reference

- SDK: [integrations/python-client/README.md](../../integrations/python-client/README.md) (sessions, permissions,
  custom tools in Python, structured answers, batches over folders, notebooks, version policy).
- Clients (Codex, Claude Code, Continue, Cline, OpenCode, Zed / JetBrains via ACP, CI): [docs/CLIENTS.md](../CLIENTS.md).
  The terminal chat's session commands (`/fork`, `/commands`, `/worktree`, `/rewind`, `/compact`, `/tasks`) and flags
  (`--fork-session`, `--worktree`): its "The terminal chat" section; how they compare with Claude Code and Codex:
  [docs/research/2026-12-09-workflow-parity.md](../research/2026-12-09-workflow-parity.md).
- The HTTP contract: [docs/openapi.json](../openapi.json) (652 `/api` paths and 26 `/v1` paths on 2026-12-07); the
  stream events of a chat turn: [docs/stream_events.schema.json](../stream_events.schema.json).
- Routes worth knowing: `POST /api/chat` (a turn, streamed as server-sent events), `POST /api/permissions/{id}` (answer
  a permission request), `POST /api/chat/{id}/stop`, `GET /api/features` (which parts run), `GET /api/health`.
- Embedding the engine: `from engine.app.main import create_app` returns the application with the routers of the
  active features; run it with your ASGI server from the repository root with the engine environment. The settings
  come from `config/settings.yaml` (or `CARLEGID_CONFIG`).
