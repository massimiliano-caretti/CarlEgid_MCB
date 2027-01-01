# Review: agent usage, coding agent — 2026-10-11

Read-only review (three parallel readers + direct checks). Every finding below was re-checked in the code at
main 3ca687c9. Traces: 949 model calls, 0 delegations, run_python+run_shell 143 vs edit_file 52, read_file 102 vs
search_code 16, 18 step limits, 94 slow first tokens.

Rule: items marked [OWNER] are decisions — ask the owner with explanation + suggestion, never decide.

## A. Agents in general

A1 delegate_task schema cloned per turn with a different enum (custom/turn.py:274, delegation_tool with_custom_agents)
   -> cross-turn prefix re-read; enum never enforced. Keep the schema fixed, offers only in the turn note; two-turn
   prefix-stability test.
A2 complex_task from model identity (chat_runner.py:224): chat on router.agent_model -> COMPLEX_TASK_MODE, skill search,
   ResultVerifier + fix round on every non-fast turn. Derive from the difficulty decision / router reason.
A3 route_outcomes.failure_cause (~77): invalid_calls > 0 counts even when the call was repaired -> needless escalation
   to the big model. Count only unrecovered invalid calls.
A4 specialist_runner.writes_project (~72) -> domain_run -> dependency probes with subprocess.run on the event loop
   (from delegate_parallel plan_writers). Derive write tools from agent.tools without instantiating.
A5 delegate_task read_only False -> dropped in read-only non-coding turns (intent_enforcement.read_only_tools) although
   sub-agents inherit plan_mode. Mark plan-safe.
A6 Playbooks (domain_playbooks.py) + instruction packs + agent offer fire together with contradictory guidance
   ("compute with astropy" vs "delegate, never compute numbers"). Merge playbooks into agents (I173) now; test
   "playbook and offer never both".
A7 One TurnClassification record shared by router / coding detection / difficulty / packs / playbooks / offers
   (six IT/EN regex families today); record it + one INFO log line per turn with tool provenance (base / keyword /
   semantic / sticky / fitted) and the pack / playbook chosen.
A8 Small: DOMAIN_GUIDE names ~12 tools not in a chat turn; registry 40-tool truncation silent (registry.py ~386);
   custom-agent allowlist not passed in the project-read-only branch (chat_runner ~441); shared working memory
   uncapped to sub-agents; "use install_package" for specialists without it (prompts.py ~435); @coder ignored;
   fast effort offers domain agents but skips packs; dead _resolve_model, files_read; I173 leftovers (explorer, enum
   twice, researcher deep_research).

## B. Coding agent

B1 Turn-kind classifier too wide (conversation_detection.py:75-95): one SOFTWARE_WORD = coding. Verified coding:
   everyday sentences with a word that software shares (an appliance that does not work, a school test, the function
   of an organ), "first class flight", a date such as 15/06/2026 (the PATH regex matches it); any non-image
   attachment = code (PDF/DOCX). Cascades into debug_mode.is_bug_task and agentless on small models. Fix: ambiguous
   words to a two-signal tier, digit guard on PATH, code-like attachments only; let a thumbs-down on a step-1
   decision record a per-user "not a code word" (today votes never overturn steps 1-6).
B2 D40b (CRITICAL): CarlEgid.md / CLAUDE.md / AGENTS.md gated on "not conversation_turn" (chat_runner.py:374) -> they
   reach MEDIA turns and text-only (no tools) models. Gate on coding_task; tests for media and no-tools in
   tests/test_layers_i128_chat_notes.py.
B3 best_of_n auto (best_of_n.py:52) fires on error/stuck with a min(turn_seconds, timeout) cost estimate -> up to 30
   min with the same model after a 90 s failed turn. [OWNER] default: not on error/stuck below deep effort.
B4 CODING_MODE / LEAN prompt names multi_edit for BLOCK-format chats that do not have it: render the EDIT step from
   the sticky edit format.
B5 test_runner.plan_tests: npm test wins over pytest when a Python project has a package.json test script.
B6 Cache: agentless side calls and the fresh-context reviewer evict the chat prefix on a single Ollama slot; trace
   _enable_tools rebuilds and cold prefills per turn.
B7 Add: line-range edit fallback with a contiguous numbered window on NotFound (closest_lines gives 6 scattered
   lines); baseline tests at light level (lean cannot tell regressions); harness-driven sequential decomposition of
   multi-file tasks (0 delegations measured).
B8 Dead: loop/common.attach_turn_note, PromptContext.lessons_section, code_verifier.verify_code + REVIEW_PROMPT,
   looks_truncated behind its switch. .clinerules not read (Cline parity).

Already queued, not repeated: I172/I173/I205, D87, T10, T12, T27, T36, T53.
