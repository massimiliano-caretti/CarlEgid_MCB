# Tool-model migration: final report (TM-6, 2026-10-15)

The owner's requested final report of the October 2026 migration of every CarlEgid tool to one canonical, MCP-shaped
tool model. Measured on branch `tm6-final` (from main 83b701a1, where every migration branch is merged: TM-1..TM-4,
TM-9, TM-2, AR-3/4/5/23/24/33a). Reference documentation: [TOOL_MODEL.md](TOOL_MODEL.md). Inventories:
[inventory/tools/](inventory/tools/) and [inventory/AGENT_DESCRIPTORS.md](inventory/AGENT_DESCRIPTORS.md).

Sections 1-7 are schema conformance, protocol interoperability and execution correctness, measured offline with no
model. The quality of a live model's tool choice (TM-7: natural requests, ambiguity, cases where no tool should be
used) was measured afterwards, on 2026-12-01: section 8.

## 1. Architecture decisions

| Decision | Where it lives | Why |
|---|---|---|
| ONE tool model, shaped exactly like the MCP descriptor (`name`, `title`, `description`, `inputSchema`, `outputSchema`, `annotations`) for static tools, domain-agent tools, turn-time tools, MCP bridge tools and `ask_agent` | `engine/tools/framework/definition.py` (`ToolDefinition`), `Tool.definition()` | one source for the agent loop, the context budget, the MCP export and the import; no translation layer to drift |
| CarlEgid's operational metadata (`ToolOps`: group, read_only, path scopes, parallel-writer class, outward, offline_only...) stays separate and is never exported | `ToolOps`, `Tool.ops()` | the permission path reads facts CarlEgid enforces; a client never sees internal policy |
| Annotations are hints only, never a permission input; only true facts are derived (`readOnlyHint`; `openWorldHint` for outward / offline-only tools); `destructiveHint` / `idempotentHint` only when declared | `derived_annotations()`; the reviews declared verified hints on 541 of 556 tools | MCP: "clients MUST consider tool annotations to be untrusted"; before, every non-read-only tool was published `destructiveHint: true` and only the web group `openWorldHint: true` |
| Adapters are the only conversions: `function_tool` (Ollama / llama.cpp / OpenAI wire format), `to_mcp`, `from_mcp`, `describe_tools_as_text`, and `provider_tools` (per-server schema subset: keywords a server drops are moved into descriptions, never lost) | `definition.py`, `schema_subset.py` | the schema the model is shown matches what the server can carry |
| Strict argument validation by default for the model's own calls (`agent.tool_argument_validation: strict`, draft 2020-12 through `jsonschema`), after documented normalisations (type coercion, enum case, optional null = absent), on ONE normalised dict that is validated and then run | `arguments.py`, `validation.py`, `argument_check.py` | evidence: of 4,095 recorded real calls, 52 (1.3%) would be refused, 46 of them had failed anyway; the remaining 6 were schema bugs, fixed |
| The MCP server is always strict (input and output), whatever the model-side settings | `mcp_server.DirectCall` | MCP: "Servers MUST validate all tool inputs"; "Servers MUST provide structured results that conform to this schema" |
| Operation catalogues: a multi-operation tool shows the model an operation enum + one args object (or brief / typed brief flat properties); the full per-operation schema validates the call and is shown on demand by find_tools | `operations.py` (212 tools, 1,769 operations) | small local contexts: schema tokens stay at or below the pre-migration size while validation gets more precise |
| Lenient values (TM-5): what `run()` clamps, defaults or ignores is never refused by the schema | every review group, tested | strict validation must not refuse calls that worked |
| One checked path for calls from outside a model's turn (`invoke_tool`, origin scheduler / api / internal; `agent.checked_outside_calls`) | `engine/agents/loop/invoke.py` | the same validation, path rules and audit for scheduler, API and arena calls (AR-5) |
| Path metadata declared, not guessed: `path_arguments` per tool and per operation, `path_objects` for nested objects; census test | `call_paths.py`, `test_path_census.py` | every path a call touches reaches the permission checks and the network-user guard (TM-2) |
| Ratchets that only shrink: description lint, schema tokens (+2% tolerance, `owner_ok` for approved growth), structure | `tests/support/*.json` | regressions in description quality or prompt size fail the suite |
| MCP 2026-07-28 served and consumed alongside the handshake revisions (dual era) | `mcp_modern.py`, `mcp_client_era.py` | the current revision is stateless; old clients and servers keep working |
| SE-Personality stays a native runtime, not tools (section 6) | `engine/assistant/personality/` (removed in G:001.0626) | it is a state machine driven by time and turns, one instance per store |
| No internal JSON-RPC: local calls stay Python calls | the loop | no transport cost inside the engine |

