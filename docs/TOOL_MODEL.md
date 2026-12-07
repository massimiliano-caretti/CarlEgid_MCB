# The canonical tool model

Every tool CarlEgid has (static tools, domain-agent tools, turn-time variants, MCP bridge tools, the MCP server's
`ask_agent`) is described by ONE model, shaped like the MCP tool descriptor. Code: `engine/tools/framework/definition.py`
(model and adapters), `engine/tools/framework/base.py` (Tool), `engine/tools/framework/arguments.py` and `validation.py`
(argument and result checks), `operations.py` (operation catalogues), `schema_subset.py` (per-provider schema subset).
Guards (`tests/unit/tools/framework/` unless said otherwise): `test_tool_definitions.py` (valid descriptors),
`test_tool_contract.py` (the contract), `test_normalised_arguments.py` (the ONE argument dict, AR-3),
`test_schema_subset.py` (providers), `test_tool_descriptions.py` (description lint, a baseline that only shrinks; empty
since TM-6), `test_schema_tokens.py` (schema-token ratchet, AR-23), `test_path_census.py` (path arguments, TM-2),
`test_schema_immutability.py` (frozen exported schemas, AR-7),
`test_tool_examples.py` (the executable examples below), `tests/unit/agents/loop/test_tool_invocation_paths.py`
(direct `Tool.run(` call sites, AR-5) and `tests/tooling/test_tool_inventory_coverage.py` (one inventory row per
runtime tool and agent, TM-6). The final report of the October 2026 migration: docs/MIGRATION_REPORT_TOOL_MODEL.md.
The other kinds of extension (domain agents, connectors, chat channels) and their contracts: docs/EXTENDING.md.

## Definition (what the outside world sees)

`ToolDefinition` (frozen dataclass), exactly the MCP descriptor fields:

| Field | MCP key | Notes |
|---|---|---|
| `name` | `name` | 1-128 characters of `[A-Za-z0-9_.-]` (MCP pattern); public names never change |
| `title` | `title` | optional human-readable name |
| `description` | `description` | what the model reads; non-empty |
| `input_schema` | `inputSchema` | JSON Schema of the arguments, always `{"type": "object", ...}` |
| `output_schema` | `outputSchema` | optional JSON Schema of a structured result |
| `annotations` | `annotations` | optional `ToolAnnotations`: `title`, `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint` |

`to_mcp()` gives the descriptor dict (unset fields omitted); `ToolDefinition.from_mcp()` reads one (dict or the MCP
SDK object, camelCase or snake_case). Annotations are **hints only**: no permission decision reads them.

A tool declares its hints with the class attribute `annotations = ToolAnnotations(...)`; every hint it leaves unset
falls back to `derived_annotations(ops)`, which states only facts CarlEgid really knows (`ToolAnnotations.over`):

