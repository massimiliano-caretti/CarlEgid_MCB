# Extending CarlEgid

Four kinds of extension, one page each: a **tool**, a **domain agent**, a **connector** (an MCP server, or a native
connector written in CarlEgid) and a **chat channel**. Each page gives a minimal REAL example (under
`tests/support/examples/`, run by the suite: copy one to start), the declarations it must make (dependencies,
permissions, network use, the offline rule) and its life cycle (registration, start / stop, reload, where its errors
appear: the doctor, Settings > Health, `GET /api/system/doctor`).

Rules shared by every kind (docs/DEVELOPMENT_RULES.md has the full list):

- **Offline at run time.** A tool or an agent computes on this computer; a one-time download (a model, a dataset)
  only with the owner's OK. Only connectors and channels talk to a service, each **off** until the owner configures
  it, and the diagnostics say which go online.
- **Nothing is installed by CarlEgid.** A missing program or library is declared and reported with its install
  command per OS (Linux, Windows, macOS: the best free tool for each); the owner installs it.
- **Code and text in English**; user-visible strings through `msg()` / `mark()` (engine/core/i18n.py) with their
  translations in interface/i18n/.
- **Ratchets only go down**: line limits (tests/test_structure.py), schema tokens (AR-23), the description lint,
  import directions (.importlinter), the HTTP client sites, `context.services` uses.
- **Failures are reported, never raised to the engine**: a component that cannot work records why (its status, the
  doctor) and the rest of CarlEgid keeps going.

Executable examples, all in `tests/support/examples/`:

| Kind | Example | Run by |
|---|---|---|
| Tool | `tools.py` (`ExampleUnitsTool`, `ExampleWordCountTool`), `invoke_example.py`, `mcp_example.py` | `tests/unit/tools/framework/test_tool_examples.py` |
| Domain agent | `domain_agent.py` (`AGENT`, "example_converter") | `tests/unit/integrations/test_extending_examples.py` |
| MCP connector | `mcp_connector.py` (an mcp_servers.json entry) | same |
| Native connector | `connector.py` (`StatusConnector`) | same + `tests/unit/integrations/test_connector_conformance.py` |
| Chat channel | `channel.py` (`LoopbackChannel`) | same two files |

## 1. A tool