## 2. Changes implemented (main, merged in this order)

| Item | Merge | What |
|---|---|---|
| Canonical model + `parameters` -> `input_schema` | 8d8a975c (in `tools-integrate`) | 586 declarations renamed, readers moved to `definition()`, no alias |
| Strict validation, catalogues, schema subset | f03cca5a | `check_arguments`, `operations.py`, `schema_subset.py` |
| MCP protocol export/import | 5814f3b9 `mcp-protocol` | per-revision descriptors, `isError` vs -32602, pagination, `list_changed`, annotations from the remote kept as hints |
| SE-Personality boundary | dbbbad4d `personality-tool-boundary` | sensors in `engine/core/platform/sensors.py`; `run_tests` outcome by name constant; TM1-TM4 of TODO_PERSONALITY (removed in G:001.0626) |
| Description reviews: humanities (61), arts + everyday (137), engineering + science (134) | 8f2e89fc, 27300f73, 99bf0bd0 | descriptions, schemas, annotations, catalogues checked against `run()` |
| TM-1 integration | 06cf5db0 `tools-integrate` | the branches above on one main; full suite 14,742 passed |
| AR-3 / AR-5 | 699e35b9 `ar-3-5-invocation` | one normalised argument dict; `invoke_tool` |
| AR-4 backup manifest | b2214ef5 `ar-4-backup` | every store of `data/` classified; SQLite backup API; credentials only encrypted (`backup.all_stores`) |
| AR-23 schema-token ratchet | 6afd01da | `test_schema_tokens.py`, baseline of 556 tools and 53 sets |
| TM-3 core review (98 tools) | b7dacf1e `tools-review-core-2` | lint 182 -> 0; schemas trimmed under main; six `owner_ok` entries |
| TM-2 + AR-24 | 30aef5de `tm2-ar24` | path metadata and census; network guard for the offline suite |
| AR-33 tier a | d3b404ad | `scripts/dev/structural_measure.py` |
| TM-9 MCP 2026-07-28 | 6e93cdbb `tm9-mcp-2026b` | dual-era server and client; `revision_2026`, `discover_probe`, `http_check_s` |
| TM-4 media / personal / formats / professional / computing (125 tools) | 7479659e `tools-review-media4`, 83b701a1 | lint 370 -> 0; typed brief properties; owner decisions applied |
| TM-6 (this branch) | `tm6-final` | consistency pass, inventory coverage check, executable examples, docs, this report |

TM-6 itself: the last two description-lint findings fixed (`delegate_parallel tasks[].task` described, the
"ALWAYS" claim of `list_agents` reworded; the description baseline is now empty), `remember_for_project.kind`
described, the agent snapshots regenerated (no difference), every ratchet `--shrink`ed (list_agents 212 -> 210),
`scripts/dev/tool_inventory_coverage.py` + its test, 12 inventory rows added, stale inventory numbers corrected,
`tests/support/examples/` (4 executable examples), [TOOL_MODEL.md](TOOL_MODEL.md) made coherent with the code,
README chapter "Tools and MCP", docs/CLIENTS.md protocol note.

## 3. Description-review inventory

Description lint (`tests/unit/tools/framework/test_tool_descriptions.py`): claims of exactness, undescribed
properties, prose-only defaults, untyped array items, shapeless objects, descriptions over 1,200 characters.

| Group | Tools | Lint findings before -> after | Inventory |
|---|---|---|---|
| core: code, git, files, desktop, web, orchestration (+ turn-time tools) | 95 + 3 | 182 -> 0 | [core.md](inventory/tools/core.md) |
| tools outside the review groups (registry, setting-gated, turn, channel, assistant, MCP) | 12 | 2 -> 0 (TM-6) | [core.md](inventory/tools/core.md) "Tools outside the review groups" |
| arts + everyday | 137 | 773 -> 0 | [arts-everyday.md](inventory/tools/arts-everyday.md) |
| engineering + science | 134 | 710 -> 0 | [engineering-science.md](inventory/tools/engineering-science.md) |
| humanities (+ domain framework) | 61 | 327 -> 0 | [humanities-misc.md](inventory/tools/humanities-misc.md) |
| media, personal, formats, professional, computing | 125 | 370 -> 0 | [media-personal-formats.md](inventory/tools/media-personal-formats.md) |
| agents (6 specialists, 44 domain agents) | 50 descriptors | every part present | [AGENT_DESCRIPTORS.md](inventory/AGENT_DESCRIPTORS.md) |

