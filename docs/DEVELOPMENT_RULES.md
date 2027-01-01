# CarlEgid development rules

Rules for anyone (people or coding agents) changing CarlEgid. They come from real regressions found while
building it; follow them literally.

## Repository, configuration and data
- The project is a Git repository: commit each coherent change (tests green). `data/` and `config/settings.local.yaml`
  are never committed (`.gitignore`); secrets never go in any file of the repository.
- `config/settings.yaml` holds generic defaults only; paths and values of one computer go in `config/settings.local.yaml`
  (merged over it). New settings: a default in settings.yaml + the dataclass field in engine/core/settings/. A key
  of a section read as a free mapping (integrations.<name>, calendar, agent.specialists.<name>, mcp_servers.<name>)
  also gets its field in engine/core/settings/integration_sections.py: an unlisted key is reported as a typo
  (a warning at load and in the doctor, never a stop).
- New third-party dependencies: add them to `requirements/engine.txt` (or `agent.txt` / `optional.txt`) and refresh the
  lockfile of that environment (`pip freeze`), then put back the environment markers `pip freeze` drops (a pin with no
  Windows build, e.g. `uvloop==0.23.0 ; sys_platform != "win32"`) and regenerate `scripts/dev/hash_lock.py --fetch`.

## Code and language
- All code, comments, docstrings, logs, tool descriptions and prompts in **English**.
- User-visible text: engine `msg("...")` / `mark("...")` (engine/core/i18n.py, literal strings with `{placeholders}`);
  interface `t("...")` (interface/js/i18n/index.js); static HTML `data-i18n`. English is the source language.
  Every new string is translated in the 8 catalogs `interface/i18n/{it,fr,es,de,pt,ru,zh,ja}.json`;
  `python scripts/i18n/extract_i18n.py --check` must be clean and `tests/integration/test_i18n.py` must pass.