The model, the adapters and every guard are in **docs/TOOL_MODEL.md** ("Authoring a tool", "Executable
examples"); this page is the checklist.

- **Example**: `tests/support/examples/tools.py`: (a) a static tool with an operation catalogue and declared
  annotations, (b) an `output_schema` filled through `ToolResult.structured`; `invoke_example.py` (a call from
  outside a model's turn, `invoke_tool`), `mcp_example.py` (the same tools through `carlegid mcp-serve`).
- **Declarations**: `name`, `description` (what the model reads; the description lint), `input_schema` (draft
  2020-12; `operations` for a catalogue), `group`; `read_only` / `project_writes` / `outward` / `offline_only`
  (what the permission path and the MCP hints read); `annotations` only for hints CarlEgid cannot derive. A
  program it runs: `engine/core/program_paths.which()`, reported missing with its install hint (the doctor's
  "optional programs"); a library: imported inside `run()` under `try / except ImportError`. Network: only a tool
  declared `outward` (web, e-mail...) and, for a domain tool, an `OnlineService` with the user's consent
  (`engine/domains/framework/online.py`).
- **Permissions**: the default policy is "ask" for anything not read-only; `agent.permissions` sets per-tool
  defaults; the user's choice always wins.
- **Life cycle**: registered in `engine/tools/framework/registry.default_tools()` (or offered by a domain agent);
  a per-turn variant through `tool_variants.py`; no start / stop (a tool holds no process between calls: a kernel or
  a server it needs is an engine service, stopped by `shutdown_services`). Errors: `ToolResult.failure(...,
  error_kind)` for the model, `ToolResult.partial()` when one sub-check failed (AR-21); never an exception out of
  `run()`.
- **Before merging**: the schema-token ratchet (`test_schema_tokens.py`, +2% fails), the description lint, the
  structure limits, `tests/tooling/test_tool_inventory_coverage.py` (one inventory row per tool).

## 2. A domain agent

Field reference and method: **scripts/dev/DOMAIN_AGENT_GUIDE.md**.

- **Example**: `tests/support/examples/domain_agent.py`: the declaration (`DomainAgent`) with one agent-only tool
  (the example tool above), a playbook, a dependency with licence and install hint, `online=()` said explicitly.
  The test registers it, checks `registry.validate()` is empty, and runs one delegated task with a scripted model:
  the run sees only its own tools and its playbook.
- **Declarations**: `name` (lower case, never a specialist's), `description`, at least one way to be offered
  (`triggers` IT / EN, `files`, `examples`), `summary` / `inputs` / `produces` / `limits` (the descriptor), `tools`
  (registered names) and `agent_tools` (classes that exist only in its runs), `dependencies` (each with kind,
  licence, install per OS or URL; `optional=False` only when it cannot work at all), `online` (every network
  service, with `consent`), `owner_only` (default: network users never get it), `auto_tools` (read-only tools that
  run without a dialog), `can_call` (helpers, depth 1).
- **Life cycle**: a package under `engine/domains/<field>/<name>/` whose `agent.py` exports `AGENT` (built from its
  `<name>.md` by `agent_files.load_agent()`), listed in `registry.BUILTIN_MODULES`; loaded once, a broken one
  logged and skipped (never breaks the others); `agent.domain_agents_disabled` turns one off. No process of its
  own: its runs are delegations (`delegate_task`, "@name"). Errors: a missing dependency comes back to the run as
  "not installed: ask the user" with the command for this OS; the doctor's "Domain agents: optional backends"
  (`agent_backends_check`, the capability map) lists what is missing on this computer.
- **Before merging**: the agent's own tests (guide section 9), `tests/fixtures/domain_agents_snapshot.json`, the
  schema-token entry of its tool set.

## 3. A connector

### 3a. An MCP connector (no CarlEgid code)

- **Example**: `tests/support/examples/mcp_connector.py`: one entry `{"command", "args", "permission",
  "enabled"}` that starts a real MCP server over stdio (`url` instead of `command` for Streamable HTTP). The test
  starts it through the bridge, calls one of its tools, reloads with the entry disabled (tools removed, no process)
  and stops.
- **Declarations**: the entry lives in `data/mcp_servers.json` (Settings > Connectors; owner-only file, it can hold
  tokens) or in settings `mcp_servers`; a catalogue entry (`engine/integrations/mcp_catalog.py`) pins
  `<package>@<version>` (AR-29, a test refuses unpinned or `@latest`) and says what it needs (Node, uv) and whether it
  goes online. `permission`: "ask" (default) or "auto". Credentials: an env file or OAuth (`mcp_oauth.py`), never in
  settings.yaml. The package is downloaded only with the owner's OK.
- **Life cycle**: `McpBridge.start()` once at start-up (a second start is a no-op), `reload()` when the
  configuration changes (every connector stopped, its tools removed, the new set started), `stop()` with the engine
  (shutdown step "MCP connectors"); tools appear as `mcp__<server>__<tool>`, a name already taken is refused and
  said. Errors: the connection's `status` / `error` (Settings > Connectors), the doctor's "MCP connector <name>"
  rows, and the on-demand test start (`POST /api/system/doctor` with `{"mcp": true}`, `diagnose_server`).

### 3b. A native connector (CarlEgid code, where no official MCP server exists)

- **Example**: `tests/support/examples/connector.py` `StatusConnector`: a long-lived client of one HTTP service with
  `start()`, `stop()`, `status()` and a doctor row; the test serves the service on a loopback port, turns it off
  and on, makes the service fail and stop.
- **The contract** (checked for every native connector by `tests/unit/integrations/test_connector_conformance.py`):
  - **off = no network**: `enabled` false (the default), or not configured: no connection, no name lookup, no
    process, no task;
  - **start / stop idempotent**: `stop()` before `start()` or twice is a no-op; `start()` twice keeps one worker;
  - **failures reported, not raised**: the failure goes into the connector's state (`last_error`, `status()`) and
    its doctor row; the engine's start-up, the scheduler and the shutdown never see an exception. A connector
    called on demand by a tool (ComfyUI) raises ONE documented error type that the tool turns into a failed
    `ToolResult`.
- **Declarations**: a typed settings section (a dataclass in `engine/core/settings/integration_sections.py`, the
  default in `INTEGRATION_DEFAULTS`, read through `integration_options()`): unknown keys are then reported by the
  doctor (AR-15); secrets from an environment variable or `data/secrets` (mode 600), never settings.yaml; HTTP
  through `engine/core/platform/http_client.make_client(kind)` and `retry_safe()` (AR-20; `pinned=True` for a
  user-given address); an `OnlineService` declaration when a domain agent uses it.
- **A REST service called on demand** (no worker of its own): a `ConnectorSpec` entry in
  `engine/integrations/connectors/catalog_*.py` (operations, auth, docs) is enough: the tool, the settings entry
  (`integrations.connectors.services.<name>`), the address guard, the secret and the doctor row come with it
  (docs/CONNECTORS.md).
- **Life cycle**: built in `engine/app/container.py` (or lazily by its first user), started in `lifespan`
  (engine/app/main.py) or scheduled as a system job (`add_system_job`), stopped by a step of `shutdown_services`
  (10 s deadline each, AR-18); fire-and-forget work goes through `engine/core/background_tasks.py` (cancelled at
  shutdown); a start-up step that can be slow records its state in `engine/app/readiness.py` (`/api/ready`).
  Errors: its status in the API / Settings and a row of the doctor (group "connectors").
- **Registration in the tests**: a new shutdown step or system job fails `test_every_started_component_is_classified`
  until it is classified there; a connector gets a driver in that file (idempotent / failure / off).

### 3c. A declarative REST connector (no process, one tool per service)

- **Where**: `engine/integrations/connectors/` (CN-0 ... CN-7, docs/CONNECTORS.md): a `ConnectorSpec` entry in the
  `catalog_*.py` of its group (documents, work, infra, data, science, automation, commerce): base address (fixed
  https, or "" for the owner's `url`; `{option}` placeholders filled from its `options`), `Auth`, a closed tuple of
  `Operation`s with their argument schemas (`write=True` for a change; `prepare` / `shape` for a custom body or
  answer), `read_only=True` when it must never write, `keywords` when its tool is offered by name. Nothing else to
  add: the settings entry (`integrations.connectors.services.<name>`, `ConnectorServiceSection`), the tool, the
  secret lookup, the address guard and the doctor row come with it. A test on an `httpx.MockTransport` in
  `tests/unit/integrations/connectors/`. No start / stop: one short client per call (`rest.py`), so nothing to add to
  the shutdown census.
- **Rules kept by the shared code**: off until `enabled: true` (no tool, no request, nothing imported); the tool
  `connector_<name>` is registered at start-up only when on and complete, owner-only, never in `default_tools()`
  (the schema-token baseline does not move); write operations exist only with `writes: true` (never for a
  `read_only` entry) and ask at every call; path values are checked identifiers unless declared otherwise; the
  secret (`CARLEGID_CONNECTOR_<NAME>` or `data/secrets/connector_<name>`) goes only into the auth header and is
  removed from errors; redirects are never followed; answers are capped at 2 MB and fenced as untrusted (group
  "connectors"); the doctor's "Connectors" rows say what is missing and which ones go online.

## 4. A chat channel

- **Example**: `tests/support/examples/channel.py` `LoopbackChannel`: a `ChannelAdapter` whose service is an
  in-memory mailbox. The test configures it, pairs it with the one-time code, checks that only the paired account
  is answered and that the turn is restricted (no computer access, fixed tools), then stops it.
- **What an adapter provides** (`engine/integrations/channels/base.py`): `name`, `label`, `state_class`,
  `configured()`, `configure(secret, options)`, `availability()` (a program missing on this OS), `open()` /
  `close()` (the service's client), `fetch(state)` (one round of long polling), `process_update()` (raw update ->
  `Inbound` -> `accept()`), `send_text()`; optionally `typing()`, `send_file()` with `supports_files`,
  `edit_status()` with `supports_edit`. Pairing, the paired-account-only rule, the queue, the chat commands, the
  restricted turn, mirroring and the live replica are the common layer's (`inbound.py`, `outbound.py`).
- **Declarations**: a settings section `integrations.<name>` (a `ChannelSection` subclass in
  `integration_sections.py`: `enabled`, `model`, `max_messages_per_minute`...), the secret in a `SecretStore`
  (environment variable or `data/secrets`), outgoing connections only (no port opened), the confidential-chat rule
  kept (`engine/security/privacy/sensitive.py`).
- **Life cycle**: listed in `manager.adapter_classes()`; `ChannelManager.start_all()` at start-up starts the ones
  allowed, configured, available and paired (or pairing); `stop_all()` with the engine (shutdown step "chat
  channels", its tasks awaited); `set_active()` is the owner's on / off (the R button), `unpair()` / `forget()` end
  it. A failing `fetch()` is recorded in the state (`last_error`) and retried with back-off; refused credentials
  (401 or `ChannelApiError(fatal=True)`) stop the polling and say so. Errors: the channel's status (Settings >
  Channels) and the doctor's "Chat channels" rows (`doctor_capabilities.channel_checks`: a channel in use that is
  not running, or holding an error).
- **Conformance**: every class of `adapter_classes()` is run through
  `tests/unit/integrations/test_connector_conformance.py` (start / stop idempotent, failures recorded not raised,
  no connection when turned off, not configured or not paired) with no test to write by hand.