Coverage (`python scripts/dev/tool_inventory_coverage.py`): the runtime census has **567 tools** (556 in the
registry and the domain agents' sets, plus 4 setting-gated, 4 turn-time, 1 channel, 1 project-assistant tool and
`ask_agent`; 170 of them can be offered by `carlegid mcp-serve`) and **50 agents**; every entry has exactly one
inventory row, every row names a runtime entry, and a scan of `engine/` finds no Tool class outside the census:
0 problems. `tests/tooling/test_tool_inventory_coverage.py` fails when a new tool has no row.

Schema tokens (estimator of `context_builder.py`; numbers on main 83b701a1): default_tools 47,241 before the reviews
-> 43,683; hot conversation set 4,797 -> 4,328; hot coding set 6,289 -> 5,512. Growth approved by the owner
(`owner_ok`): 6 core tools (TM-3), business_plan / business_content_calendar / business_competitors, business_calc /
business_crm / fin_rates / legal_employment and the set domain:business 8,376 (TM-4).

## 4. Incompatible changes (external extensions, MCP clients)

CarlEgid's tool names and argument names did not change: **no tool or argument was renamed or removed** (checked in
every review group). What a client or an extension can notice:

**Arguments that became optional** (the tool already defaulted them): `repo` of git_status / git_diff / git_log /
git_commit / git_branch, git_start_branch.title, changelog_entry.section, code_navigation.action,
undo_changes.action, localize.question, list_directory.path, find_files.pattern, project_knowledge.action,
solution_search.query; blink_arm.target, blink_login.action, camera_clip.seconds, camera_configure.action,
camera_export.format, film_media.path, fitness_endurance.action, fitness_programme goal / level / days,
garmin_health.view, garmin_live.action, garmin_training.view, garmin_workout.action, graphics_colour.action,
graphics_icons.kinds, graphics_sizes.action, music_lyrics.action, music_profile.action, writing_news_export.format;
social_factor_analysis.method, news_sources / news_personal action, media_check.kind, history_offline_wiki.action;
remember.type; the full per-group lists are in the inventories.

**Arguments that are now required, or refused earlier**: no top-level argument became required. The operation
catalogues refuse, before the tool runs, a call that misses an argument its operation needs (e.g. arena apply without
arena_id, translation_memory lookup without segments, genealogy chart without person, schedule_task without the key
of its schedule type); values outside a closed set the code really enforces, ranges the code rejects and wrong
shapes (bbox not of 4 numbers, threshold outside 0-100...). These calls failed inside the tool before; now they are
`invalid_input` errors naming the field. New optional arguments the code already read: math variable / guess /
digits, elx_bench.set_quantity, bio_microscopy.threshold, chem_molecule.limit, chem_structure_file inchi / molblock /
size / atom_indices, bio_export.python_packages, elec_pvgis.place_name. Widened types: naval_hull_speed lwl / speed,
mech_fit.size, space_online.satellite, chem_molar_mass.formulas.

**Stricter validation**: the MCP server always validates arguments strictly: an invalid call is an `isError` result
for 2025-11-25 and 2026-07-28 clients and JSON-RPC -32602 for 2024-11-05 .. 2025-06-18; an unknown tool or arguments
that are not an object are -32602. An optional argument sent as `null` is treated as absent (at every nesting level).
Model-side callers using `agent.tool_argument_validation: report` keep the old behaviour; the MCP boundary does not.

**Removed setting**: `integrations.mcp_serve.validate_input` (2026-10-14): the check is mandatory and cannot be
turned off; a settings.yaml that still has the key keeps loading (the `integrations` sections accept any key) and
the key has no effect.

