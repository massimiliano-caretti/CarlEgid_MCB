# CarlEgid code review — 2026-10-06

Full read-only review of the code base (~130k lines: engine, interface, scripts) by 10 parallel reviewers, one per
area. Every item was traced through its callers and guards; most were reproduced with a snippet. "likely" = traced
but not reproduced (needs a real server, a missing tool, or timing). Nothing was changed by the review itself.

NOTE: another session (carlegid-mcb-df) was editing some of these files while the review ran (e.g.
engine/llm/context_calibration.py replaced fit_bounds.py, engine/api/compat_common.py, engine/llm/memory_planner.py).
Re-read each location before fixing: line numbers may have moved and some items may already be fixed.

Counts: critical 3 · high 23 · medium 52 · low 51.

Legend: [C] confirmed/reproduced · [L] likely · (new) = code written on 2026-10-06 (engine/coding/assist, replace_symbol...)

---------------------------------------------------------------------------------------------------------------------

## CRITICAL

| # | Where | Problem | Fix |
|---|---|---|---|
| C1 | engine/auth/access_policy.py:186, engine/api/dependencies.py:46, engine/main.py:204 | Loopback = owner and Host/Origin never checked: DNS rebinding lets any web page drive the whole API (chats, memories, agent with full_access). Live check: `Host: attacker.example` -> 200 with the chat list. [C] | Pure-ASGI check in NetworkGateMiddleware: Host must be 127.0.0.1/localhost/::1 or a LAN address of this machine; state-changing requests with an Origin outside the interface origins -> 403. |
| C2 | engine/api/compat_common.py:48, routes_openai_compat.py:325, routes_anthropic_compat.py:202, routes_responses_compat.py:236 | /v1 accepts cross-site `text/plain` POSTs (no preflight) and the default empty api_key trusts every local request: any web page can start an owner agent turn with computer access (read_file/fetch_webpage/recall auto -> exfiltration, memory poisoning). Live check: Origin evil.example + text/plain reached body validation. [C] | Require `Content-Type: application/json` (415), refuse requests with a browser Origin / `Sec-Fetch-Site: cross-site`, consider an API key by default. (With lan_access also C2b: main.py:208 CORS regex trusts any host on port 8781 -> build origins from this machine's addresses.) |
| C3 | engine/llm/ollama_client.py:218, engine/llm/residency.py:230; callers short_term_memory.py:195, batch_jobs.py:412, model_router.py:314, memory extractor | Side/background prompts are sent without num_ctx when the model was not loaded by the planner: Ollama loads it at its default (4096 here) and silently truncates 4.7k-6.9k-token summary/batch prompts (instructions lost). [L] | Side calls take num_ctx from memory_planner.options_for(model, min_ctx=prompt+reply); clip batch/summary input to the real context. |

## HIGH

### Security / isolation
| # | Where | Problem | Fix |
|---|---|---|---|
| H1 | engine/tools/git_tools.py:37 | git_status/diff/log (auto) run host git in the repo folder: the repo's own .git/config executes `core.fsmonitor`, `diff.external`, textconv. Reproduced: downloaded repo -> `git status` ran an arbitrary command. [C] | `-c core.fsmonitor= -c core.hooksPath=/dev/null -c diff.external= --no-ext-diff --no-textconv` (+ GIT_CONFIG_NOSYSTEM), or run read-only git in the sandbox. |
| H2 | engine/coding/shell_sessions.py:46,118 | shell_session and its background processes: no bwrap, no limits, full environment (tokens, SSH_AUTH_SOCK, D-Bus). After "always allow" every command runs on the host. [C] | Wrap with plan_for(PURPOSE_SESSION).prefix + limits; strip secret env vars. |
| H3 | engine/tools/sandbox.py:304-318 (home_toolchains) | `~/X/bin` on PATH binds the parent `~/X`: with ~/.local/bin, all of ~/.local (keyrings, evolution mail, Trash...) is visible in the "HOME hidden" sandbox. [C] | Bind only the bin folder (and known lib prefixes). |
| H4 | engine/tools/sandbox.py:79-84,350 | Cache allowlist bound read-write: sandboxed code can plant ~/.cargo/bin binaries, ~/.cargo/config.toml wrappers, gradle init.d scripts, pip wheel cache entries later run on the host; also exposes cargo/maven/gradle credentials. [L] | Only pure download caches, or per-sandbox overlays; never bin/config/init/credentials rw. |
| H5 | engine/tools/headless_browser.py:61,69; presentation_tools.py:65 | Restricted (network) users: only the first URL is checked; Chrome follows redirects / DNS rebinding to 127.0.0.1:8780 or the LAN and returns text/screenshots. frame_allowed uses httpx without network_limits. [L] | Refuse render_javascript/view_webpage/screenshots for restricted users or filter through a proxy; public_only_hooks in frame_allowed. |
| H6 | engine/permissions/grants.py:68-92 | A grant on a file in HOME becomes `file_write: [HOME]`: later writes to ~/.ssh/authorized_keys, ~/.bashrc are auto-approved. [C] | Never widen a grant to HOME or /; keep file grants exact; sensitive paths always ask. |
| H7 | engine/tools/usage_examples_tool.py:53 -> assist/usage_examples.py:221 -> assist/api_cards.py:291 (new) | usage_examples (auto, read-only, plan mode) and the automatic API card import modules with the project's own interpreter (.venv/bin/python) outside the sandbox: an untrusted repo runs code with no dialog. Reproduced. lookup_api shares run_json_script. [C] | Run run_json_script through sandbox.plan_for(network=False, project read-only); never import project-root modules without isolation. |
| H8 | engine/tools/wait_tools.py:101-104 | wait_for: `condition="FILE"` skips path rules (case mismatch with run()); no sensitive-path confirmation (regex returns the matching line of ~/.ssh/id_*); `http` condition is a no-dialog exfiltration channel. [C] | Normalise in target_paths; requires_confirmation for sensitive files; add to SENSITIVE_WHEN_SUSPICIOUS or limit http/port to loopback. |
| H9 | engine/personal/calendar_store.py:69-75,107-137; calendar_tools.py:79 | The owner's CalDAV calendar is returned to every user (network users included); CalDAV calls are synchronous on the event loop with timeout=None (a slow server freezes the engine). [C] | Remote events only for the owner context; asyncio.to_thread + timeout. |
| H10 | interface/js/utils/markdown.js:131 (+ dialog.js:14, toast.js:10) | DOMPurify defaults keep `id`/`style`: model output can create `<div id="dialog-layer" style="position:fixed;inset:0;opacity:.02">` before the real one, so permission dialogs render inside an invisible full-screen layer (click-jacking of Approve); same trick freezes #context-meter and hides toasts. [C sanitizer, L click-jack] | FORBID_ATTR id/style/name/srcset (or SANITIZE_NAMED_PROPS); keep element references captured at start-up. |
| H11 | interface/js/utils/markdown.js:131,158-180 | "Remote images only on click" bypassed: srcset, style url(), video/audio/source, svg image, input type=image load remote resources (verified in Chrome) = zero-click exfiltration; `<form>` + password inputs allowed (phishing). [C] | FORBID_TAGS form/input/button/textarea/select/video/audio/source/svg/math/style; forbid srcset/style. |

### Correctness / data
| # | Where | Problem | Fix |
|---|---|---|---|
| H12 | engine/coding/verification/loop_hooks.py:38-39,222-229 | A shell command that only mentions a test runner (`grep -rn pytest .`, `pip install pytest`, `pytest --collect-only`) is recorded as a passing test run; `pytest | tail` takes tail's exit code. The turn can be "verified" with no test run; it also skips code_verifier and the impact run. [C] | Anchor on the first command word; shell records without ids/counts are "unknown" unless non-zero; pipefail or detect pipes; no impact debounce from shell records. |
| H13 | engine/coding/checkpoints.py:97-107 (fed by file_tools.py:253, arena.py:270) | Undo stores text: non-UTF-8 files come back with U+FFFD and CRLF becomes LF. Reproduced: latin-1 file restored as different bytes. User data lost. [C] | Store original bytes; text only for diffs. |
| H14 | engine/agents/agent_loop.py:113 (EDITING_TOOLS), :885-898; review/evidence_port.py:29,180; verification/loop_hooks.py:36,211; attempts.py:25; task_store.py:63 (new) | replace_symbol writes files but is in no EDITING_TOOLS set: turns that edit only with it skip verification, review, delivery report and hooks; tests run before a replace_symbol/refactor are still "after the last edit". [C] | One shared set of file-changing tools; treat any result.edit_texts / changed_files as an edit everywhere. |
| H15 | engine/llm/context_builder.py:62,428-434 | Fixed 3.5 chars/token: CJK/Cyrillic text (zh/ja/ru UI) or dense code overflows num_ctx -> silent truncation. [L] | Learn a per-model chars/token ratio from prompt_eval_count (worst case), or count CJK chars ~1 token. |
| H16 | engine/llm/context_builder.py:80-82,133-139; agent_loop.required_context | Reply reserve capped at 25% of the context, below the expected output (thinking + write_file 6144): prompt + answer > num_ctx, Ollama shifts and drops the system prompt mid-answer. [C] | required_context/min_ctx use the uncapped reply; cap num_predict instead when memory forces it. |
| H17 | engine/maintenance/backup_manager.py:104 (+ _prune 86-88) | Restoring the oldest of 14 backups first creates a safety backup, prune deletes the one being restored -> FileNotFoundError, backup lost. Reproduced. [C] | Copy/extract the source before create_backup(), or exclude it from prune. |
| H18 | engine/scheduler/schedule_rules.py:37,93-99; task_store.py:133; calendar_store.py:47-56 | DST: naive times get today's offset; daily/weekly rules keep a fixed offset -> runs an hour early and twice; events/reminders after the change off by an hour (also .ics/CalDAV). Reproduced (Europe/Rome). [C] | Build naive local candidates and .astimezone() per date (or ZoneInfo). |
| H19 | engine/coding/assist/api_cards.py RESOLVE_SCRIPT ~100-180 (new) | API card says "DOES NOT EXIST" for real names: submodule failing at import (Django models), tuple-assigned self attributes, setattr/Namespace/attrs. Rank-0 lines mislead the model. [C] | import-error when any level raised non-ModuleNotFoundError; "unknown" when instance attributes are not provable; tuple targets. |
| H20 | engine/coding/assist/signature_watch.py:470 (_call_pattern) (new) | Same-name calls flagged as outstanding call sites (`ast.parse(` for a changed `parse`, `seen.add(` for `Cart.add`) and the turn-end gate BLOCKS on them (up to 2 rounds). [C] | Exclude qualified calls unless the qualifier imports the changed module; methods only via self/cls/known instances; prefer index target ids; non-blocking when unsure. |
| H21 | engine/coding/assist/probes/inputs.py:56-61 (new) | Iterator/deque/defaultdict/Counter/OrderedDict/bytearray generated as list/dict/bytes -> false CRASH warnings that block the gate. Reproduced. [C] | Generate the real shapes or skip unproducible annotations. |
| H22 | engine/tools/archive_tools.py:470-500 | extract_archive (auto, also for network users) bypasses its own safe_extract: no bomb/size limits, outward symlinks. [C] | Use safe_extract for zip/tar/7z; limits for rar/single-file formats. |
| H23 | interface/js/chat_controller.js:49-76,95-105,123-125 | Opening a busy chat twice, or switching chat during busy(), attaches two streams or streams chat A into chat B; Stop stops the wrong chat. [L] | openSeq counter checked after every await; abort the previous controller in runStream. |

## MEDIUM

### Security / permissions
- M1 engine/security/destructive_guard.py:470,697,1116 — bypasses: `echo 'rm -rf x' | bash`, here-docs/strings, brace expansion `{a,b}`, wrappers (watch, flock, su -c, script -c, parallel, ssh, systemd-run, chroot...), function/trap bodies, rsync --delete, mv/cp overwrite, sed -i, perl -pi, tar --remove-files. [C]
- M2 engine/security/injection_guard.py:171 — outputs starting with "ERROR" skip fencing/taint (MCP text). Decide on result.ok. [C]
- M3 engine/api/routes_auth.py:213 — login brute-force counter cleared by any successful login from the same IP; count per username too. [C]
- M4 engine/auth/user_store.py:94-99, routes_auth.py:248 — /totp/setup disables active 2FA without the password. [C]
- M5 engine/core/network.py:73 — CGNAT 100.64.0.0/10 (Tailscale) treated as public for restricted users; use address.is_global. [C]
- M6 engine/tools/python_session_tools.py:53 — Python kernel: network always on, no limits (bypasses run_python's task profile). [C]
- M7 engine/tools/search_tools.py:76 — search_code(path="~/.ssh", ".") prints private keys with no confirmation (read_file asks). [C]
- M8 engine/tools/file_tools.py:70,183 — is_sensitive_path resolves relative paths against the process cwd, not code_root (symlinked secrets not flagged). [C]
- M9 engine/tools/image_edit_tools.py:116 — mask_path not in access_guard.PATH_ARGUMENTS: network users open any owner image + existence oracle. Guard via each tool's path_arguments. [C]
- M10 engine/tools/minimize_tools.py, assist/minimize.py:248 (new) — model-chosen command, auto, not in IMPACT_TOOLS; without bwrap runs on the host while the summary says "sandbox, no network"; input_path resolved differently in run() and target_paths. [C]
- M11 engine/tools/refactor_tools.py:214-230 — refactor plans rewrite files in folders with deny-write path rules. [C]
- M12 engine/tools/rss_tools.py:118 — `<!ENTITY` searched only in the first 64 KB: padded DOCTYPE expands entities (1 MB title from 75 KB; ~500 MB possible), parsed on the event loop. [C]
- M13 engine/integrations/mcp_bridge.py:116 — MCP stdio servers (third-party npx code) receive the whole engine environment (Telegram token, email/CalDAV passwords). Use get_default_environment(). [C]
- M14 engine/coding/assist/api_cards.py run_json_script (new) — automatic import of model-chosen modules after every edit, outside the sandbox (see H7). [L]
- M15 engine/coding/project.py validate_code_folder — /home, /opt, /mnt, /media, /tmp, /srv accepted as project folders (every home becomes freely writable). [C]

### Agent loop / turns
- M16 engine/agents/tool_call_repair.py:31,41-45,64-66,83 — non-str arguments / list names / literal_eval TypeError raise and end the turn instead of being repaired. [C]
- M17 engine/agents/tool_call_repair.py:49-54 (_xml_value) — XML-format string parameters converted to JSON types: write_file of JSON text writes a Python repr (corrupted file), "1e3" -> 1000.0, trailing newline dropped. Qwen3-Coder fallback and steered models. [C]
- M18 engine/agents/instruction_packs.py:54-65 — one bad pack (latin-1, non-mapping YAML) breaks every turn of models with tools. [C]
- M19 engine/agents/deep_research.py:218 — httpx.InvalidURL not caught in a gather without return_exceptions: one odd link aborts minutes of research. [C]
- M20 engine/agents/tool_selector.py:44,290-306 — len(CODING_TOOLS) == MAX_STICKY_TOOLS: any keyword tool resets the list (prompt cache lost, find_tools tools dropped); keywords match inside words (start->tar, risposta->posta, password->word, pipeline->pip, animal->anima). [C]
- M21 engine/agents/review/coordinator.py:278-293, chat_runner.py:484-489,803 — fix rounds re-run the loop after the agent asked the user a question (ask_user buried). [C]
- M22 engine/agents/task_store.py:709-753 — resume after a second crash forgets the side effects of the first run (repeat writes without confirmation). [C]
- M23 engine/agents/attempts.py:153 — `ok and failures != 0`: a passing run_tests ("12 passed, 0 failed") is logged as FAILED; false history goes to step-back notes, stop report, escalation handoff, Code state. [C]
- M24 engine/dirsteer/backend.py:482-497 — cancel during steering worker start leaves an orphan worker holding VRAM. [C]
- M25 engine/coding/assist/repetition_guard.py (new) — cuts legitimate output (chess board rows, `<td></td>` x7, `| TBD | TBD |` rows, base64 runs). [C]
- M26 engine/coding/assist/import_constraints.py:60-90 (new) — "without making changes to other files" -> no_new_files; "pure Python (no Cython), numpy is fine" -> stdlib_only; becomes a blocking violation. [C]
- M27 engine/coding/assist/loop_hooks.py:316 (_constraint_warnings, turn_end_violations) (new) — synchronous project-wide import scans on the event loop (1.4 s measured). [C]
- M28 engine/coding/assist/api_cards.py:337 (new) — monorepo packages reported "NOT INSTALLED ... install it". [C]
- M29 engine/coding/assist/api_cards.py:619-628 (new) — JS .d.mts/.d.cts and bare-package re-exports not followed -> "NOT FOUND". [C]
- M30 settings: unquoted `off` in YAML = False -> treated as on: agent.verification (review/levels.py:40), agent.escalation (assist/escalation.py:119, new), memory.user_action_detection (user_actions.py:692). [C]

### Coding / verification
- M31 engine/tools/edit_tools.py:285 (_load), assist/auto_format.py _format_one — every edit rewrites CRLF files to LF. [C]
- M32 engine/coding/arena.py:268-270 — CRLF files make arena attempts unapplicable (hash text vs bytes). [C]
- M33 engine/coding/test_runner.py:105-108 — rglob into node_modules picks `node --test` for Go/other projects ("ALL PASSED, 0 passed"). [C]
- M34 engine/coding/verification/frameworks.py:613-633,361 — cargo test ids carry the binary name, reused as `-p` -> no test runs, fix rounds wasted. [L]
- M35 engine/coding/lsp/edits.py:352-362 — str.splitlines() breaks on \x0c, \x85, U+2028...: refactors corrupt files with such characters. [C]
- M36 engine/coding/verification/history.py:461-484 — content hash skips many languages/manifests and stops at 6000 files: stale baselines -> wrong pre-existing/regression classification. [C]
- M37 engine/coding/verification/symbol_check.py:70-119,410-439 — `type X = ...` aliases and subclass/mixin methods reported as unknown symbols (blocking). [C]
- M38 engine/coding/lsp/client.py:609-618 — diagnostics of an older file version returned (blocking false errors / missed new ones). [L]
- M39 engine/coding/repo_index/extractors.py (C/C++ regex) — catastrophic backtracking (27 s for one line) under the index build lock. [C]
- M40 engine/coding/repo_index/walker.py:141-151 — tracked files deleted from disk stay in the index. [C]

### Engine / LLM / storage
- M41 engine/llm/llamacpp_backend.py:785-790 — cancel during llama-server start-up leaves an orphan server with VRAM. [L]
- M42 engine/maintenance/embedding_migration.py:48-73 — conversation_exchanges never re-embedded: recall breaks after an embedding model change. [C]
- M43 engine/llm/memory_planner.py growth path (~1050) — a grown context is not pinned (_reload_to): reload ping-pong between chats. [L]
- M44 engine/tools/code_tools.py:58, shell_sessions.py:65-77 — unbounded output buffering (300 MB -> 600 MB RSS); quadratic marker scan froze the loop 12 s on 50 MB. [C]
- M45 engine/tools/web_tools.py:405,508 — whole body read before the size cap (endless stream exhausts memory). [L]
- M46 engine/tools/media_tools.py:248, understanding_tools.py:134 — whole media files read on the event loop. [C]
- M47 agent_loop.py:1696-1700 + several permission_summary — malformed argument types raise outside the try and abort the turn (install_package, send_email, git_commit_changes, multi_edit, update_todos, team_task, extend_video). [C]
- M48 engine/tools/email_tools.py:109, edit_tools.py:337 — permission dialog shows `to` as letters; multi_edit summary hides what/where it edits. [C]
- M49 engine/integrations/mcp_bridge.py:215-220,245-249 — server connecting after the 60 s timeout shows "connected" but its tools are never registered. [C]
- M50 engine/integrations/mcp_bridge.py:256-264 — reload/start without a lock orphan MCP subprocesses. [L]
- M51 engine/core/tabular.py:43-55 — NaN/inf in CSV/JSON -> HTTP 500 in the table view. [C]
- M52 scripts/stop_carlegid.sh:13-18 — does not wait for the engine to exit: `stop && start` runs two engines (recover marks live runs as crashed). [L]
- (also) engine/integrations/forge/github.py:104-111 — pr_for_branch returns merged/closed PRs. [L] · scripts/run_eval.py:328-357 — grading false pass ("3.5" -> 3, "42 = 6*7" -> 6). [C] · interface chat_controller.js:352-382 — queued regenerate/edit streams into a detached view. [L] · interface activity_line.js:179 — elapsed time extrapolated forever (hides stalled streams). [C]

## LOW

- engine/agents/result_verifier.py:320-349 — string "problems" split into letters; `"ok": "false"` passes.
- engine/dirsteer/steer_core.py:340,347 — re-decoding can drop the rest of a steered answer.
- engine/agents/deep_research.py:171 — greedy `\{.*\}` JSON regex.
- engine/agents/instruction_packs.py:38 — CRLF packs ignored silently.
- engine/agents/chat_runner.py:743-748 — summary window sized with a different reply reserve than the loop.
- engine/agents/agent_loop.py:1411-1413,1476 — Stop during call k of N leaves later calls without results in the transcript.
- engine/agents/chat_runner.py:249,842 — "Answer ready" notification for interrupted answers (task.cancelled() always False).
- engine/agents/transcripts.py:152-161 — an early interjection becomes the message carrying the turn note.
- engine/agents/virtual_context/retrieval.py:192 — mixed embedding dimensions break recall_context.
- engine/agents/heavy_mode.py:149,211 — streams not closed with aclosing on Stop.
- engine/api/routes_auth.py:233-237 — users with 2FA cannot change their password; other sessions not revoked.
- engine/auth/totp.py:239-245 — TOTP codes reusable within ~90 s.
- engine/api/routes_files.py:36, routes_speech.py:210 — uploads read whole into memory before the size check.
- engine/api compat routes — malformed bodies -> 500; non-ASCII Authorization -> TypeError in compare_digest.
- engine/api/routes_steering.py:107, routes_push.py:253 — global steering scale changeable by network users; unsubscribe not scoped by user.
- engine/tools/web_tools.py:96-109 — svg `<title>` appended to the page title; iframe branch unreachable.
- media/latex/video tools — path_scope None (path rules not applied); extract_archive checks only the destination.
- engine/tools/email_tools.py:69 — IMAP without timeout.
- engine/agent_helpers/python_kernel.py:84 — surrogate output kills the kernel; `@@CarlEgid@@` in output desyncs it.
- engine/comfyui/workflows.py:86 — no cap on length_frames (GPU held until OOM).
- engine/tools/candidate_tools.py:140-163 — restore point recorded only after the candidate runs.
- engine/tools/voice_tools.py:142 — speak_with_voice does not check has_consent().
- engine/tools/access_guard PATH_ARGUMENTS "target" — breaks find_related for network users.
- engine/personal/calendar_store.py:72-73 + calendar_tools.py:79 — spanning events and date-only end excluded.
- engine/tools/location_tools.py — locate_me returns public IP / Wi-Fi networks to network users.
- forge tools — blocking git subprocesses on the event loop.
- engine/coding/assist/deprecations.py:130 (new) — warnings in untouched lines blamed on the change.
- engine/coding/shell_sessions.py:62-85 — Stop leaves the command running in the shell.
- engine/coding/assist/minimize.py (new) — CRLF lost in the candidate copy.
- engine/coding/assist/security_fixes.py KEYWORDS (new) — exec() finding gets the subprocess remedy.
- engine/coding/assist/import_constraints.py:440 (new) — lstrip("./") makes `.env` match `config/env`.
- engine/coding/diagnostics.py:39 (+ worktrees._git, probes local_executor) — timeouts do not kill the process and report success.
- engine/coding/verification/static_checks.py:586-589 — original check not run -> old problems counted as new.
- engine/coding/lsp/client.py:242-266 — writes to the server without timeout (can hang under the manager lock).
- engine/coding/verification/app_check.py:707-719 — may inspect an already-running server instead of the launched one.
- engine/coding/verification/session.py:858 — errored copy run counted as "effective" red/green proof.
- security_gate.is_gitignored, coverage python_can_import, build_adapters.ctest_supports_junit — sync subprocesses on the loop.
- engine/coding/repo_index/index.py:139 — `PRAGMA synchronous=NORMAL` (forbidden by the rules; cache only).
- engine/coding/runtime_trace/targets.py:412-416 — target outside the project raises ValueError.
- engine/coding/repo_index/walker.py:215 — tracked symlinks followed outside the project.
- engine/llm/gpu_coordinator.py:123-129 — cancelled exclusive waiter never notifies.
- engine/memory/conversation_recall.py:76-115 — late answers indexed empty; hidden exchanges returned.
- engine/memory/long_term_memory.py:403-443 — concurrent mirror flushes per user.
- engine/memory/long_term_memory.py:169,241 — global slug uniqueness -> X-2, X-3 duplicates.
- engine/llm/warm_up.py:94-96 — warm-up plans before the Ollama tuning check (wrong KV type).
- scripts/ollama_tuning.sh:72 — suggested sudo command breaks on the space in the path.
- scripts/start/stop_carlegid.sh — stale PID files trusted (may kill an unrelated process); CARLEGID_CONFIG ignored.
- engine/integrations/telegram_bridge.py:534-556 — any non-API exception kills the poller silently.
- engine/integrations/mcp_catalog.py:126 — token file briefly world-readable.
- engine/comfyui/server_manager.py:183 — ComfyUI orphaned after an engine crash.
- scripts/run_coding_bench.py:973 — permission events logged with tool null; tabular.py long ids lose precision.
- interface: ensureConversation override (chat_controller.js:165), out-of-order openConversation, arena apply dismisses all permission dialogs (arena_card.js:192), image editor resize listener leak.

## Suggested order

1. C1, C2 (API exposure) and H10, H11 (interface sanitizer): small, independent, highest risk.
2. H1-H9, H22, M1-M15 (isolation and permissions).
3. H12-H14, M23 (verification honesty: never "verified" without real tests).
4. H19-H21, M25-M30 (false positives of the new model-gap assists: until fixed, consider making their turn-end
   notes non-blocking).
5. C3, H15, H16 (context/num_ctx safety), H13, H17, H18 (user data and time).
6. The rest, area by area, each with a regression test.
