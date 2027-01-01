# Tool review inventory: core group (October 2026)

Scope: every Tool under `engine/tools/{code,git,files,desktop,web}` and the individual tools of
`engine/tools/orchestration` except `find_tools`, `list_agents`, `delegate_task` / `delegate_parallel` and `ask_agent`:
100 registered tools plus the three turn-time tools `code_mode`, `run_helper` and `think` (installed per turn by
`engine/agents/loop/turn_tools.py`). `update_todos` lives in `engine/tools/personal` and is not part of this group.

Columns: D = description, S = schema, A = annotations (`ToolAnnotations`), C = operation catalogue, O = output schema.
Every tool got verified annotations; no tool got an output schema: none fills `ToolResult.structured` today.

## Rules applied to every tool

- Statements checked against `run()` and what it calls; claims the code does not make were removed.
- `required` lists only what `run()` needs; a value the tool defaults is optional, with `default` in the schema.
- No bound and no enum refuses what `run()` accepts: where the code clamps a number, maps an unknown value to its
  default or ignores it, the range or the fallback is in the property description and strict validation lets the
  value through (`tests/unit/tools/test_core_lenient_values.py`). Enums stay where `run()` refuses other values, or
  where a silent fallback would do the wrong thing (`forge_pr.method`: an unknown method would merge with squash;
  `shell_session.action`: an unknown action would run the command).
- The schemas of the tools sent on most coding turns (read_file, write_file, search_code, edit_file, run_shell,
  run_python, code_navigation...) were kept terse: the multi-turn prompt tests run at an 8,192-token context.
- Size (AR-23, `tests/unit/tools/framework/test_schema_tokens.py`): the reviewed schemas were trimmed back under the
  main-branch sizes. Descriptions keep what the model needs to choose and call the tool (and the corrections of false
  claims); how-to detail moved to the operation catalogues, which find_tools shows on demand ("<tool> <operation>")
  and which a refused call carries. Flat operation tools (arena, browser, python_dev, refactor,
  shell_session, math) send short property descriptions built by `operations.brief_properties`; the catalogue keeps
  the detailed ones and validation merges them back (`test_brief_schemas_keep_the_catalogue_detail`). Facts the code
  enforces anyway (secrets refused, hooks not run, size limits, sandbox details) live in its refusals and results,
  not in every prompt. Booleans no longer repeat `"default": false`; an empty `required` list is omitted.

## Per tool