**Annotations no longer derived from the group**: the exported `destructiveHint` and `idempotentHint` are only the
declared ones (before: `destructiveHint: true` on every non-read-only tool); `openWorldHint` no longer follows the
"web" group (true for outward tools, false for offline-only domain tools, otherwise declared or absent). An absent
hint keeps the protocol's cautious default. Imported tools: a server's `destructiveHint` adds the deletion guard's
explicit confirmation only with `integrations.mcp_bridge.destructive_hint_confirms` (owner's choice: false), and
`readOnlyHint` never loosens anything (every remote tool counts as a parallel writer).

**structuredContent rules**: a tool advertises `outputSchema` only when it declares one or every operation declares
the same one (the spec allows only `type: "object"` at the root); a successful result of such a tool always carries
a conforming `structuredContent` (or it is an `isError` result); a non-conforming payload is never sent; secrets in
it are masked and the masked payload re-checked; `structuredContent` is sent only to 2025-06-18 and later, with its
JSON as text too. Today no registered tool advertises an output schema (none fills `structured`): clients see no
`outputSchema` from CarlEgid's own tools.

**Protocol**: `tools/list` pages of 100 with an opaque cursor (an unknown cursor is -32602); capabilities
`{"tools": {"listChanged": false}}`; 2026-07-28 served with `revision_2026` (default true): `server/discover`,
per-request `_meta`, `resultType`, `ttlMs: 0`, `cacheScope: "private"`, permission dialogs as `input_required` with an
HMAC-protected `requestState`, no "always allow" across requests. Connectors: `server/discover` probe first
(`discover_probe`, an old server that never answers costs 10 s per start), HTTP liveness check (`http_check_s`).

## 5. Data conversions: none needed

- No tool definition is stored on disk: descriptors are built from the code at call time (`Tool.definition()`); the
  MCP catalogue (`data/mcp_servers.json`) stores server configurations, not tool schemas; recipes and automations
  have their own `parameters`, unrelated to tools. A search of `engine/` finds no write of an input schema to a file
  or database (the only `inputSchema` serialisation is the text `mcp_describe` returns).
- Stored tool calls (chat history, task traces, audit log) keep the arguments as the model wrote them: normalisation
  works on a copy (the history is never mutated, for the prompt cache), and no argument was renamed, so old calls
  replay with the same names. The strict check was measured on 4,095 recorded real calls before it became the
  default (section 1).
- Settings: the new keys have defaults in code (`agent.tool_argument_validation`, `tool_output_validation`,
  `checked_outside_calls`, `integrations.mcp_bridge.*`, `integrations.mcp_serve.revision_2026`, `backup.all_stores`);
  an existing settings.yaml without them keeps working; the removed `validate_input` is ignored.
- Backups (AR-4): the restore follows the new manifest and archives written before it still restore.

## 6. SE-Personality

The self (`engine/assistant/personality/` and docs/PERSONALITY.md, both removed in G:001.0626) stays a native
runtime: it registers no tool, calls no registered tool, reads no tool definition; its model calls are structured
output, never tool calling;
it is one instance per engine on one store, driven by the scheduler and the chat runner's hooks. Its internal
functions were not turned into tools and no MCP export of its memories, events, sensors or controls was added
(rules in [TOOL_MODEL.md](TOOL_MODEL.md) "SE-Personality and the tool model"). Shared code lives in neutral modules
(`engine/core/platform/sensors.py` for the `hardware_sensors` tool and the self's body sense); it reads tool outcomes
through the tool's name constant and `ToolResult` (`RUN_TESTS_TOOL`, `ok`, `error_kind`).

Owner decisions of 2026-10-14 (TODO_PERSONALITY, removed in G:001.0626, "Found during the tool-model migration"; each behind a setting whose
default is the decision): TM1 a channel paired to the owner is the owner for the self only
(`personality.owner.paired_channels`); TM2 only the owner's coding turns are evidence
(`personality.owner.coding_evidence_only`); TM3 only a test run that ran counts (`agent.test_state_executed_runs_only`:
a refused, protocol or `invalid_input` call leaves the test state untouched); TM4 one self per store (an OS lock,
`personality.owner.store_lock`). TM5-TM7 of that list stay open.

## 7. Verification

Commands (Python `~/miniforge3/envs/chatbot_llm/bin/python`, from the repository root):

| What | Command | Result on `tm6-final` |
|---|---|---|
| Lint | `python -m ruff check .` | All checks passed |
| Schema conformance: every descriptor valid (draft 2020-12), contract, normalised arguments | `python -m pytest tests/unit/tools/framework/` | 75 passed |
| Description lint, schema tokens, structure ratchets | `python tests/unit/tools/framework/test_tool_descriptions.py --shrink` (and the same for test_schema_tokens.py, tests/test_structure.py) | no change left to shrink; description baseline empty |
| Agent snapshots | `python -m tests.support.agent_snapshot --write` | no difference (44 agents, 6 specialists) |
| Inventory coverage | `python scripts/dev/tool_inventory_coverage.py --check` | covered: 617 census entries, one inventory row each |
| MCP interoperability (official `mcp` SDK client against the real CLI server over stdio, every revision incl. 2026-07-28), per-version protocol, modern era, bridge eras | `python -m pytest tests/clients/test_clients_mcp_interop.py tests/clients/test_clients_mcp_serve_protocol.py tests/clients/test_clients_mcp_serve_modern.py tests/unit/integrations/test_mcp_bridge_eras.py tests/unit/integrations/test_mcp_bridge_protocol.py tests/unit/integrations/test_mcp_server_export.py` | 63 passed |
| Execution correctness: per-group schema / lenient-value / clamp tests, path census, invocation paths, executable examples | in the full suite | see below |
| Full suite (offline, network guard on, Ollama not used) | 10 contiguous parallel shards of `python -m pytest -q` | 15,704 passed, 78 skipped, 3 failed (857 test files) |

The 3 failures are the known environmental ones, failing on main too, each investigated in the logs: `test_browser_agent.py::test_real_headless_browser_fills_and_submits_a_local_form` and `test_browser_bench.py::test_end_to_end_on_the_real_engine_and_browser` ("BrowserType.launch: Executable doesn't exist at ~/.cache/ms-playwright/chromium_headless_shell-1243/...": the installed browser is revision 1248), and `test_graphics_svg.py::test_headless_browser_draws_without_scripts_or_network` (no headless browser starts, so the built-in rasterizer drew the SVG). No other test failed; no load-sensitive test failed. Skips: the `slow` and `network` markers (off by default) and optional programs not installed.

## 8. Limits and unverified items

- **TM-7, measured 2026-12-01** (`scripts/eval/tool_choice_live_eval.py`, the 80 cases of
  `eval/tool_choice/cases.jsonl` written before the run; qwen3.5:4b, the default model, through Ollama's /api/chat
  with the tool list a chat turn starts with: ToolSelector.select with the semantic extras, the settings' variants,
  provider_tools; temperature 0, no thinking, one request per case, no engine and no chat sent to CarlEgid; under the
  GPU lock, 280 s of requests). First reply scored:

  | Kind | Cases | Right tool | Arguments valid (strict, per operation) | Other |
  |---|---:|---:|---:|---|
  | natural | 40 | 37 (92.5 %) | 37 / 37 | 1 answered without a tool (n08 "remember": not offered, lean core set); n25 read_file instead of file_outline; n34 git_status before git_push |
  | ambiguous (either of 2) | 15 | 14 (93.3 %) | 14 / 14 | 7 of the 14 took the second tool; a08 used explore (a reasonable third choice) |
  | no tool needed | 15 | 14 answered directly | - | 1 false call (q11: canvas_document for a one-line rewrite) |
  | flat domain tools | 5 | 4 (80 %) | 4 / 4 | f02 took contacts_save instead of business_crm (both offered) |
  | catalogue tools | 5 | 4 (80 %) | 4 / 4 | c02: sql_database not offered, query_sqlite chosen (does the job) |

  No made-up tool name, no malformed arguments; find_tools was never called (every request had a fitting tool in
  its list: 97.5 % of the natural requests had their tool offered), so the "<tool> <operation>" detail flow is still
  exercised only by the stub-model tests. Median 2.2 s per request, p90 7.8 s, 4,433 prompt tokens on average (the
  definitions). The five flat tools' name-only schemas produced valid calls in all four hits (break-even, rates,
  Normattiva source, TFR). Repeat: `python scripts/eval/tool_choice_live_eval.py --model <m> --json out.json`.
- AR-9's wider point is open: example calls written inside descriptions and operation summaries ("e.g. ...") are not
  each executed by a test; the four executable examples cover the model, not every tool's prose.
- No registered tool fills `structured` yet: the structured-output path is exercised by the examples, the MCP bridge
  tests and synthetic tools, not by a production tool.
- The user manual chapter: the manual (`docs/manual/`) exists only in the export repository; this branch updates the
  dev README chapter "Tools and MCP" and docs/CLIENTS.md, and the manual's 6.1.1 / 6.5 / 10.7 must be carried over in
  the export (TM-8).
- Per-operation `path_scope` is not implemented (academic_paper `folder` is a write declared under a read scope).
- Prefill / prompt-cache effects of the schema changes are measured only live (AR-33 tier b, T3 / T28).
- The cross-client MCP matrix with real third-party clients (T54) was not run; interop is verified with the official
  SDK client only.
- Environmental: the 3 Playwright / Chromium headless tests fail on main too (installed chromium_headless_shell 1248,
  the package expects 1243); nothing was downloaded.