- Match the surrounding code style, naming and comment density.
- Code quality (the owner's standing rule, 2026-10-21): every file written to the highest standard and maintainable
  first. No oversized file: one responsibility per module, split before a file grows past its structure limit
  (tests/test_structure.py and tests/support/structure_allowlist.json only shrink). Names say what the file, class or
  function does. Inside each module, logical sections separated by the repository's banner
  (`# --------------------------------------------------------------------------- #`) with a one-line comment saying
  what that section does; a module docstring states its purpose. Comments short and useful, never verbose. Code
  written for speed AND readability: the clearest fast form, no clever tricks without a comment, no dead code.
- Layout (the owner's standing rule, 2026-10-21): no loose files. Every script and module lives in a folder named for
  its kind (e.g. scripts/bench/, scripts/eval/, scripts/install/, scripts/launch/, scripts/dev/, scripts/ci/); a new
  file goes into the folder of its kind, or a new well-named folder is created for it. The tree is organised for
  maintainability, performance, modularity and scalability. tests/test_structure.py enforces it: no tracked file
  directly under scripts/; scripts/ folders only bench, eval, evolve, release, install, launch, training, i18n, dev,
  ci, trials; what only one operating system needs is in WINDOWS/, LINUX/ or MAC_OS/, what they share in scripts/; the
  repository root holds folders and only .gitignore, .importlinter, .pytest.ini, .ruff.toml, README.md, CLAUDE.md,
  CHANGELOG.md and LICENSE (a new folder kind or root entry only with the owner's OK). A script imports a sibling of
  another folder by putting that folder on sys.path (scripts/eval/run_eval.py); a test uses
  tests/support/script_folders.py.
- Import directions (AR-10): `.importlinter` (checked by tests/test_structure.py, by hand `lint-imports`): engine.core
  imports no engine package; storage, llm and sandbox stay below the rest (llm | sandbox above storage above core).
  A new upward import fails: move the code down; its ignore_imports list only shrinks.
- Service views (AR-11): a function that needs a few engine services declares the narrowest view of
  engine/core/service_views (groups.py, unions.py; ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox, MediaBackends,
  ToolCatalogue, Scheduling, McpAccess, AgentCatalogue, Presence, BrowserAccess, EditorAccess,
  BackupAccess, ChatActivity, MessagingChannels, ForgeAccess, SettingsView, or a union such as ChatMemory, ChatModels, ChatContext,
  ChatAgenda, ToolTurn, ChatWorkspace, McpTools, Channels, UserExtensions, PresenceMemory, ModelTools, TurnReview,
  GateTurn, CompatApi, EngineReadiness, ChatPresence, UnattendedRun, ... when it reads several groups), not
  EngineServices or Any; a component created on
  first use and kept on the services is declared as a field of the container (None until then), so a view can name
  it. The container is passed unchanged. A tool reads `context.services` through a view bound once per function
  (`services: SettingsView = context.services`): no `context.services.` is left in engine/ and the count stays at
  zero (tests/unit/core/test_service_views.py); an unannotated `services = context.services` is the whole container
  under another name: none is left (that count stays at zero). `ToolContext.services` is TurnServices (turns.py: what
  a turn reaches, every group but the backups, the forges, the readiness, the engine selector, the model folders and
  the title generator), and a view bound from it stays inside it (tested); AgentLoop and the proxies of an attempt or a
  container task (IsolatedServices, EnvironmentServices, the explorer's) hold TurnServices too, ChatRunner ChatTurns,
  SchedulerService ScheduledWork, the start-up EngineStartup, the shutdown EngineShutdown. A function taking the
  `services` parameter declares a view as well: the only one left is the composition root's job table
  (main.register_system_jobs, which hands the container to every job's owner; tests/support/whole_container.py).
- Interface types (AR-34, no build step): a JS file starting with `// @ts-check` is type-checked (strict false) and
  listed in `interface/jsconfig.json`; the list only grows (tests/interface/test_js_types.py). Stream events and API
  payloads are typed by `interface/js/types/*.d.ts`, generated from docs/stream_events.schema.json and
  docs/openapi.json (`python scripts/dev/js_typedefs.py` after either changes); a field the UI reads that the event
  registry lacks is added to engine/core/stream_event_types.py, not cast away. Check: `node
  scripts/dev/check_js_types.mjs` (TypeScript is a dev check only, pinned in scripts/dev/js_types/package.json, never
  shipped; it uses an existing copy, e.g. VS Code's, until the owner OKs `npm install` there).

## Hardware- and installation-agnostic
- Never tune for one machine. Use adaptive policies from detected facts (VRAM, loaded models via Ollama
  `/api/ps` and `/api/show`, model size and architecture, MoE or not, OS, installed tools). Behaviour on a big GPU
  where everything fits must not get worse.
- Never install anything automatically; detect, degrade gracefully, and tell the user how to install.

## Ports of hot modules (I217 M5)
- A function found HOT by a measure (a micro-benchmark in `bench/engine_micro`, a loop stall, a turn phase) and that
  someone wants to make faster becomes a PORT in `engine/core/ports.py`: a pure function (data in, data out: no
  services, no I/O, no global state), its pure-Python REFERENCE kept where it was written (`<name>_reference`), the
  public name calling `resolve("<port>")`. A faster implementation (a native wheel: Rust with PyO3 / maturin, C++ with
  nanobind; or a library) is only a CANDIDATE "module:attribute" of the port.
- `tests/unit/core/test_ports_contract.py` runs the golden and property cases of every port against EVERY implementation that
  imports: a candidate is used only with exactly the reference's results. `CARLEGID_REFERENCE_PORTS=1` forces the
  references; `GET /api/system/performance` says which implementation runs.
- A native build only where the port's micro-benchmark still shows a gap after the Python is right; never a
  dependency of the minimal profile; work above ~5 ms releases the GIL or runs in `asyncio.to_thread`.
- The native candidates live in one optional Rust library, `native/carlegid_native` (PyO3, built per user by
  `scripts/install/build_native.py`, loaded lazily by `engine/core/native_library.py`; docs/NATIVE.md). Their Python
  adapters are in `engine/core/native_ports.py` and do not import when it is not built. A contract change raises the
  library's API number.

## Prompt-cache contract (performance)
- Within a turn every request to the model must be a **byte-exact prefix-extension** of the previous one, except at
  documented block-trim boundaries. New information is APPENDED (`AgentLoop.add_note` → step notes); never edit an
  earlier message; the turn note and the system prompt are fixed at the first request of the turn.
- `tests/unit/llm/context/test_turn_prefix_extension.py` and `tests/unit/llm/context/test_prefix_stability.py` must keep passing.
- Prompts must never exceed `num_ctx`: Ollama truncates silently. `OllamaClient` caps `num_ctx` at the model's
  maximum and refuses (ContextOverflowError, a clear message) a prompt that cannot fit it (engine/llm/context/call_context.py).
- Do not pad the CODING_MODE prompt (tests/unit/tools/files/test_coding_tools.py keeps it shorter than the general one); put guidance
  in turn/step notes, instruction packs or tool descriptions.

## Data in messages and tests
- Answers carry file-less "cards" as attachments (suggestions, sources, todos, verification, arena, plan...): code
  that reads attachments must never assume a `path`.
- Anything that touches messages, attachments or stream events needs a **multi-turn test** through the real
  ChatRunner (a second turn must work), not only a unit test.
- Every registered tool needs an explicit policy in `config/settings.yaml` `agent.permissions`; read-only tools
  are `auto` (tests/unit/core/test_tool_policies.py).
- Tools declare `input_schema` and are read through `Tool.definition()` (the canonical, MCP-shaped model); wire
  formats come only from its adapters (docs/TOOL_MODEL.md).
- HTTP contract (AR-13): a JSON route an external client calls (CLI, python-client, VS Code, JetBrains, browser
  extension) declares its answer with `**typed(Model)` (engine/api/contracts: extra="allow", only the fields the
  clients rely on); errors raise HTTPException (the one body of engine/api/errors.py: "detail" + "error" {code,
  message}). Any route change: `python tests/unit/api/test_openapi_contract.py --record` (docs/openapi.json, with
  the clients that call each path). The suite's response-contract guard fails a test whose typed route answers
  anything but what it would answer untyped. A new route only the web interface calls is typed too: the web-only
  operations without a model (files and streams only, each with its reason) are listed in
  tests/support/untyped_web_operations.json, a list that only shrinks.
- Features (I217 M2): every HTTP router is listed under its feature in engine/app/features.py ROUTERS (in its
  registration order; tests/unit/app/test_features.py fails for a router without one). `features.profile: full` (the
  default) must build exactly the application of before; a new feature gets a Feature entry and the profiles it
  belongs to. GET /api/features tells the clients what runs. A tool outside the catalogue that belongs to a feature
  of its own declares `requires_feature = "<name>"` and the place that offers it filters with `features.gated()`
  (the fine-tuning tools: the domain run, mcp-serve). Prompt text that names such tools follows the feature too: a
  playbook marks it as a `<!-- feature: <name> -->` ... `<!-- /feature -->` block (features.feature_blocks), a tool
  description gets a variant in tool_variants.py (ml_train's); packages a feature uses in another Python go to
  `feature_packages.ELSEWHERE` (probed there by the feature's doctor row, never part of a profile lock).
- Modules per job (I217 M4): every tool carries its feature as a toolbox group "feature:<name>"
  (engine/tools/framework/catalogue.py feature_of), so a project's toolbox picks the modules of its job (allow
  ["feature:core", "feature:coding"] / deny ["feature:media"]). A new built-in tool goes into the catalogue under
  its feature; the old group names keep their meaning.
- Memory release (I217 M4 b): a component that keeps something loaded (a worker process, a model, sessions) registers
  a Releasable in engine/app/release.py (how much is loaded, how to free what is idle), so GET /api/system/loaded
  shows it and "Free idle memory now" (POST /api/system/release) frees it — never while it is in use.
- MCP connectors on demand (I217 M4 c): `start: on_demand` + `idle_stop_s` on a mcp_servers entry
  (engine/integrations/mcp_on_demand.py): its tool list is remembered in data/mcp/tools_cache.json, offered without
  starting the server, which starts at its first call and stops when idle; `start: always` (default) is unchanged.
- Outbound HTTP (AR-20): build clients with `engine.core.platform.http_client.make_client(kind)` (local / online /
  stream timeouts, `pinned=True` for addresses that must stay public) and retry only through `retry_safe`; the owner
  of a long-lived client closes it when it stops. A new direct `httpx.AsyncClient(` fails
  tests/unit/core/platform/test_http_client.py (the remaining sites only shrink).

## Security (do not weaken)
- Permission-gated actions stay gated; network (non-owner) users get no computer access; nothing listens to the
  Internet. Destructive actions always need an explicit confirmation. No guardrail removal, no sexual/explicit
  content features. Interactive web automation (click, fill forms) is allowed only as a permission-gated tool with
  explicit confirmation before submitting, sending, buying or logging in (queued in TODO.md). Voice cloning only with consent; the audio watermark stays on.
  `sudo` is never run by CarlEgid.
- SQLite durability (D89): WAL + `synchronous=NORMAL` + a daily checkpoint (`Database.checkpoint`, the "Database
  checkpoint" system job), never `synchronous=OFF` and never a rollback journal. A power cut may lose the last
  commits, never corrupts a database; crash-resume depends on it.
- SQLite schema changes (AR-16): a NEW numbered, idempotent step appended to the store's list (main database
  `engine/storage/main_migrations.py` MAIN_STEPS, knowledge index `KNOWLEDGE_STEPS`; mechanism `engine/storage/migrations.py`), never an edit of an old step or of the
  CREATE statements alone; then `python tests/unit/storage/test_store_migrations.py --record`. The test fails when
  a fresh store's schema differs from the one recorded for its last version.

## Decisions asserted by tests
The owner's decisions (TODO.md "Answered") that a test holds in place. Changing one of these invariants is the
owner's call, never a refactor's; tests/unit/core/test_decisions_table.py checks that every test listed exists.

| Decision | Invariant | Asserted by |
|---|---|---|
| D89 | Engine database: WAL + synchronous=NORMAL | `tests/unit/storage/test_review_sqlite_durability.py::test_database_uses_wal_and_normal_sync` |
| D89 | Daily WAL checkpoint job | `tests/unit/storage/test_review_sqlite_durability.py::test_checkpoint_job_is_registered_daily_and_runs` |
| D89 | Never synchronous=OFF, never a rollback journal | `tests/unit/agents/runs/test_crash_resume.py::test_database_durability_unchanged` |
| D65 | Hardware dialogs show the whole command | `tests/unit/domains/engineering/electronics/test_permissions_hardware.py::test_d65_hardware_dialogs_show_the_whole_command` |
| D67 | A command whose program is known only at run time asks | `tests/unit/security/guards/test_security_dynamic_commands.py::test_dynamic_programs_ask` |
| D80 | The fast speech model is never downloaded automatically | `tests/unit/assistant/speech/test_speech_model_consent.py::test_missing_fast_model_is_never_downloaded_by_a_transcription` |
| D83 | No personal default in the engine or the versioned config | `tests/unit/domains/humanities/society/test_privacy_personal_defaults.py::test_no_personal_default_in_the_engine_or_the_versioned_config` |
| D85 | The stable system prompt is a per-chat snapshot | `tests/unit/agents/prompts/test_stable_prompt.py::test_system_prompt_is_byte_identical_across_turns_with_memory_updates` |
| D86 | Side calls never wipe an active chat's prompt cache | `tests/unit/llm/residency/test_side_calls.py::test_side_call_waits_while_the_chat_turn_runs_and_runs_when_quiet` |

## Verification of every change round
1. `python -m compileall -q engine scripts tests`, `node --check` on changed JS, `ruff check engine scripts` clean
   (.ruff.toml: pyflakes + syntax errors only; re-exports of the split facades carry `# noqa: F401`).
2. Full suite: `~/miniforge3/envs/chatbot_llm/bin/python -m pytest -q` (all green, run twice if timing-sensitive),
   or the recorded pipeline `scripts/ci/verify.sh` (`verify.ps1` on Windows; no hosted CI): stage 1 the fast offline
   gate (ruff, structure, description lint, schema-token and the other ratchets, ~1 min), stage 2 the whole suite in
   10 shards compared case by case with the last recorded run, stage 3 the benchmarks only with `--stage bench`;
   each run is written to `data/ci/<commit>-<env-hash>.json`.
3. Restart: `LINUX/stop_carlegid.sh && LINUX/start_carlegid.sh`; `scripts/dev/check_ui.sh`.
4. Live: `python scripts/release/smoke_live.py --model <small model>` (8 multi-turn scenarios + the Python SDK's, scenario 9) and scan
   `data/logs/engine.log` for new ERROR lines. Open any smoke "note" with `--keep`: notes have hidden real bugs.
5. Benchmarks only with a free GPU and nobody using CarlEgid (`scripts/bench/run_coding_bench.py` refuses a busy GPU).
6. After every structural merge (AR-33, offline, no model): `python scripts/dev/structural_measure.py [--suites]`
   records schema tokens, the prompt size of fixed fixture turns, engine import / start time (and with --suites the
   targeted suites' time), the engine modules and RSS after import / start, and the engine micro-benchmarks
   (bench/engine_micro: the real hot functions on fixed inputs) in `data/bench/structural/<commit>.json` and compares
   them with the previous record; every flagged growth is explained or trimmed before the next structural step. It
   is also stage 1b of scripts/ci/verify.py (a size regression fails it, times are reported). A faster rewrite of a
   hot module shows as a smaller micro.<case>_s at the same input; at run time GET /api/system/performance gives the
   chat-turn phase durations and the event-loop stalls with their blocking code (engine/core/perf).
7. Live benchmark records (AR-33 b, GPU campaign): every coding-bench run writes `data/bench/runs/<run>/record.json`
   (scripts/bench/bench_run_record.py: time to first token median / p95, seconds per turn p50 / p95, prompt / prefill
   / prefix-cache tokens, prefill and generation tokens/s, cold or warm start, the fingerprint of
   scripts/bench/bench_fingerprint.py). `--cold` unloads the model first; cold runs are compared only with cold runs.
   The release gate judges the record too; a baseline of another setup is NOT COMPARABLE (exit 2), never a regression.

## Profile budget (T57 / T58, I217)
`python scripts/dev/profile_budget.py [--profiles ...] [--sizes 10 100 400 1000] [--turns 7] [--json out.json]`:
each profile (full, coding, minimal, custom = memory + voice) in a fresh process, offline (isolated settings, a
scripted model that answers at once, no local overlay, Kokoro's probe pointed at a missing voice Python): start
(build_services + create_app), first answered request from the process start, engine modules, RSS; GET
/api/features against the routers mounted, the tools registered and GET /api/config's features (mismatches listed);
per chat length the engine's ms per turn (median / p90 / max of 7 turns after a warm-up turn), the event-loop lag and
SQLite commits per turn. tests/tooling/test_profile_budget.py runs minimal, custom and full (coding with --run-slow)
against budgets of several times these values. Compare only runs on the same machine at the same load.

Measured 2026-11-16 on G:001.0296 + the voice-probe fix, a laptop at load average 30-50 (Ollama busy, other test
suites running, `nice -n 15`): the times are an upper bound, the counts are exact.

| profile | start s | first request s | modules | RSS MB | routers | tools | jobs | mismatches |
|---|---|---|---|---|---|---|---|---|
| full | 14.2 | 19.3 | 1722 | 183 | 105 | 240 | 21 | 0 |
| coding | 4.9 | 11.4 | 1070 | 138 | 65 | 126 | 16 | 0 |
| minimal | 3.9 | 13.4 | 826 | 126 | 47 | 40 | 6 | 0 |
| custom | 6.2 | 13.2 | 1174 | 155 | 54 | 55 | 8 | 0 |

| profile | 10 msgs ms (med / p90) | 100 | 400 | 1000 | loop lag ms at 1000 | commits / turn (10 -> 1000) |
|---|---|---|---|---|---|---|
| full | 182 / 265 | 122 / 205 | 271 / 297 | 319 / 771 | 321 | 36 -> 45 |
| coding | 147 / 954 | 129 / 268 | 374 / 928 | 1026 / 2057 | 1056 | 36 -> 45 |
| minimal | 139 / 318 | 124 / 559 | 190 / 377 | 344 / 2413 | 513 | 36 -> 45 |
| custom | 337 / 594 | 219 / 285 | 270 / 566 | 384 / 963 | 224 | 36 -> 45 |

Before M1 (2026-10-21, research scripts on main 1e69617e, an idle machine, a different harness): ~27 ms a turn on a
short chat, 172 ms median (953 max) at 1000 messages, ~21 commits a turn (~120 at 1000), first request ~3.2 s and
179 MB. Not comparable with the table (load 30-50 here, the whole turn timed): the per-step before / after of M1 (each
step's own micro-benchmark: echo guard 0.4-0.9 s on the loop -> 0, vector matrix 566 -> 243 ms, delivery_check
5.1 -> 0.08 ms, settings YAML 162 -> 9 ms, backup query wait 80 -> 0 ms) is in the old TODO.md item 82, "PROGRESS
2026-10-21" (`git show 25303f38d^:TODO.md`). The measurement found one cost: GET /api/config
probed Kokoro (`import kokoro` in the voice environment, 12-50 s on this machine) in every profile, also without
voice; it now asks only when the voice feature runs.

## Parallel work by several agents
- Each agent owns a set of files; other shared files only with small anchored edits, re-reading right before each
  edit. Run your own tests with `nice -n 19`; when an unrelated test fails while others are editing, rerun once and
  report it instead of "fixing" their files.
- Do not restart the live engine (8780/8781) while others work; use a staging copy of `config/settings.yaml` with
  other ports and its own data folder: `scripts/dev/staging.py` makes, starts and stops one (docs/STAGING.md).