| Hint | Derived from | Otherwise |
|---|---|---|
| `readOnlyHint` | `True` for a `read_only` tool that writes no project files (`project_writes` "") and is not `outward`; `False` for every other tool | - |
| `destructiveHint` | never derived (a tool declares it; MCP's default for a non-read-only tool is true) | omitted |
| `idempotentHint` | never derived | omitted |
| `openWorldHint` | `True` for an `outward` tool, `False` for an `offline_only` domain tool | omitted (MCP default: true) |

The group (e.g. "web") is a category, not a fact about the network: it no longer sets `openWorldHint` (before October
2026 every non-read-only tool was published `destructiveHint: true` and only the web group `openWorldHint: true`).
These merged hints are the only ones: `Tool.definition()` is what the agent loop, the context budget and the MCP
server (`describe`) all read, so the exported descriptor is exactly the canonical definition. An absent
`destructiveHint` keeps the protocol's cautious default (true for a tool that is not read-only).

Schema dialect: JSON Schema draft 2020-12 (the guard test checks every registered tool's schemas with
`jsonschema.Draft202012Validator.check_schema`).

## Authoring a tool

```python
class LookUpWordTool(Tool):          # an example, not a real tool
    name = "look_up_word"
    description = "Looks a word up in the offline dictionary."
    input_schema = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
    group = "general"
    read_only = True
```

### Executable examples

`tests/support/examples/` holds minimal real examples, run by `tests/unit/tools/framework/test_tool_examples.py`
(copy one to start a new tool):

| Example | File | What the test checks |
|---|---|---|
| (a) static tool: `input_schema` from an operation catalogue, declared `annotations` | `tools.py` `ExampleUnitsTool` | the MCP descriptor, draft 2020-12 schema, description lint clean, `operation_help` (what find_tools shows), strict check with normalisation ("12" -> 12, "KM" -> "km") and a refusal naming the missing field |
| (b) `output_schema` filled through `ToolResult.structured` | `tools.py` `ExampleWordCountTool` | the advertised schema, a conforming payload kept, a broken one an execution error (strict) or dropped (warn) |
| (c) a call through `invoke_tool` | `invoke_example.py` | origin "api": normalised arguments, an invalid call refused with `invalid_input`, both audited with the origin |
| (d) `carlegid mcp-serve` in process | `mcp_example.py` | the CLI's real `McpServer` over the engine's own `mcp_server` functions: initialize, `tools/list`, `tools/call` with `structuredContent`, an invalid call as an `isError` result (2025-11-25) |

`Tool.definition()` builds the `ToolDefinition` from the class (or instance) attributes `name`, `title`,
`description`, `input_schema`, `output_schema`, `annotations` at call time, so a per-turn variant (settings variants
in `tool_variants.py`, the agent enum of `delegate_task`, `ask_user` previews) is seen by every consumer. A dynamic
tool sets the same attributes on its instance (MCP bridge: the remote descriptor through `ToolDefinition.from_mcp`,
keeping its title, output schema and annotations) or overrides `definition()`.

Schemas are immutable once exported (AR-7): `ToolDefinition` freezes its input and output schemas
(`definition.frozen_schema`: read-only nested `FrozenSchema` / `FrozenList`), once per declared dict (the registry
freezes at registration; `definition()` reuses the same frozen object, so the validator cache is keyed by it). Editing
an exported schema (`definition()`, `to_mcp()`, `schema()`) raises `TypeError` and never changes the class or the
next `definition()`. They are `dict` / `list` subclasses: `json.dumps`, `jsonschema` and the MCP SDK read them as the
plain JSON they were (byte-identical, no copy at the serialisation boundary); `copy.deepcopy` / `thawed()` give plain
mutable dicts. A deliberate variant (settings variants, the `delegate_task` agent enum, `ask_user` previews) builds a
new dict; a declared schema is written only at import (`compute_catalogue`'s operation enum), never afterwards.
`test_schema_immutability.py` checks every registered tool.

## Operational metadata (CarlEgid only, never exported)

`group`, `read_only`, `plan_safe`, `path_scope`, `path_arguments`, `default_path`, `paths_from_process_cwd`,
`repairs_read_paths`, `reads_external_files`, `keyword_only`, `owner_only`, `project_writes`, `outward`,
`offline_only` (and `path_objects`, the object arguments holding paths, "Operation catalogues" below). They stay declared as class attributes (the permission path reads them directly) and are read
together through `Tool.ops()` -> `ToolOps` (frozen). `ToolOps` never enters the MCP descriptor or the model's tool
list. Behaviour stays in `Tool` methods (`target_paths`, `permission_plan`, `requires_confirmation`,
`always_confirm`, `remote_destination`, `redact_arguments`, `run`).

## Adapters (the only conversions)

- `function_tool(definition)`: the function-calling wire format of Ollama, llama.cpp's OpenAI-compatible server and
  the OpenAI API: `{"type": "function", "function": {"name", "description", "parameters": inputSchema}}`.
  `Tool.schema()` is this adapter applied to the tool; it is what the agent loop sends and what the context budget
  (`tool_fit.py`, `warm_up.py`) measures. The OpenAI / Anthropic compatible endpoints (`engine/api/compat/`) convert
  a client's own tools through the same adapter.
- `provider_tools(tools, provider)` (`schema_subset.py`): the last step before a request leaves for a model server,
  applied by the backend that sends it (table below). A keyword the server cannot carry is moved into the description
  of the property it belongs to (or of the tool, for a parameter-level keyword), never lost silently; each rewritten
  tool is logged once per server. A schema with nothing to move is sent as the same object, byte-identical
  (`agent.tool_schema_subset`, on; off = schemas sent as declared).
- `ToolDefinition.to_mcp()`: the MCP descriptor (`engine/integrations/mcp_server.describe`, `carlegid mcp-serve`).
- `describe_tools_as_text(definitions)` (`engine/agents/loop/common.py`): the text listing for a model asked to
  write calls as text.
- Tool dialects (`engine/tools/dialects/`, docs/TOOL_DIALECTS.md, `agent.tool_dialect`, default `carlegid` = off): a
  coding turn may show the model an open harness's standard tools (pi, OpenCode) in place of their CarlEgid
  counterparts; calls are translated back to the CarlEgid tools before anything reads them, so this canonical model
  and its one execution path stay the only ones.

| Server | What it accepts | Step |
|---|---|---|
| Ollama (`ollama_client._chat_payload`) | `api/types.go`: the request is decoded into Go structs. Parameters: `type`, `$defs`, `items`, `required`, `properties`. Each property: `anyOf`, `type`, `items` (decoded as `any`: an item schema travels whole), `description`, `enum`, `properties`, `required`. Everything else is gone before the template | MOVED into descriptions: `default`, `minimum`/`maximum`, `exclusive*`, `multipleOf`, `minLength`/`maxLength`, `pattern`, `format`, `minItems`/`maxItems`, `uniqueItems`, `const`, `oneOf`, `allOf`, `not`, `examples`, `$ref`...; dropped with a log line only: `title`, `$comment`, `$schema`, `$id`, `deprecated`, `readOnly`, `writeOnly`, `additionalProperties`, `unevaluatedProperties` (CarlEgid enforces them) |
| llama.cpp (`openai_bridge.openai_payload`) | llama-server `--jinja` gives the tools JSON to the chat template as is | KEPT; logged: the keywords its tool-call grammar skips (grammars/README.md: `uniqueItems`, `contains`, `not`, `if`/`then`/`else`, `dependentSchemas`, `patternProperties`, nested `$ref`, bounds on `number`, `format` uri/email) |
| Directional steering (`engine/llm/activation_steering`) | the model's Hugging Face chat template, JSON as is | KEPT |

After the description reviews 340 of the 556 registered tools carry a keyword Ollama drops (measured on main
83b701a1: 789 `default`, 140 `minimum`, 68 `maximum`, 93 `format`, 44 `minItems`...); this step carries them into
the descriptions for Ollama and sends them unchanged to the other servers.

`function.parameters` survives only as that wire field (and in the text call formats some model families write,
read by `tool_call_repair.py`).

## Calls written in the text

A model that writes a call in its answer instead of the native format has it recovered by `model_call.py` with
`tool_call_repair.parse_text_tool_calls` ("Recovered N calls written in the text"): `<tool_call>` tags, the
Qwen3-Coder XML, a bare `{"name", "arguments"}` answer and the model-family formats. Every one of them NAMES the tool.

`agent.recover_args_only_calls` (default `false` = as before, byte-identical; `engine/agents/loop/args_only_calls.py`)
adds the case of 2026-10-16 (qwen3.5:4b): "Ho attivato una ricerca per te:" followed by a fenced block holding only
`{"query": "UK news today ...", "kind": "news", "max_results": 20}`, with no tool name, so nothing ran. With it on, a
final answer of a conversation turn (never coding, plan mode or a delegated run) that holds exactly one JSON object
(fenced or bare, and no other code block) whose keys are a complete, valid argument set of EXACTLY ONE offered tool
(every required key, only declared keys, the strict check of `arguments.py` passed) becomes that tool's call: the
block leaves the visible answer (the streamed copy is replaced through `answer_rewrite.py`), the call runs on the
normal path (argument check, permissions, hooks, audit) and the loop continues, so the model answers with the result.
0 or 2+ matching tools, a person who asked for JSON or code (`CONTENT_REQUEST`, every catalog language, or a `{` /
code fence in the message) = unchanged. At most 3 a turn; recorded as the trace event `args_only_call` and the
telemetry outcome `text_format` / `args_only`. The answer's claim "I started a search" with no search tool run is the
claim kind `started_action`, read by `engine/agents/loop/harness_search.py` (cue words in
`engine/assistant/language/self_claim_words.py`).

## Arguments and errors

`check_arguments(arguments, input_schema, strict=, tool=)` (`arguments.py`, `tool_argument_check(tool, arguments,
strict)` for a Tool) is the one argument check. The agent loop runs it for every call before permissions, hooks or
the tool read the arguments (`engine/agents/loop/argument_check.py`); the MCP server's direct calls go through the
same `prepare_arguments` (so also the tool's `expand_arguments`) and `_run_tool_safely` (the MCP server has no check
of its own). Calls from outside a model's turn with no loop (the scheduler's goal checks, the API's image edit and
canvas export, the arena's test runs) use `engine/agents/loop/invoke.invoke_tool(services, ctx, name, args, origin)`:
the same strict check, path rules and an audit row labelled with the origin (`agent.checked_outside_calls`); every
direct `Tool.run(` left in the engine is listed with its reason in `tests/unit/agents/loop/test_tool_invocation_paths.py`.

- normalisation (intentional, for small models): wrong JSON type with the right content is converted ("12" -> 12,
  "a.txt" -> ["a.txt"], "true" -> True); the history keeps the model's call as written (prompt cache);
- arguments that are not a JSON object (malformed JSON) are refused: a protocol error;
- `agent.tool_argument_validation: strict` (the default): the schema is the contract. Two more normalisations first,
  at every depth: an enum value in another case ("Beam" -> "beam", only when exactly one value matches) and the
  conversions above inside nested objects; an optional argument given as `null` (its schema not allowing null) counts
  as absent and is left out, at every depth (nested objects, lists of objects), of the ONE dict that is validated and
  then run: the tool never receives it. Schema `default`s are not injected (the tools keep their own). Whatever still
  violates the schema (draft 2020-12 through `jsonschema`: missing required, wrong type, enum, `additionalProperties:
  false`, nested shapes, the arguments of the operation the call names) refuses the call with `error_kind`
  `invalid_input` and a compact message naming each field and the expected shape, e.g.
  `ERROR: invalid arguments for mech_compute: missing required argument `args.supports`. Expected args of
  operation='beam' {length*, supports*, loads?, E?="210 GPa", ...}. Fix the arguments and repeat the call.`
  `format` is an annotation, never enforced;
- `report`: the behaviour before (problems reported to telemetry and the constrained recovery; the tool runs).
- the MCP server is a protocol boundary and is always strict, whatever this setting says ("Servers MUST validate all
  tool inputs", 2025-11-25 server/tools "Security Considerations"): its runner (`mcp_server.DirectCall`) declares
  `argument_validation = "strict"`. The setting is the leniency of CarlEgid's own models only.

Evidence for the strict default (2026-10-14): the 4,095 recorded real calls of registered tools (traces, chat
history, audit log of the main checkout) were checked; 52 (1.3%) would be refused. 46 of them had failed anyway
(the strict message names the missing field earlier); of the 6 that had succeeded, 3 are `git_status`/`git_log`/
`git_diff` called with `{}` (schema bug: `repo` is required but the tool defaults to the project), 2 are
`update_working_memory` with `{}` (the tool overwrote the working memory with nothing: strict prevents it), 1 is an
audit record whose values were redacted.

`ToolResult.error_kind` tells failures apart: `protocol` (unknown tool, arguments not a JSON object), `invalid_input`
(arguments the tool could not read before its permission check), `execution` (everything else, refusals and denied
permissions included; the default of `ToolResult.failure`). The MCP server route adds it to its `tool_result` event.
Local calls stay direct Python calls: there is no JSON-RPC inside the engine.

## Operation catalogues (`operations.py`)

A tool that does several things through one discriminator declares `operations = {name: OperationSpec(summary,
args, output_schema)}` (or a lazy source with `specs()`), plus `operation_key` ("operation" by default; "action",
"mode"...) and `operation_args` ("args" by default). When the input schema has no `args` property the tool is flat:
the operation's arguments are first-level properties next to the discriminator, and its spec names the ones it
requires.

- the model-facing schema stays compact: the operation enum and ONE args object (`operations_input_schema`);
- validation checks the arguments of the operation the call names (`operation_schema`);
- the catalogue is consultable on demand: find_tools with "<tool> <operation>" returns that operation's summary and
  full argument schema (and output schema), "<tool>" alone every operation with its summary
  (`agent.tool_operation_help`, on; off = a plain search and find_tools' description unchanged). In a domain
  agent's run (no find_tools) the refusal of a wrong call carries the operation's expected shape.
- paths inside the args object meet the same permission checks as top-level ones (`call_paths.py`): the user's path
  rules (`path_rules.evaluate` reads `call_target_paths`: `Tool.target_paths()` plus the nested paths, so a tool that
  overrides `target_paths` cannot drop them; a tool without `path_scope` given a nested path is treated as reading
  it), a coding turn's write scope, the injection guard's fence, and a network user's limits
  (`access_guard.check_restricted_call`: refused outside the user's chats, made absolute in a NEW args dictionary).
  Nested keys that are paths: `path`, `file`, `paths`, `files` always (a safe default: stricter, never looser), the
  tool's own `path_arguments`, and `OperationSpec.path_arguments` of the operation the call names (all operations'
  when it names none). A tool reads its file from args only through these names, or declares the others. A FLAT
  catalogue's `OperationSpec.path_arguments` count at the top level; another object argument holding paths is named
  in `Tool.path_objects` (schedule_task's `schedule.path`). The census (`tests/unit/tools/framework/
  test_path_census.py`) checks every registered tool: each path-like argument of its schemas, and each path-like key
  its code reads, reaches `call_target_paths` and the network-user guard, or is listed as not a path with the reason.
- the model-facing properties of a FLAT catalogue can be shorter than the catalogue's: `brief_properties` (the same
  properties with short descriptions) or `typed_brief_properties` (only the argument names, each with its type and
  a short description; bounds, enums and nested shapes stay in the catalogue). Validation merges the catalogue's
  full schema back (`operation_schema`), so a call is checked against the detail the model did not read;
- `ComputeCatalogue` (`engine/domains/framework/compute_catalogue.py`) derives the specs from the operations' Python
  signatures (accepted keywords, required ones, simple defaults); `mech_compute`, `elec_compute` and `phys_compute`
  declare `operations = CATALOGUE_OF`. Other compute tools with an `_operations()` map can do the same.

## Structured results

`ToolResult.structured` is an optional JSON object (MCP `structuredContent`); the text `output` stays what the model
reads. One check, `validation.check_structured`, run by the loop right after the tool (`argument_check.checked_result`):
the payload must satisfy the schema of the operation the call names (when it declares one) and the schema the tool
advertises (`Tool.definition().output_schema`), validated exactly as a client would (an optional property set to
`null` is not dropped, unlike for arguments). Its mode:

- the model's own turns: `agent.tool_output_validation`: `warn` (default) drops an invalid payload with one warning
  per tool (the text output stays); `strict` (tests, development) turns it into an execution error; `off` no check;
- the MCP server: always `strict` (`DirectCall.output_validation`). Its only extra step (`mcp_server.structured_result`)
  is the presence rule: a successful result of a tool that advertises an `outputSchema` and returned no payload is
  read as JSON (checked by the same function) or becomes an execution error (`isError`). The spec requires it: "If an
  output schema is provided: Servers **MUST** provide structured results that conform to this schema" (2025-06-18 and
  2025-11-25 server/tools "Output Schema"), and the official SDK client raises "has an output schema but did not
  return structured content" on a success without it (mcp 2.3.0 `ClientSession.validate_tool_result`). So a
  structuredContent that violates the advertised schema is never sent, and neither is a text-only success for such a
  tool. A payload changed by the secret masking is checked again (it is a new value).

What `outputSchema` an operation tool advertises (`Tool.definition()`, `operations.common_output_schema`): its own
tool-level `output_schema` when declared; otherwise the operations' schema when EVERY operation declares the same one;
otherwise none. The spec allows nothing else: "`outputSchema`: Optional JSON Schema defining expected output
structure" and, in `schema.ts` (2025-11-25), "Currently restricted to type: "object" at the root level" with the shape
`{$schema?, type: "object", properties?, required?}` (2025-06-18: `{type: "object", properties?, required?}`), so an
`anyOf`/`oneOf` of the operations' schemas at the root is not a valid outputSchema; and an operation without a schema
could not conform. A tool without an advertised schema may still return `structuredContent` (an optional "JSON object
that represents the structured result of the tool call"); it is checked against its operation's schema.

Tools that advertise an `outputSchema` (every success path fills `structured`; the text stays what the model reads,
`function_tool()` never sends the schema): `octave_run` (D109) and the first wave of AR-8, chosen because every
success returns a stable record: `math` (compute: status, result, LaTeX, decimals, checks, verified), `search_code`
(hits: path, line, text, or count / symbol / similarity), `find_files` (files, total), `query_sqlite` (rows or the
tables), `hardware_sensors` (diagnostics: sensors, GPUs, notes, hot), the ML Research agent's `finetune_read` / `finetune_run`
(I213 M2: per-operation schemas, an object keyed by `operation` at the root; offered by mcp-serve when named, D116). `search_code` and `find_files` are in
`carlegid mcp-serve`'s default set, so MCP clients receive `structuredContent` from them. Each success path is checked
in strict mode by tests/unit/tools/framework/test_structured_results.py and through the official SDK client by
tests/clients/test_clients_mcp_structured.py. A new tool joins only when no success path can return a different
shape. The path is also used by MCP bridge tools whose servers declare one and by the executable example (b).

## Writing descriptions and schemas (conventions)

For the agents that rewrite the tools' descriptions; `tests/unit/tools/framework/test_tool_descriptions.py` checks
them against a baseline that only shrinks (`--shrink` after fixing).

- Description: what the tool does and when to use it, first sentence self-sufficient (listings cut on sentences:
  `brief_description`, `agent.tool_listing_sentences`). Budget 1,200 characters; per-operation detail goes into the
  catalogue, per-argument detail into the property descriptions.
- No claims the code does not make: not "exactly", "guaranteed", "always" (lint `claim:*`); say "computed by
  CarlEgid's code (deterministic; <model / norm / approximation>)".
- Every property has a `description` (`undescribed:*`) with its unit; a default goes into the schema's `default`, not
  only into prose (`prose-default:*`); closed sets are `enum`; bounds are `minimum`/`maximum`; dates `format`.
- Arrays type their `items` (`untyped-items:*`); objects declare their `properties` (`shapeless-object:*`) instead of
  listing keys in prose; an operation tool's `args` is exempt (its catalogue is the shape).
- Required means required: a property the tool defaults (e.g. a repository that defaults to the open project) is
  optional, with the default stated.
- Lenient values (TM-5): a value `run()` clamps, maps to its default (0 -> default) or ignores is never refused by
  the schema; the clamp or the fallback is stated in the description and tested. Bounds and enums only where the
  code rejects the value or would give a wrong result.
- Size (AR-23): `tests/unit/tools/framework/test_schema_tokens.py` fails when a tool's or a tool set's schema tokens
  grow more than 2% over `tests/support/schema_tokens_baseline.json`; a higher number needs the owner's OK written
  next to it (`owner_ok`), never a larger test context. Detail the model needs only sometimes goes into the
  catalogue (find_tools shows it on demand).
- Inventory: every runtime tool has one row in `docs/inventory/tools/*.md` (`scripts/dev/tool_inventory_coverage.py`).
- Operation tools: an `operations` catalogue (above) with a one-line summary per operation; flat tools tag nothing in
  prose, the per-operation `required` lives in the spec.
- Annotations: declare `destructiveHint`, `idempotentHint`, `openWorldHint` where they are facts (above).
- Structured results: declare `output_schema` (or per operation) only when `run` fills `ToolResult.structured`.

## Migration (October 2026)

The internal `parameters` attribute was renamed `input_schema` in every Tool class (586 declarations), its readers
moved to `definition()`, and `Tool.schema()` became the adapter call. No alias or fallback exists; the guard test fails
on any declaration or read of the old attribute. No tool definition is stored on disk in the old format (the MCP
catalogue stores server configurations; recipes and automations have their own `parameters`, unrelated to tools).
Then: strict argument validation, operation catalogues, the per-provider schema subset, the description and schema
review of every tool (TM-3, TM-4 and the domain groups; inventories in `docs/inventory/tools/`), path metadata
(TM-2), one argument dict (AR-3), one checked path for calls from outside a turn (AR-5), the schema-token ratchet
(AR-23) and MCP 2026-07-28 (TM-9). What changed for MCP clients and external extensions, and how it was verified:
docs/MIGRATION_REPORT_TOOL_MODEL.md.

## Not MCP

`group` and the rest of `ToolOps`, permission policies (`config/settings.yaml` `agent.permissions`), path rules, the
keyword-only selection, `ToolResult` extras (files, preview, cards, `enable_tools`, `end_turn`) and the CarlEgid
event stream are CarlEgid's own and are never part of a descriptor.

## MCP import and export

Protocol revisions were checked on modelcontextprotocol.io/specification/<version>/ (and the 2025-03-26 `schema.ts`)
on 2026-10-14. The current revision is 2026-07-28 (stateless: per-request `_meta`, `server/discover`, `resultType`,
`input_required` results instead of server-to-client requests); 2025-11-25 is the last revision with the `initialize`
handshake ("Legacy: ... 2025-11-25 and earlier", 2026-07-28 basic/versioning).

### Import: CarlEgid as an MCP client (`engine/integrations/mcp_bridge.py`, `mcp_remote_tool.py`)

- The remote descriptor (an SDK object, snake_case or camelCase, or a dict) is read once with
  `ToolDefinition.from_mcp` and kept whole on the tool (`McpTool.remote`: full description, schemas, title, annotations).
- **Annotations are hints that can only add caution** ("clients MUST consider tool annotations to be untrusted unless
  they come from trusted servers", 2025-11-25 server/tools). They are kept on the tool and shown (`mcp_describe`,
  `details()`, a log line), never a substitute for a real check. The deletion guard's explicit confirmation follows
  CarlEgid's own classification of what the tool does (its name, description and arguments: `tool_deletes.mcp_kind`);
  `destructiveHint: true` adds the tool to it only with `integrations.mcp_bridge.destructive_hint_confirms` (off by
  default since 2026-10-14: 17 of the 23 `@playwright/mcp` tools, click, navigate, fill..., declare it and would ask
  at every call). `readOnlyHint` never removes a classification and never loosens anything: every remote tool is a
  parallel writer (`project_writes` "files"), because CarlEgid cannot verify what it does (no trusted-server setting
  exists); no permission decision reads a hint.
- **What the model reads**: `[From MCP server <server>] ` + the server's description. A description longer than
  `integrations.mcp_bridge.description_chars` (600; 0 = never) is shortened at a paragraph or sentence boundary and
  says so; calling the tool with only `{"mcp_describe": true}` returns the full description, title, annotations and
  schemas from memory (no dialog, nothing reaches the server). A server whose own schema has an `mcp_describe`
  argument keeps its full description. The input schema is passed unchanged.
- `tools/list` is read page by page (`nextCursor`, at most 50 pages); `notifications/tools/list_changed` re-reads it
  and replaces only the connector's own tools (`follow_list_changed`); a server whose stream ends loses its tools at
  once, and with `reconnect` is started again after 1, 2, 4... s (`reconnect_max_s`, `reconnect_attempts` in a row).
  The name collision rules (a name held by another connector or by CarlEgid is refused, never replaced) apply at
  every registration.
- A JSON-RPC error of the server (for example -32602) or a result the SDK rejects (structured content that does not
  match the declared output schema) is a failed call, never a crash; `structuredContent` without text becomes JSON text.
- **Protocol era** (`engine/integrations/mcp_client_era.py`, SDK `mcp` 2.3.0). With
  `integrations.mcp_bridge.discover_probe` (default true) each session opens with the SDK's era probe
  (`mcp.client._probe.negotiate_auto`): `server/discover` first, then `initialize` on any error that is not a
  recognized modern one ("A client that supports both modern (per-request-metadata) MCP versions and a legacy version
  that requires an initialize handshake SHOULD probe with server/discover before sending any other request"; "The
  server returns any other error, or does not respond within a reasonable timeout: the server is legacy. Fall back to
  the initialize handshake", 2026-07-28 basic/transports/stdio "Backward Compatibility"). A server that speaks only
  2026-07-28 is reachable; every request then carries the per-request `_meta` (protocol version, client
  capabilities). **Cost**: an old server that never answers `server/discover` (it neither replies nor errors) waits
  the SDK's probe timeout, 10 s, at every start before `initialize`; a server that answers -32601 falls back at once.
  Off: `initialize` only, as before (a modern-only server then fails: "Legacy | Modern: Fails", basic/versioning).
  The test start (`POST /api/mcp/servers/{name}/diagnose`, the doctor's connector check) opens the handshake the same
  way and reports the protocol in use.
- At 2026-07-28 a new tool list is announced only on a `subscriptions/listen` stream ("servers that declared the
  listChanged capability SHOULD send a notification to clients that have opened a subscriptions/listen stream",
  server/tools): one is opened when the server declares `tools.listChanged` and `follow_list_changed` is on.
- **A Streamable HTTP server that dies**: over stdio the end of the stream says so; over HTTP nothing ends the session
  until a request fails, so a dead server kept its tools offered. `integrations.mcp_bridge.http_check_s` (default 30;
  0 = never) asks a connected HTTP server whether it still answers (`server/discover` at 2026-07-28, which clients "MAY
  call"; `ping` for the handshake revisions, since ping is not a 2026-07-28 request). No answer within 15 s, a refused
  connection or an HTTP error ends the session: the tools are removed at once and `reconnect` applies; a JSON-RPC error
  (-32601, -32602) is an answer. Measured with SDK 2.3.0: a 2026-07-28 session with an open `subscriptions/listen`
  stream also ends without the check (the transport fails to reopen the stream), the other sessions do not
  (`tests/unit/integrations/test_mcp_bridge_eras.py` pins both).
- **What a server may ask back** (`engine/integrations/mcp_client_features.py`, 2026-11-28): the session declares
  only the capabilities CarlEgid answers.
  - *roots*: the folders of the connector's `roots: [paths]`, as `file://` URIs; no `roots` = not declared.
  - *logging*: `notifications/message` goes to the engine log under the server's name; the last 20 lines stay on the
    connection (`McpBridge.describe()["log"]`).
  - *sampling* (`sampling/createMessage`): answered by the chat model of the call that is running, at most 2048
    tokens, text and images; a request with tools is refused (-32602). `ask` (the default) shows the request in the
    permission dialog every time (always asked: chat grants and full access never cover it); `auto` answers without
    asking; `off` does not declare it.
  - *elicitation* (`elicitation/create`, form and URL modes): the permission dialog shows a flat form built from the
    requested schema (text, number, integer, yes/no, one choice, several choices) and sends its values back with the
    decision (`POST /api/permissions/{id}` with `content`); the engine checks them against the schema again (a missing
    required field or a value outside the choices = `decline`). In URL mode it shows the address and opens it only on
    the user's click. Deny = `decline`; an expired or stopped dialog = `cancel`. There is no `auto`: the user always
    answers. `ask` (default) | `off`.
  - Sampling and elicitation are answered only while one of the server's own tools is being called (its chat sees
    the dialog and pays for the model); a request at any other time gets the error -1.
  - Policies: `integrations.mcp_bridge.sampling` / `.elicitation`, or the connector's own `sampling:` / `elicitation:`.
  - Results: every content type of the standard is read: text, image and audio (saved under `outputs/`), an embedded
    resource (its text, or its blob saved as a file), and a resource link (its URI, title and description).
- **Tools that do the same job** (`engine/integrations/mcp_duplicates.py`, TODO 8d and item 20, 2026-12-01): an MCP
  tool's job is the built-in it duplicates (the same name, or a known alias: `fetch` -> `fetch_webpage`,
  `brave_web_search` -> `web_search`...), else its own name. The selector applies two switches to a turn's list and to
  `find_tools`' results:
  - `integrations.mcp_bridge.builtin_duplicates` (also per connector): `both` (default, as before) | `builtin` (the
    MCP duplicate is not offered, the built-in in its place) | `mcp` (the built-in is replaced by its MCP duplicate
    while that connector is not failing).
  - `integrations.mcp_bridge.duplicate_ranking`: `latency` (default) | `off`. Of the connectors offering the same job
    only the best is offered: a failing one last (open circuit, or at least half of its last calls failed), then the
    lower measured median latency (`mcp_stats`, at least 3 calls), then the name. Only for jobs whose answer depends on
    the arguments alone (web search, page fetch) or connectors sharing a `duplicate_group` in their entries: two
    filesystem servers on different folders are not the same tool. The chat's sticky list keeps the duplicate it
    already offers, so a change of the measurements never reshuffles the cached prompt prefix; only a duplicate whose
    connector fails is replaced there.
  - Measured with CarlEgid's own test connector (`tests/support/duplicate_tools_mcp_server.py`, stdio, offline):
    `python scripts/eval/tool_selector_eval.py --mcp [--no-dense]`.

### Export: CarlEgid as an MCP server (`carlegid mcp-serve`, `engine/integrations/mcp_server.py`)

| Revision | Supported | What changes on the wire |
|---|---|---|
| 2024-11-05 | yes | descriptors: `name`, `description`, `inputSchema`; schema-invalid arguments: JSON-RPC -32602 |
| 2025-03-26 | yes | + `annotations`; JSON-RPC batches accepted ("MUST support receiving JSON-RPC batches", basic) |
| 2025-06-18 | yes | + `title`, `outputSchema`, `structuredContent`, elicitation (`enum` + `enumNames`); batches removed |
| 2025-11-25 | yes (latest) | input validation errors are `isError` results (server/tools "Error Handling"); elicitation as `oneOf: [{const, title}]`, form mode required |
| 2026-07-28 | yes, with `integrations.mcp_serve.revision_2026` (default true) | stateless: `server/discover`, per-request `_meta`, `resultType`, `ttlMs`/`cacheScope`, permission dialogs as `input_required` results (below); off: `server/discover` answers -32601 and a dual-era client falls back to `initialize` |

Authorization over HTTP (`--http`): an owner's API key, or with `integrations.mcp_serve.http_oauth` the MCP
authorization spec served by CarlEgid's own authorization server (protected-resource metadata RFC 9728, RFC 8414,
dynamic registration RFC 7591, code + PKCE S256, audience-bound tokens RFC 8707, revocation RFC 7009; the owner
approves each client in the interface): docs/CLIENTS.md "Signing in with OAuth", `engine/integrations/mcp_authorization.py`.

- Prompts (2026-11-28, `engine/integrations/mcp_prompts.py`): the capability `prompts: {listChanged: false}` in every
  revision. `prompts/list` offers the owner's saved prompts (`prompt-<name>`, each `{{variable}}` an argument, required
  unless it has a default) and custom agents (`agent-<name>`, one required argument `task`: the agent's role and
  instructions, fenced, then the task, for the client's own model; `ask_agent` is the tool that has CarlEgid's agent do
  the work). `prompts/get` fills one; an unknown name or a missing required argument is -32602. Text only, nothing
  runs; `integrations.mcp_serve.prompts: false` offers none. At 2026-07-28 `prompts/list` carries the cache hints.
- Progress (2026-11-28): a `tools/call` whose `_meta` carries a `progressToken` gets one `notifications/progress`
  per status line of the engine (`progress` 1, 2, 3..., no `total`; the line as `message` from 2025-03-26); at
  2026-07-28 the count keeps rising across the call's `input_required` rounds. No token, nothing sent
  (`carlegid_cli/mcp_serve.py` `Progress`).
- `initialize` answers the requested revision when supported, otherwise 2025-11-25 (2025-11-25 basic/lifecycle).
  Capabilities: `{"tools": {"listChanged": false}, "resources": {}}`, true to what the server does (it never sends
  the notification, no resource subscriptions).
- `tools/list`: pages of 100 with an opaque cursor; an unknown cursor is -32602 (2025-11-25 pagination).
- Descriptors are `Tool.definition().to_mcp()` (`mcp_server.describe`): the canonical definition, with the declared
  annotations over the derived ones ("Definition" above) and the advertised output schema ("Structured results").
  No destructive or idempotent hint is guessed. `ToolOps` is never exported. A tool that declares `mcp_note` (the
  fine-tuning tools) also carries, for every operation, its argument schema and its output schema as JSON Schema
  2020-12 conditionals under the same object root (`allOf: [{if: {properties: {operation: {const}}}, then}]`,
  `engine/integrations/mcp_descriptors.py`), because an MCP client has no `find_tools`; the note is appended to the
  description. The model's schema (`tool.schema()`, the AR-23 ratchet) is unchanged.
- `tools/call`: an unknown tool or arguments that are not an object are JSON-RPC -32602. The arguments are checked
  once, by the loop's strict check inside `_run_tool_safely` (`ask_agent`, which does not run there, calls the same
  `argument_refusal`): the intentional normalisations, the arguments of the operation the call names, the same
  messages a model reads. A refusal has `error_kind` `invalid_input`: an `isError` result for 2025-11-25 ("Input
  validation errors" are Tool Execution Errors), -32602 for earlier revisions, whose "Error Handling" lists "Invalid
  arguments" among the protocol errors. Every other failure (denied permission included) is an `isError` result with
  text content. There is no setting: `integrations.mcp_serve.validate_input` was removed (2026-10-14) because the spec
  makes the check mandatory and the loop's check is the only one.
- Structured output: checked as described in "Structured results" (always strict here); the secrets in its strings are
  masked, and the CLI sends it as `structuredContent` plus its serialized JSON as text (2025-06-18 and later only).
- `notifications/cancelled`: the call is stopped in the engine (`POST /api/mcp-serve/cancel` with the call's id), an
  open permission question for it is withdrawn and refused, and no response is sent (2025-11-25 cancellation).
- Permission dialogs use `elicitation/create` only with 2025-06-18 or later and only when the client declared the
  capability (form mode for 2025-11-25); otherwise, and on any answer that is not an explicit choice, the call is denied.
- The chat's read-only mode ("Plan first", `conversation.plan_mode`) holds for its MCP calls too (`call_context`): a
  tool that is not read-only is refused before any dialog.

**Long-running jobs and their results** (I213 M3 / M4: the fine-tuning runs).

- A feature module (I217): the fine-tuning belongs to the feature `finetuning` (`engine/core/features.py`, in the full
  profile; `features.disabled: [finetuning]` turns it off). Off, the ML Research agent's runs get no `finetune_read` /
  `finetune_run`, mcp-serve offers neither (even when named), lists no resource and reads none, and the start-up offers
  no interrupted run. Its packages (torch, transformers, peft, accelerate; bitsandbytes, liger-kernel, unsloth
  optional) live in the training Python (`feature_packages.ELSEWHERE`: never in `requirements/engine.txt` nor a
  profile lock, never installed by CarlEgid); the doctor's "Fine-tuning" row names the missing ones.
- The base, for every revision: `finetune_run start` / `resume` answer at once with an OPAQUE job handle (`ftj_` + 256
  random bits, `training/job_handles.py`), its lifetime (30 days from the start / resume, stated in the MCP
  description) and the job record. Only the handle's SHA-256 is stored (`<run>/job.json`), so the handle keeps working
  after an engine or mcp-serve restart. `finetune_read status` (handle or run name) gives step, loss, trained tokens/s,
  memory (estimated, peak VRAM, peak RSS), temperature, ETA, energy so far and a progress line
  (`training/job_status.py`); `finetune_run stop` asks the supervisor for a checkpoint, then the GPU is freed. An
  expired or unknown handle is a tool execution error (`isError`), never a protocol error.
- Results as resource links (`training/run_results.py`): the adapter folder, the merged GGUF, `metrics/run_metrics.json`,
  the loss chart PNG, `plan.json` and the comparison report, each with `mimeType` and `size`, are `ToolResult.resources`;
  the CLI sends them as `resource_link` content (2025-06-18 and later) and the small texts (16 KB at most) also as
  embedded `resource` content (every revision). A minimal `resources` capability (`engine/integrations/mcp_resources.py`,
  `GET /api/mcp-serve/resources`, `POST /api/mcp-serve/resource`): `resources/list` names the runs' results,
  `resources/read` opens one of them only (a resolved path that is a result of a run folder under the runs root;
  anything else is -32602 "Resource not found"); the folder as a JSON list of its files, the PNG as a blob of 8 MB at
  most, model weights never (a text with their path), `resources/templates/list` empty.
- Progress notifications are not sent: no call stays open (the job runs in the background) and the 2026-07-28 task's
  status is the progress.
- `ask_agent` is the second job tool (2026-12-01, `engine/integrations/mcp_agents.py`): `background: true` starts the
  agent in the background of the MCP session's chat (the chat's background tasks and agents map, the GPU slots, the
  chat model first; a finished run never wakes the chat) and answers at once with an opaque handle (`aaj_`, 24 hours,
  kept in the engine process: a restart forgets it). Two companions offered with it take `{handle}`:
  `ask_agent_status` (the agent's own result once it ended, and `task_state` = working / completed / failed /
  cancelled, a field of its own, so the agent's `status` COMPLETE / PARTIAL / ... is never overloaded) and
  `ask_agent_stop` (cooperative). Its `mcp_job` names no operation and a `background` argument: for a 2026-07-28
  request that declares the tasks extension the CLI sets `background` itself (unless the client set it), so the call
  answers a task; tasks/get reads `task_state` (failed = completed with an isError result), tasks/cancel is
  `ask_agent_stop`. Without the extension, or with `background: false`, ask_agent answers its result as before.

**The 2026-07-28 era** (`integrations/cli/carlegid_cli/mcp_modern.py`; checked on 2026-10-15 against
modelcontextprotocol.io/specification/2026-07-28/ basic, basic/versioning, basic/patterns/mrtr,
basic/transports/stdio, server/discover, server/tools and its `schema.ts`). Behind
`integrations.mcp_serve.revision_2026`, which the engine reports in `GET /api/mcp-serve/tools` (an engine that does
not report it = off; off, every request is served exactly as before).

- Era of a request: "A request carrying modern per-request `_meta` is served statelessly according to this revision.
  An `initialize` request selects legacy semantics" and "A dual-era server MAY serve both eras concurrently on the
  same endpoint or process" (basic/versioning). A request with `params._meta["io.modelcontextprotocol/protocolVersion"]`,
  or `server/discover`, is modern; `initialize` never is. Both eras run on the same stdio process.
- Every modern request needs `protocolVersion` and `clientCapabilities` in `_meta` ("A request missing any required
  field is malformed; the server MUST reject it with JSON-RPC error code -32602", basic). Another version is -32022
  with `data: {supported, requested}` ("it MUST respond with an UnsupportedProtocolVersionError listing the versions
  it does support", basic/versioning); `supported` also lists the handshake revisions, so a dual-era client falls
  back to `initialize`. Only `server/discover`, `tools/list`, `tools/call`, the `resources/*` methods and the tasks
  extension's methods are served (-32601 otherwise; `ping` is not a 2026-07-28 request). Every result has `"resultType": "complete"` ("Servers implementing this protocol version
  MUST include this field", schema.ts Result) and `_meta["io.modelcontextprotocol/serverInfo"]`.
- `server/discover` ("Servers MUST implement server/discover") and `tools/list` carry `ttlMs: 0` ("The response SHOULD
  be considered immediately stale": the owner's settings can change the offer) and `cacheScope: "private"`.
- **Permission dialogs as `input_required`** (Multi Round-Trip Requests, basic/patterns/mrtr): when the request's
  `clientCapabilities` declare elicitation (form mode), `tools/call` answers `{resultType: "input_required",
  inputRequests: {"permission": {method: "elicitation/create", params: {mode: "form", ...}}}, requestState}` and the
  client retries with `inputResponses` and `requestState`. The call stays suspended in the engine at its dialog;
  `requestState` is "attacker-controlled input", so it is HMAC-SHA256 protected ("servers MUST protect its integrity
  (e.g. HMAC or AEAD) and MUST reject state that fails verification", mrtr) with a per-process key, over the call's
  handle, the tool name, a digest of the arguments and an expiry (the permission timeout). Failed verification,
  expiry, another tool or other arguments is -32602; a retry without the answer is asked again. Without the capability
  the question is denied ("Servers MUST NOT send an inputRequests that the client has not declared support for",
  mrtr); a client that never retries is denied after the permission timeout or when stdin closes.
- **Chat**: "Servers MUST NOT rely on prior requests over the same connection to establish context" (basic
  "Statelessness"). The modern requests of one `carlegid mcp-serve` process share one CarlEgid chat of their own
  (never the handshake session's): it holds the audit entries, the start folder and the history, i.e. configuration
  of the process, not context a request sets. No choice crosses requests: the dialog offers only "Allow once" and
  "Deny" (no "always allow in this session", a session this revision does not have) and every call starts its own
  turn grants (`mcp_server.run_call`: `permissions.begin_turn`).
- **The `io.modelcontextprotocol/tasks` extension** (SEP-2663, `integrations/cli/carlegid_cli/mcp_tasks.py`), only
  when the request declares it in `clientCapabilities.extensions` (`server/discover` advertises it): a job operation
  (the engine's `jobs` in `GET /api/mcp-serve/tools`: `finetune_run start` / `resume`) asks its permission first as
  an `input_required` round trip, then answers `{resultType: "task", taskId: <the job handle>, status: "working",
  ttlMs, pollIntervalMs}`; the task is persisted by the engine. `tasks/get` maps the run's status (active ->
  `working`, stopped by the owner -> `cancelled`, ended -> `completed` with the status call's result, a failed run an
  `isError` result); `tasks/cancel` = `finetune_run stop`; its permission dialog (finetune_run's default policy asks)
  becomes the task's pending confirmation: `input_required` with a form elicitation in `tasks/get`, answered by
  `tasks/update` (no answer within the permission timeout = refusal). Unknown or expired task id: -32602; these
  methods from a request that does not declare the extension: -32021. The experimental 2025-11-25 tasks are not served.

Tests: `tests/clients/test_clients_mcp_serve_protocol.py` (per version, in process),
`tests/clients/test_clients_mcp_interop.py` (the official `mcp` SDK client against the real CLI server over stdio, at
every supported revision, 2026-07-28 included), `tests/clients/test_clients_mcp_serve_modern.py` (the 2026-07-28
era: envelope, -32022, `input_required` round trips, `requestState` tampering, the setting off),
`tests/unit/integrations/test_mcp_server_export.py`, `tests/unit/integrations/test_mcp_bridge_protocol.py` (the bridge
against a server built with the SDK: pagination, annotations as SDK objects, `list_changed`, a server that dies and
comes back) and `tests/unit/integrations/test_mcp_bridge_eras.py` (a modern-only server through the probe, the probe
off, the HTTP check). Jobs: `tests/clients/test_clients_mcp_finetune_interop.py` (the SDK client over stdio against
the real CLI server in front of a real engine in process, fake trainer: 2025-11-25 and 2026-07-28 with the tasks
extension, refusals, read-only modes, resume after an engine restart, under the network guard),
`tests/unit/integrations/test_mcp_finetune_jobs.py` (per-operation schema conformance, resources) and
`tests/unit/domains/science/mlresearch/training/test_job_handles.py`.