| Tool | Changed | Notable corrections |
|---|---|---|
| apply_patch | D A | tolerant matching, apply-model fallback, 40-file limit, delete/rename refused, restore point stated |
| arena | D S A C | catalogue on `action` (run: task; apply: arena_id + attempt; discard/status: arena_id); `action` default run; `attempts` clamped 2-4 (no bound); coder agents may use the network; an unknown action is refused by run() too (it showed the status before) |
| ask_user | S A | `options`: only the first 5 used, each cut to 120 characters (no maxItems: real calls send 6) |
| browser | D A C | "always" claim removed; catalogue on `action` (open: url; click/type/select: ref; press: text); Playwright optional |
| changelog_entry | D S A | `section` optional (default Changed; unknown names fall back to Changed, so no enum) |
| check_app | D S A | needs a Chromium-based browser (see doctor); 120 s budget; screenshot location |
| check_links | D A | - |
| close_project | D A | unverified claim "the folder can no longer be changed" replaced by what it does |
| code_graph | D S A | `relation` described; `hops` clamped 1-4 (no bound); 40 rows per hop |
| code_mode | D S | the accepted subset listed accurately; `script` maxLength 4000 (run() refuses longer) |
| code_navigation | D S A | schema moved to `intel_schemas.py`; `action` optional (default definition); line/column 1-based |
| compile_latex | D A | relative path = working folder; destructive (PDF and aux files replaced, no restore point) |
| container_task | D S A | added 2026-11-07 (T46): N parallel isolated copies in the project's environment (.carlegid/environment.yaml), background; keyword-only, owner-only, policy ask; `attempts` clamped 1-4, `tasks` at most 4 |
| run_workflow | D S A | added 2026-11-07 (T26): starts / resumes a declarative workflow (.carlegid/workflows/*.yaml) as background sub-agents; keyword-only, owner-only; every start asks; `name="format"` returns the file format |
| create_document | D S A | title/subtitle/author described; defaults declared; font_size "10, 11 or 12" corrected (clamped 6-72); unknown formats ignored and unknown classes = article (no enums) |
| create_spreadsheet | S | `sheets[]` items got their shape (name, rows, formulas, chart); chart type falls back to bar (no enum) |
| deep_research | D S A | deep mode reads up to 24 sources (was "12"); unknown depth = effort-based choice (no enum) |
| download_file | D A | 2 GB cap; never replaces a file |
| edit_file | D S A | moved to `edit_schemas.py`; `replace_all` default; whitespace tolerance, near-match / apply-model fallback, syntax guard stated |
| edit_notebook | D S A C | catalogue (edit/insert need source); `position` default after (unknown = after, no enum); destructive (run executes code) |
| edit_sqlite | S A | `operations[]` items shaped (op / mode enums: writer.py refuses other values) |
| editor_context | D A | false "VS Code only" corrected: JetBrains IDEs too; 15-minute freshness |
| enter_worktree | D A | added 2026-11-06: the chat's isolated worktree (chat_worktree.start, as /worktree); asks; refused in plan mode, for a network user and in a delegated run |
| exit_worktree | D S A | added 2026-11-06: keep (no dialog) / merge (asks every time) / discard (explicit destructive confirmation); `action` enum: run() refuses other values |
| explore | D S A | `thoroughness` default medium with the real step budgets; unknown = medium (no enum) |
| extract_archive | D A | safety wording corrected (unsafe archives refused whole; links/devices skipped; "(2)" folder) |
| fetch_webpage | D S A | saved Markdown copy and preview; JS rendering with a Chromium-based browser when installed |
| file_outline | D S A | real language list (ast, tree-sitter, language server when installed); folder: first 40 files |
| find_files | D S A | `pattern` optional (default `**/*`); `*.py` matches only the top folder; `hidden` dot folders (never .git) |
| find_related | S A | `hops` clamped 1-3 (no bound); `path` default |
| forge_ci | D S A | `action` default status; unknown = status (no enum) |
| forge_issue | D S A | gh / glab "when installed and signed in" |
| forge_pr | D S A C | "always" claim removed; catalogue (comment: body; reply: thread_id + body; resolve: thread_id); destructive (edit, merge) |
| forge_review | D S A | properties described; read-only, network |
| generate_sbom | D S A | top-level manifests only; licences from installed metadata (offline) |
| git_bisect | D S A | `repo` already optional; `bad` default HEAD; `step_timeout_s` clamped 5-900 (no bound); 4,096-commit limit |
| git_branch | D S A | **`repo` was required but defaulted**: now optional; permission summary no longer shows "None" |
| git_clone | D S A | https only, 50 commits, clone untrusted until opened |
| git_commit | D S A | **`repo` optional** (was required); repository hooks are not run |
| git_commit_changes | D S A | `commits[]` items described; at most 8 commits |
| git_commit_plan | D S A | type default fix; properties described |
| git_diff | D S A | **`repo` optional** (real `{}` calls had been refused); untracked files not shown |
| git_log | D S A | **`repo` optional**; `count` clamped 1-100 (no bound) |
| git_push | D S A | "always" claim removed; remote default origin; never forced |
| git_start_branch | D S A | `title` no longer required (run() works with `name`); stash default false |
| git_status | D S A | **`repo` optional** (real `{}` calls had been refused) |
| hardware_sensors | D A | per-OS sources and the HOT rule |
| inspect_file | D S A | `max_lines` default 30; formats listed in run()'s real dispatch order |
| inspect_binary | D S A | new 2026-12-15 (RG-12): defensive, read-only inspection of own binaries and apps; `action` enum summary / headers / sections / imports / strings / apk / sourcemap (run() refuses others), default summary; `match` filters the listings; summary and source maps pure Python, readelf / objdump / strings / apktool -s in the document programs' sandbox (no network, input bound read-only, timeout, 64 MB output cap), missing program named with its install command; listings capped at 150 lines of 160 characters; an external .map is named, never opened (its own call, its own path check); no decompiler (rizin / jadx / Ghidra wait for the owner's OK); group code, keyword-only |
| install_package | D A | requirement names only (no pip options, paths, URLs); network |
| keyboard_key | D S A | backends "when installed"; destructive, open-world |
| keyboard_type | D S A | `text` described |
| lang_check | D S A | "offline" for build removed: network follows the sandbox policy |
| list_directory | D S A | `path` optional (default `~`); unverified localized-folder claim removed |
| list_fonts | D A | TeX Gyre / Latin Modern always listed; 300-name cap |
| load_instructions | D S A | returns the pack text; exact, case-sensitive names |
| localize | D S A | `question` optional (empty: the chat's last localization) |
| look_at_image_url | D A | declared read_only but saves the image: readOnlyHint false; local files: analyze_image |
| lookup_api | D A | sandbox and restricted-import fallback |
| math | D S A | "Exact"/"exactly" removed; `variable`, `guess`, `digits` added (the engine reads them); `substitutions` typed; order / digits clamped (no bounds); unknown domain = real (no enum) |
| minimize_failure | D S A | references to settings that do not exist removed (fixed ~120 s / 200 runs); unknown granularity = lines |
| mouse_click | D S A | properties described; unknown button = left (no enum) |
| multi_edit | D S A | moved to `edit_schemas.py`; `edits[]` described. Bare-string items are not edits (run() would read an empty old_text): the strict refusal stays; JSON-string lists/items are converted by arguments.py |
| mutation_test | D S A | Python and JS/TS; `max_mutants` clamped 1-60 (no bound) |
| ocr_document | D S A | `mode` default auto; legacy names (accurata/veloce) accepted, unknown = fast (no enum); 200-page limit |
| octave_run | new (D109, 2026-10-19) | GNU Octave in the sandbox, network off (refused without isolation); four short properties (code, script, inputs, timeout_s), 166 tokens; outputSchema declared; keyword only; policy ask; mcp-serve only with allow_modifying |
| open_path | D A | a relative path starts from CarlEgid's process folder; nothing comes back |
| open_project | D A | - |
| probe_function | D S A | `modes` default all; unknown names ignored (no enum) |
| project_knowledge | D S A C | `action` optional (default generate); catalogue (decision/incident: text); "dated" claim removed |
| python_dev | D S A C | moved to `python_dev_schemas.py`; flat catalogue on `action`; per-action operations: enum only for env (run() refuses others), the rest fall back to their default |
| python_session | D S A | outputs, reset/timeout/idle loss; one-off scripts: run_python |
| query_sqlite | D S A | `params` array or object (`:name` placeholders were promised but impossible) |
| read_feed | D S A | `limit` default 10, clamped 1-50 (no bound) |
| read_file | D S A | `start_line` / `byte_offset` defaults; `max_lines` context-dependent default, max 2000 |
| refactor | D S A C | moved to `refactor_schema.py`; catalogue (rename: new_name; change_signature: operation + parameter; move: path + new_path) |
| replace_symbol | D S A | `action` default replace |
| reset_python_session | D A | destructive (variables lost), idempotent |
| review_changes | D S A | added 2026-11-07 (T27): the review / security review of /review, /review-branch, /security-review for the model (review_panel, repo_security_scan for target repo); read-only (no edit, no run_tests, no model-queue ticket of its own), policy auto, keyword-only; `kind` enum: run() refuses other values; card kind "review" |
| run_helper | S A C | catalogue (create: name + code; run/remove: name); length and count limits run() enforces; `operation_args` set so its own `args` stays flat |
| run_python | D S A | defaults for filename/network/gpu; GPU also enabled when the code imports a GPU library |
| run_shell | D S A | "exactly" removed; "(Linux)" wrong: Git Bash / WSL bash / PowerShell on Windows |
| run_tests | D S A | minitest and julia in the framework list; `path` default |
| science_db | D S A C | every property described; `action` default search (other values refused); ra/dec bounds kept (run() refuses outside); `max_results` no bound (clamped); readOnlyHint false (saves raw answers); catalogue on `source` (per-source db / query / format, find_tools 'science_db <source>') |
| search_code | D S A | defaults declared; 120-line cap (`limit` up to 400, `offset` pages); unknown mode = content (no enum); context_lines clamped 0-5, or 'before,after' 0-20; `multiline`, `type` (rg file type; a common subset without ripgrep); `hidden` asks first, never .git |
| shell_session | D S A C | PowerShell when bash is missing on Windows; `timeout` default 300 (clamped); catalogue (run: command; start: command + name; logs/stop: name; watch: name or path + on / until, a streaming watch, T18; unwatch) |
| show_data | D S A C | every property described; `series[]` shaped; unknown chart = bar (no enum); catalogue on `kind` (table: path) |
| show_to_user | D S A | "Always" claim removed; Dailymotion; `items[]` shaped (url, caption, title, image, price, description, source) |
| solution_search | D S A C | `query` optional (where=licence needs none); catalogue on `where`; the `where` enum stays (run() has no step for another value) |
| sql_database | D S A C | catalogue on `action`; `max_rows` clamped 1-5000 (no bound); query does not work on SQLite (query_sqlite) |
| start_debugging | D A | in a specialist or plan turn it only returns the protocol text |
| system_volume | D S A C | catalogue (set: value); "up" and "set" above 0 also unmute |
| take_screenshot | D A | all screens; PNG in outputs; the vision answer can be wrong |
| team_task | D S A | `parts[].files` required (run() refuses a part without files); merge condition corrected |
| think | A | description already accurate |
| trace_execution | D S A | `max_events` default 400, clamped 10-5000 (no bound); sandboxed, network off |
| try_candidates | D S A | `candidates` clamped 2-5 (no bound); restore point and undo_changes |
| undo_changes | D S A | `action` optional (default list; unknown values list too, so no enum) |
| usage_examples | S A | at most 3 examples; `path` default |
| view_webpage | D S A | what it returns; Chromium-based browser "when installed"; siblings named |
| wait_for | D S A | `status` no longer claims a default; `timeout` default 60 capped by agent.wait_for_max_s; `condition` described |
| weather | D S A | the `variables` enum refused aliases run() accepts: plain strings now; days / past_days clamped (no bounds); unknown units = metric (no enum) |
| web_search | D S A | `max_results` default 8, clamped 1-25 (no bound); unknown kind = text (no enum) |
| write_file | D S A | relative paths go to the open project (else the working folder), not "the working folder"; restore point (undo_changes) |

Outside the group's scope, found by the enum audit: `list_agents.kind` refused values run() reads as "all": the enum
became `default: "all"` with the fallback stated. Every other enum of the group was checked against run(): action /
operation discriminators that run() refuses (code_navigation, lang_check, sql_database, edit_notebook, canvas_document,
python_dev, project_knowledge, refactor, browser, wait_for, system_volume, show_data, show_to_user, forge_pr, math,
code_graph, replace_symbol, science_db.source / action, solution_search.where), values the writers or helpers refuse
(edit_sqlite op / mode, edit_notebook.cell_type, math.direction, python_dev env operations, refactor.operation), and
two kept on purpose: forge_pr.method (an unknown method would merge with squash) and shell_session.action (an unknown
action would run the command under a permission dialog that does not show it).

## Tools outside the review groups (TM-6 coverage check)

`scripts/dev/tool_inventory_coverage.py` builds the runtime census (registry, setting-gated tools, domain agents'
tools, turn-time tools, the channels' and the project assistant's tools, the MCP export) and requires one inventory
row per tool. These tools belong to no review group above; their rows state the definitions as they are in the code.
Description lint: 0 findings for each (two fixed in TM-6). Hints: as exported by `Tool.definition()` (declared over
derived).

| Tool | Where it is offered | Notes |
|---|---|---|
| find_tools | registry (`engine/tools/orchestration/turn_control.py`) | readOnlyHint derived; with `agent.tool_operation_help` the description names "<tool> <operation>", which returns that operation's catalogue entry |
| delegate_task | registry (`engine/tools/orchestration/delegation.py`) | the `agent` enum is set per turn (definition built at call time); isolated=true runs a coder in a copy of the project |
| delegate_parallel | registry (`delegation.py`) | TM-6: `tasks[].task` described (the last `undescribed` finding); at most 4 tasks, the rest reported as not run |
| list_agents | registry (`engine/tools/orchestration/agent_list.py`) | TM-3 enum audit: `kind` lenient (unknown = all, default "all"); TM-6: the "ALWAYS" claim reworded (the last `claim` finding) |
| ask_agent | MCP export only (`engine/integrations/mcp_agents.py`), off by default (`integrations.mcp_serve.ask_agent`) | not in the registry; built per tools/list with the offered domain agents as the `agent` enum; read-only unless an agent is in `agents_modifying`; describe=true returns the agent's descriptor; background=true (2026-12-01) answers a job handle at once (its `mcp_job`: a 2026-07-28 task) |
| ask_agent_status | MCP export only, offered with ask_agent (`engine/integrations/mcp_agents.py`) | readOnlyHint, idempotent; {handle} -> the background run's status row: the agent's result once it ended and `task_state` (working, completed, failed, cancelled), a field of its own; tasks/get of an ask_agent task |
| ask_agent_stop | MCP export only, offered with ask_agent (`engine/integrations/mcp_agents.py`) | readOnlyHint false, not destructive, idempotent; stops a working background run (cooperative); tasks/cancel of an ask_agent task |
| notebook_list | MCP export only, off by default (`integrations.mcp_serve.codicebook`, `engine/integrations/mcp_notebooks.py`) | readOnlyHint, idempotent; the caller's CodiCEBooks |
| notebook_read | MCP export only, with notebook_list (`mcp_notebooks.py`) | readOnlyHint, idempotent; each output says whether it ran on this machine or is only stored in the file |
| notebook_runs | MCP export only, with notebook_list (`mcp_notebooks.py`) | readOnlyHint, idempotent; the notebook's run records (NB-6) |
| notebook_edit | MCP export only, only when named in `integrations.mcp_serve.allow_modifying` (`mcp_notebooks.py`) | not destructive; the owner's dialog on every call |
| notebook_run | MCP export only, only when named in `integrations.mcp_serve.allow_modifying` (`mcp_notebooks.py`) | destructive; needs the kernel switch and the notebook's permission; the owner's dialog on every call |
| remember_for_project | the project assistant's chats, editors only (`engine/agents/specialists/project_assistant.py`) | TM-6: `kind` described (fact / decision / convention) |
| project_memory | registry, coding group (`engine/tools/code/project_memory.py`, store `engine/coding/turn/project_memory.py`) | added in G:001.0383: destructive false, idempotent true, openWorld false (declared); save / delete / list one fact per memory in the project's own `.carlegid/memory/` with the index `.carlegid/MEMORY.md`; asks no permission; refused in an untrusted project, for a network user and in a temporary chat |
| run_skill | turn-time, when forked skills exist (`engine/tools/personal/skills.py`, offered by `engine/agents/loop/turn_tools.py`) | the skill names are the `name` enum of the turn |
| list_open_chats | registry, only with `server.chat_messaging_tools` (`engine/tools/personal/chats.py`) | readOnly, idempotent, openWorld false (declared); no dialog (the user's own chat list) |
| send_to_chat | registry, only with `server.chat_messaging_tools` (`chats.py`) | destructive false, idempotent false, openWorld false (declared); asks unless allowed; a confidential chat's message passes the remote-destination gate |
| remember_where | registry, only with `memory.photo_memories` (`engine/tools/personal/photo_memory.py`) | destructiveHint true, idempotent false (declared); needs the camera frame of the message |
| recall_where | registry, only with `memory.photo_memories` (`photo_memory.py`) | readOnly, idempotent, openWorld false |
| investigation | registry, only with `agent.investigation`, keyword-only (`/investigate`) or an investigation open in the chat (`engine/tools/personal/investigation.py`) | destructive false, idempotent false, openWorld false (declared); reads and writes its own store only; `start` fills in a notebook the owner opened, it cannot open one |
| mod_create | registry, only with `interface.mods`, keyword-only (a theme / panel / status line / slash command / mod request, `engine/agents/tool_choice/tool_selector/request_words.py`), owner-only (`engine/tools/personal/mod_create.py`, engine/assistant/interface_mods/) | added 2026-12-15 (RG-9, owner's OK): destructive false, idempotent false, openWorld false (declared); a DRAFT mod in the mods' own manifest and validation, saved NOT enabled under a new name (never replaces a mod); a `kind: interface_mod` chat card previews it and enables it with one click (also Settings > Mods); anything naming the chat bar (--cmp-* tokens) refused; policy auto |
| create_3d_scene | registry, only with `scene3d.enabled`, keyword-only (a 3D scene / animation / video or a Blender render, `engine/agents/tool_choice/tool_selector/scene3d_words.py`) (`engine/tools/media/scene3d.py`, engine/formats/scene3d/, docs/SCENE3D.md) | added 2026-12-17: readOnly false, destructive false, idempotent false, openWorld false (declared); a flat spec (length, sea, light, clouds, synthetic people, gulls, shot, quality) validated by engine/formats/scene3d/spec.py, rendered by tested Blender kits in the task sandbox (network off), EEVEE on the GPU held through the GPU coordinator with the language models unloaded first, Cycles on the CPU otherwise; MP4 + poster marked as AI-generated, structured result; refused in a news turn and for real or named people; policy ask |
| find_3d_asset | registry, only with `scene3d.enabled` and `assets3d.enabled`, keyword-only (a request to find / download 3D models, HDRIs or textures, `scene3d_words.ASSET3D_REQUEST`) or enabled by create_3d_scene when a scene has a gap (`engine/tools/media/assets3d.py`, engine/integrations/assets3d/, docs/SCENE3D.md "Assets from the web") | added 2026-12-17: readOnly, idempotent, openWorld true (declared); searches Poly Haven and ambientCG (CC0), Sketchfab (CC0 / CC BY, downloadable only) only with `assets3d.sketchfab`; nothing downloaded; results cached; policy auto |
| fetch_3d_asset | registry, same gate as find_3d_asset, keyword-only or enabled by find_3d_asset (`engine/tools/media/assets3d.py`, engine/integrations/assets3d/fetch.py) | added 2026-12-17: readOnly false, destructive false, idempotent true, openWorld true (declared); confirms itself: the dialog is always asked (full access too) with licence, author, size and source; size cap `assets3d.max_download_mb`; sizes / MD5 / file bytes / glTF references / archive members checked; owner-only, interactive only; into the 3D library under data; policy ask |
| game_playtest | registry, only with `games.godot_bridge`, keyword-only (a request about Godot, `engine/agents/tool_choice/tool_selector/game_engine_words.py`), owner-only (`engine/tools/code/game_playtest.py`, engine/integrations/games/, docs/GAME_BRIDGE.md) | added 2026-12-28 (owner's OK 2026-12-22): readOnly false, destructive false, idempotent false, openWorld false (declared); plays a scratch copy of the project in bubblewrap (no network), only the actions the game declares, by the chat's model or a script; answers with each check passed or failed and the episode log; policy ask |
| delegate_to_harness | registry, only with `coding_harnesses.enabled`, keyword-only, owner-only (`engine/tools/code/harness_delegation.py`, engine/coding/harnesses/) | asks every time; runs OpenCode, pi or Hermes Agent in the run_shell sandbox against CarlEgid's /v1; a summary, the files changed and the diff |
| external_chats | registry, only with `agent_bridge.enabled`, keyword-only (Claude / Codex named), owner-only (`engine/tools/orchestration/external_chats.py`, engine/integrations/agent_bridge/, docs/AGENT_BRIDGE.md) | readOnly, openWorld false (declared); no dialog; list / read the chats of Claude Code and Codex on this computer, read from the files' end, masked, fenced as untrusted data |
| external_chat_send | registry, only with `agent_bridge.enabled`, keyword-only, owner-only (`external_chats.py`, `agent_bridge/send.py`) | outward: its dialog every time with the exact text; send (chat / fork / new) and relay (two dialogs: before the drafting agent reads, before its reply goes); read-only agents unless `agent_bridge.allow_edits`; never into a chat open in a window; hourly cap and relay-streak guard |
| wiki_read | registry, only with `llm_wiki.enabled`, keyword-only (`engine/assistant/llm_wiki/tools/wiki_read.py`, docs/LLM_WIKI.md); MCP export with `llm_wiki.mcp_serve` | readOnly, idempotent, openWorld false (declared); a page with its record, an earlier revision, a source, SCHEMA / index / log |
| wiki_search | registry, only with `llm_wiki.enabled`, keyword-only (`wiki_search.py`); MCP export with `llm_wiki.mcp_serve` | readOnly, idempotent, openWorld false (declared); BM25 over the pages, no model |
| wiki_add | registry, only with `llm_wiki.enabled`, keyword-only (`wiki_add.py`); MCP export with `llm_wiki.mcp_serve` + `llm_wiki.mcp_add` | destructive false, idempotent false, openWorld false (declared); sources immutable, pages need provenance, a revision keeps the earlier one |
| wiki_check | registry, only with `llm_wiki.enabled`, keyword-only (`wiki_check.py`); MCP export with `llm_wiki.mcp_serve` | readOnly, idempotent, openWorld false (declared); deterministic health check (contradictions, gaps, orphans, stale, altered, unsourced, drift, old) |
| schedule_reminder | the remote channels' chats (`engine/integrations/channels/common.py`) | schedule_task's `schedule` catalogue; event / manual schedules refused (reminders at a time only) |
| send_to_phone | registry, owner only (`engine/tools/personal/phone_message.py`) | a message to the owner's paired messaging app (Telegram, or the paired Discord / Matrix); permission policy `ask`; openWorld (declared) |
| find_mcp_servers | registry, keyword-only, MCP-W on (the Agents-W chip; `engine/tools/web/mcp_web_tools.py`) | readOnly, openWorld (declared); the official MCP registry's matches with how each is reached, whether it needs a key, a price mention; untrusted descriptions |
| add_mcp_server | registry, keyword-only, owner only, MCP-W on (the Agents-W chip; `mcp_web_tools.py`) | destructive false, openWorld (declared); ALWAYS confirms (download size, folder or address); a server needing a secret is added only from Settings |
| mcp_resources | registry (`engine/tools/web/mcp_resources.py`) | lists or reads a connected MCP server's resources and prompts; a server's content is untrusted data |
| artifact_publish | registry, keyword-only (artifact / web page / dashboard words; `engine/tools/artifacts/artifact_publish.py`, docs/ARTIFACTS.md §6) | added 2026-11-15 (ART-A): destructive false, idempotent false, openWorld false (declared); creates an artifact (private) or a new version by id; `content` = the entry file; a stale `base_version` is refused naming the current one; emits a `kind: artifact` chat card; policy auto (the user's own artifact store only) |
| artifact_read | registry, keyword-only (`engine/tools/artifacts/artifact_read.py`) | added 2026-11-15 (ART-A): readOnly, idempotent, openWorld false (declared); record, versions, files of a version, the text of one file (20,000 characters) |
| artifact_list | registry, keyword-only (`engine/tools/artifacts/artifact_list.py`) | added 2026-11-15 (ART-A): readOnly, idempotent, openWorld false (declared); the turn user's artifacts, pinned first; scope / kind / query |
| chart_check | registry, keyword-only (`engine/tools/artifacts/chart_check.py`) | added 2026-12-15 (RG-1): readOnly, idempotent, openWorld false (declared); colours + background (+ mode, pairs) -> contrast, colour-blind pairs, categories, red/green, a checked palette; in mcp_server.DEFAULT_TOOLS |

## Incompatible changes (visible to MCP clients)

None renamed or removed. Relaxed (required -> optional): `repo` of git_status / git_diff / git_log / git_commit /
git_branch, git_start_branch.title, changelog_entry.section, code_navigation.action, undo_changes.action,
localize.question, list_directory.path, find_files.pattern, project_knowledge.action, solution_search.query. New
optional arguments: math.variable / guess / digits. Tighter through the new catalogues (calls run() refused anyway):
per-operation requirements of arena, browser, canvas_document, edit_notebook, forge_pr, project_knowledge, python_dev,
refactor, run_helper, shell_session, show_data, solution_search, sql_database, system_volume; item shapes of
create_spreadsheet.sheets, show_data.series, edit_sqlite.operations, team_task.parts (files).

## Numbers

- Description lint (`tests/unit/tools/framework/test_tool_descriptions.py`): 182 findings for the 95 listed tools
  before, 0 after (baseline shrunk); code_mode / run_helper / think are clean too (checked by the new tests).
- Recorded real calls (4,098, main checkout data) strict-checked against this group: 33 of 3,304 refused before (3
  of them had succeeded: git_status / git_log / git_diff with `{}`), 30 after, none of which had succeeded.
- Schema tokens (estimator of context_builder.py, AR-23 ratchet): main / this review before the trim / after.
  default_tools() 47,241 / 54,313 / 44,592; hot conversation set 4,797 / 5,419 / 4,546; hot coding set 6,289 /
  7,322 / 5,523; specialists coder 5,009 / 5,959 / 4,408, computer 1,930 / 2,818 / 1,659, documents 4,193 / 5,893 /
  3,825; every domain agent's set is below main too. Every tool of the group is within its main size + 2% but six,
  all above it because the description lint requires a description for every property that main left bare:
  create_spreadsheet 168 -> 270 (the `sheets[]` shape), git_commit_changes 145 -> 176, git_push 116 -> 139,
  forge_pr 313 -> 348, forge_issue 90 -> 105, forge_review 112 -> 127. The owner approved them on 2026-10-15
  (`owner_ok` in tests/support/schema_tokens_baseline.json).
- `tests/unit/integrations/forge/test_git_forge.py` runs again at 8,192 tokens (the review had raised its fixture to
  9,216; reverted, the schemas fit instead).
