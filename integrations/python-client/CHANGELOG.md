# Changelog of carlegid-sdk

"Stable but may evolve" (docs/SDK_PLAN.md section 8): an incompatible change is always announced here; a renamed
or removed option keeps its old form for at least one minor version, with a DeprecationWarning that names the new
form and the version that drops the old one (carlegid_sdk/compat.py). The version is `carlegid_sdk.__version__`
(carlegid_sdk/version.py, read by pyproject.toml); the engine's own API version is checked at a session's first call.

## Unreleased

- `TurnResult` (carlegid_sdk/turn_result.py): what one turn did, from its stream and its Run page: files changed,
  diff, tests run, resources (wall time, tokens, model seconds, the peak VRAM the caller sampled), trace names, events;
  a value the engine did not report is `None`, never 0. `await client.measure(prompt)` runs a turn and returns it;
  `client.last_events` keeps the raw events of the last turn. `carlegid_client.CarlEgidClient.download(path)` reads a
  file route (a trace file) as bytes.
- Notebooks: `repeatable(options, seed=42)` sends the turn's `seed` (engine: every model call of the turn samples with
  it); `await trace(transport, chat, name="latest")` returns a `TraceView` of the turn trace without its prompts (one
  row per model call, tool and event: time, model or name, seconds, tokens, seed), shown as a table in Jupyter.
- "Tonight" (`tonight(folder, pattern, prompt, ...)`, or `for_each_file(..., when="tonight")`): the folder goes to the
  engine's nightly batch jobs and the call returns a `NightlyJob` at once (`refresh`, `files`, `wait`, `cancel`, `retry`,
  `delete`). The engine processes the files in its idle window, with resume; `preset` = custom | summarize | translate |
  extract, `output_folder` for one file per input.
- A permission answer of a script's `can_use_tool` callback (or of its `Policy(otherwise="deny")`) is sent with
  `"by": "script"`: the engine's action log records it as "script callback", apart from the owner's own answers.
  The rules of a `Policy` are named in the same log when they decide a call ("allow rule ... (this request)").

## 0.4.0 (2026-11-07)

- The distribution is now **carlegid-sdk** (`pip install ./integrations/python-client`); **carlegid-client** stays
  as an alias with no code of its own (`integrations/python-client/carlegid-client-alias`). Both import packages,
  `carlegid_sdk` and `carlegid_client`, are unchanged.
- The `carlegid-sdk` command (also `python -m carlegid_sdk`):
  - `carlegid-sdk tool new <name> --lang python|typescript`: an MCP server skeleton, its test and its instructions.
    Python: standard library + `carlegid_sdk.tools`, nothing to install. TypeScript: the official MCP library
    listed in package.json, not installed (the install command is printed for the owner);
  - `carlegid-sdk tool register <dir> --project <folder>`: the tool joins that folder's `.mcp.json` and the owner's
    approval is recorded through the engine (`--yes` without asking); `--url` registers a running HTTP server as
    a connector;
  - `carlegid-sdk version`.
- `SdkMcpServer.serve_stdio()`: the same tool server over stdio, as a program of its own.
- Deprecation helper (`compat.renamed`, `compat.accept_renamed`): `CarlEgidOptions` accepts the chat request's
  spellings `max_steps` and `system_prompt_append` for `max_turns` / `append_system_prompt`, with a
  DeprecationWarning, until 0.6.0. Giving both forms is a TypeError.
- The live smoke round runs the SDK too (scripts/release/smoke_live.py scenario 9: version check, a two-turn
  session, a structured answer, a custom tool).

## 0.3.0 (2026-11-07)

- carlegid_sdk: `query()`, `CarlEgidClient` / `AsyncCarlEgid` sessions (resume, continue, cwd, interrupt, permission
  mode, model), typed messages, the permission callback, custom tools as a chat MCP server, `Policy`,
  `ask_structured`, `for_each_file`, notebook helpers, runs / checkpoints, the API version check.

## 0.2.0

- carlegid_client with login, the local certificate authority, the shared SSE parser.
