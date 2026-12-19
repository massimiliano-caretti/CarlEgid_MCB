# Changelog of carlegid-sdk

carlegid-sdk follows semantic versioning since 1.0.0 (README.md, "Versioning"): a patch only fixes, a minor version
only adds, and only a major version removes or changes something incompatibly, always listed here under "Breaking"
with how to update. A renamed option keeps its old form until the next major version, with a DeprecationWarning that
names the new form (carlegid_sdk/compat.py). The public API is frozen in public_api.json. The version is
`carlegid_sdk.__version__` (carlegid_sdk/version.py, read by pyproject.toml); it is independent of the app's version,
and the engine's own API version is checked at a session's first call.

## 1.2.0 (2026-12-19)

- **Graphs over CarlEgid** (`carlegid_sdk.graph`, docs/GRAPH_API.md): `Graph(name, state=...)` with nodes, edges and
  conditional edges, compiled with `compile(...)` and run with `await app.run(state, run_id=...)`. The state is typed
  (a TypedDict, a dataclass or a `{key: type}` mapping), checked before the run, after every step and on every edit.
- **A checkpoint after every step** (one private JSON file per run, `~/.carlegid/graph_runs` by default, written
  atomically, with an HMAC of the store's own key): `await app.resume(run_id)` goes on after a crash from the last
  committed step; a committed step never runs again, the step that was cut runs again (`ctx.attempt`,
  `ctx.resumed`, `ctx.idempotency_key`). A checkpoint changed outside the SDK, of another graph or of a newer format
  is refused with a message.
- **Pauses a person decides** (`interrupt_before` / `interrupt_after`, `editable`, `on_reject`): the pause is a
  permission dialog of the run's CarlEgid chat (engine route `POST /api/graphs/interrupt`), always asked, written
  to the audit log; `Approve(edits)` / `Reject(reason)` from the graph's `approver` (`terminal_approver` asks at the
  terminal). A pause nobody answers stays paused and resumes later; it is never a refusal. An approval covers the
  pause only: every tool call after it keeps its own policy and dialogs.
- **CarlEgid steps**: `turn_step` (a turn in the run's chat), `recipe_step` (a recipe run with its checks and
  retries), `tool_step` (one tool through `carlegid mcp-serve`'s route); their permission dialogs are answered like a
  session's (`can_use_tool`, else the fallback).
- The pauses need an engine that serves `POST /api/graphs/interrupt` (an older one answers 404: the error reaches
  the script and the run stays paused); graphs of plain Python steps never reach the engine.

## 1.1.0 (2026-12-19)

- **A turn is over only at its final event.** A stream that stops before the engine's `done` (a recipe's
  `recipe_result`) no longer ends as a success: the `ResultMessage` is `incomplete=True`, `is_error=True`, with the
  error "the connection to the engine closed before the end of the turn", whatever text arrived first.
- **A dropped turn is followed again.** The session reconnects to the running turn (`GET /api/chat/{id}/stream`, as
  the web page does) at most 3 times, skips what it had received already and completes the turn when it sees its end.
  A turn that ended while the stream was down is complete only when its saved answer can be read.
  New `carlegid_client.CarlEgidClient.follow(path)`: the events of a GET streaming route.
- **Each turn's evidence is its own.** The engine now names the run it records for a turn (`run_id` in the turn's
  `history` event); `collect()` / `measure()` read only that run, never the chat's latest one, so an incomplete turn
  is never credited with an earlier turn's tests or changed files. New fields `ResultMessage.turn_id`,
  `TurnResult.turn_id` and `TurnResult.incomplete`; `fetch_run(..., run_id=None)` reads a given run. With an engine
  that does not name its runs, the latest run is read only for a turn seen to its end.

## 1.0.0 (2026-12-10)

- **Semantic versioning**: this is the first stable version. The public API (README.md, "Versioning": the names in
  `__all__` of `carlegid_sdk`, `carlegid_client`, `carlegid_sdk.compat`, `carlegid_sdk.runs` and
  `carlegid_sdk.turn_result`, their signatures, the message and result fields, the event each message comes from,
  the `carlegid-sdk` command's options) is recorded in public_api.json and stays compatible until 2.0.0.
- **Compatibility suite** (tests/clients/test_sdk_public_api.py, `python scripts/dev/sdk_public_api.py`): fails on
  any removal or incompatible change; an addition is recorded with a minor version (`--write` refuses a difference
  the version was not raised for). It also checks every route the SDK calls against the engine's docs/openapi.json
  (path and method) and every event field it reads against docs/stream_events.schema.json.
- **Examples** (EXAMPLES.md, examples/): run a task, stream events, approve a permission step, batch (several tasks
  at once, each in its own chat, at most N together). Each is a script and a module, tested against an in-memory
  engine.
- `__all__` added to `carlegid_sdk.compat`, `carlegid_sdk.runs` and `carlegid_sdk.turn_result` (the public names
  of those modules); `carlegid_client.__all__` now lists `__version__`. Nothing was renamed or removed.
- The old option spellings `max_steps` and `system_prompt_append` (deprecated since 0.4.0) are now accepted until
  2.0.0 instead of 0.6.0: under semantic versioning only a major version removes them.
- `trace()` builds its route as one path, so the engine's route contract (docs/openapi.json, `x-clients`) lists the
  SDK among the callers of `/api/traces/{conversation_id}/{name}/timeline`.

Also new since 0.4.0, released with 1.0.0:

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
