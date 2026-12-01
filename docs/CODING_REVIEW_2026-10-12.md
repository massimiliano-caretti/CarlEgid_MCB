# Coding review — 2026-10-12

Read-only review of CarlEgid's coding agent by four parallel reviewers on main (26306c7f): (1) what shapes the
QUALITY of the code the model writes, (2) where the TIME goes in coding turns (traces + bench runs), (3) which proven
techniques of Claude Code / Aider / OpenHands / Cline / Cursor / SWE-agent / Codex are missing, (4) WHY the recorded
bench tasks failed. Nothing was changed. The four raw reports are appended below (sections R1-R4); this first part is
the synthesis the owner asked for ("better code, then faster").

## 1. Headline findings

- **Most bench failures are harness failures, not model failures** (R4): 3 of 8 v2 timeouts had the right fix written
  into the WRONG TREE (the benchmark fixture inside CarlEgid's own folder: the Python session runs in the chat
  workspace, `list_directory` resolves from the process cwd, the prompt names the chat workspace before the project);
  2 never terminated (a summary with a tool call attached is never "final", so the end-of-turn checks never ran);
  1 looped on print-only probes after having stated the right cause; 3 were engine ReadTimeouts. Fixing causes 1-4
  is projected to lift suite v2 from 38% to 54-69% with the same model.
- **The project's conventions almost never reach the model** (R1): the convention detector exists but its output is
  used only after `/init` is confirmed; the delegated *coder* sub-agent gets neither CODING_MODE nor CarlEgid.md nor
  the repo map; generic rules ("modular, well commented") pull against "in the style of the existing code".
- **Edit failures are one failure mode** (R3): 100% of measured edit_file failures are "text not found" (27% of edits
  for qwen3.5:4b, 6% for qwen3-coder:30b); a deterministic near-match apply (the rule patch.py already uses) and a
  text SEARCH/REPLACE edit channel would remove most of them for small models. CarlEgid otherwise has or exceeds
  every proven technique of the seven tools compared (feature matrix in R3-A).
- **Model time is 94% of a coding turn; verification is 1-2%** (R2). Generation 65%, prefill 12.5%; 25% of generated
  tokens are print-only debug probes; `update_working_memory` plans cost 62 s/turn on top of the analysis call and the
  requirements side question (three plans per turn); compactions ~90 s each; llama-server restarts mid-turn when the
  turn outgrows need x 1.25 (a 17-35k cold re-read); residency does not see the llama-server model, so 4B side calls
  can evict / stop the coder's server between steps.
- **"Verified" was sometimes false** (R4-C): tests the model wrote in `outputs/` or the chat workspace are invisible
  to impact runs and red/green; new acceptance tests fail before implementation and are classified "regression"
  (the model then weakens them); safe mode declared "validated" a patch that still failed the user-named test; with
  no visible tests a "done" claim was accepted.

## 2. Unified plan, ranked

### Tier 1 — bugs and safety (no behaviour debate; fix now, behind the existing settings)
1. Project-root discipline: Python session / `run_python` / `list_directory` resolve from `context.code_root` with the
   project on `sys.path`; the system prompt names "Open project" before the chat workspace and marks the workspace
   "not the project"; harness notes use project-relative paths. (R4 fix 1.) Hard refusal of writes outside
   project + workspace = owner decision 1.
2. Residency aware of llama-server: the backend's model counts as resident; no VRAM yield and no idle timeout while
   the backend has a turn active (between steps a tool may run for minutes); side calls deferred as for Ollama
   models. (R2 item 10; the yield shipped today, bb369653, must not fire mid-turn.)
3. llama-server context pinned per turn (learned growth, like `turn_context_pin`) and/or slot save/restore
   (`--slot-save-path` is passed but never used). (R2 item 1.)
4. Termination: a step whose text carries completion markers and whose only tool calls are non-mutating twice in a
   row is treated as the final answer so the end-of-turn gates run; a `run_tests` with no change since the last run
   counts as no progress; test results are served from cache in that case. (R4 fix 2, R2 item 7.) `wrap_up_note` on
   for budgeted coding turns = owner decision 2.
5. Verification semantics: new tests before any source edit = "acceptance pending" (non-blocking), not
   "regression"; `ineffective_test` non-blocking for negative-case tests; the acceptance-first note names the
   project's tests folder and forbids `outputs/` / workspace for project tests. (R4 fix 6.)
6. Safe mode: the user-named failing test is the acceptance criterion; a patch that leaves it failing is "partial"
   and says so. Static-check failures resample once. (R4 fix 4.)
7. Requirements: drop the 60-word line split (model-based extraction for multi-line prompts), recite all open
   items (rotate) instead of the first 4. (R4 fix 5.) Side call cost = owner decision 5.
8. Coder sub-agent parity: CODING_MODE + project notes (CarlEgid.md/AGENTS.md, knowledge, conventions) + repo map +
   edit-format note in the coder specialist's prompt; same for arena/team runners. (R1 B1.2, quick win C3.)
9. Wording fixes that misinform the model: "Diagnostics: no errors." -> "Syntax / undefined-name check: ok (project
   lint runs at the end)"; static-check note asks to fix warnings on the lines written. (R1 C1, C2.)
10. Reviewer: gets the project root, the exact test command, the turn diff path and the conventions section; failed
    `run_tests` on bad targets do not consume its steps; skipped when < 25% of the budget is left. (R4 fix 8, R1 C7.)
11. Tool-call parse errors (Qwen3-Coder XML): after 2 backend parse errors in a turn switch to text-tool mode for
    the rest of the turn. (R4 fix 7.)
12. Bench hygiene: `trace=always` in bench turns, record `stop_reason`, ReadTimeout rows = `check_not_run`, clean
    stray files in the hidden-check folder. (R4 fix 9.)

### Tier 2 — code quality features (behind a setting; defaults = owner decisions; A/B on suite micro/v2)
13. Conventions digest in the project section of the stable prompt when the project documents none (≤ 600 chars,
    cached per project). (R1 B1.1.) Default on = decision 6.
14. Edit-time lint with the PROJECT's configuration, new problems on changed lines only, after every edit; mypy /
    pyright at standard when the project configures them. (R1 B2.) Default = decision 7.
15. Self-review note at turn end (diff + checklist: dead code, duplicated helpers, naming, error handling, unrelated
    hunks) once per turn, standard+, diff > 30 lines; reviewer `maintainability` category, low severity,
    non-blocking. (R1 B3.) Defaults = decisions 8 and 9.
16. Near-match apply for edit_file / multi_edit (patch.py's margin rule), result shows the replaced original lines.
    (R3 B1.) `agent.edit_near_match: off|auto|on`, decision 10.
17. Text SEARCH/REPLACE edit blocks recognised as edit_file / multi_edit calls (small and measured-weak models).
    (R3 B2.) Decision 11.
18. `think` scratchpad tool for coding turns of models without native thinking (qwen3-coder:30b). (R3 B4.) Decision 12.
19. Minimal-diff: deterministic "unrelated hunks" note at turn end; EDIT-step sentence via a prompt fragment first.
    (R1 B4.)
20. Cheap mutation sample (≤ 6 mutants, ≤ 60 s) at standard when the turn added tests. (R1 B6.) Decision 13.
21. Formatter on the turn's hunks right after each write (also in lean). (R1 B7.)
22. Learn from the user's own edits of CarlEgid's lines (confirm-only knowledge proposals). (R1 B5.) Off until measured.
    Built 2026-12-01 behind `agent.learn_from_user_edits: false` (engine/coding/knowledge/user_edit_learning.py);
    the style delta is a Decisions proposal (Conventions is a generated section, regenerated from the code).
23. Apply model: allow a general small model as the apply model (`agent.apply_model_general`). (R3 B6.) Decision 14.

### Tier 3 — speed: settings and A/Bs (the campaign must be idle; `scripts/evolve_harness.py` knobs)
24. `agent.probe_nudge: on` and `agent.failing_test_prefetch: on` in full turns (T37). (R2 item 3, R4 fix 3.)
25. One plan per turn: drop CODING_MODE step 2 when the initial analysis ran; merge the requirements question into
    the analysis call. (R2 item 2.) Prompt change: A/B first.
26. `agent.recitation_every_steps` 12 (or 0 for the coder); shorter edit results. (R2 item 4b.)
27. Deterministic compaction summary from the tool log (-44 s each). (R2 item 4a.)
28. `agent.assist_small_max_b: 14` or `agentless_mode: off` for the 30B MoE (classed "small" today). (R2 item 5.)
29. Lean harness (T36), smaller tool set (D87). (R2 item 6.)
30. Coding chats routed to the coder from the first turn instead of 4B -> escalation. (R2 item 9.)
31. Zero-code A/Bs of shipped switches: `edit_line_ranges`, `sequential_decomposition` on multi-file tasks,
    `verification_light_baseline` as a T36 arm. (R3 B3, B5, B7.)
32. Rerun the 8 failed v2 tasks after Tier 1 (same commit, same model) as the first A/B. (R4 D7.)

## 3. Owner decisions (collected)
1. Writes outside project + workspace in coding turns: hard refusal (recommended) vs today's permission prompt.
2. `wrap_up_note` on for budgeted coding turns + forced finish on repeated "done with a tool call".
3. Probe cap in the full harness (`probe_nudge: on`, hard cap 3 probes without an edit).
4. Safe mode: require the user-named failing test to pass.
5. Requirements extraction always model-based for multi-line prompts (+10-20 s per turn).
6. Conventions digest default on (one-time stable-prompt change for projects without CarlEgid.md).
7. Edit-time project lint default: `project` (recommended for medium/large models) vs `critical` (today).
8. Self-review step default: `auto` (standard+, diff > 30 lines) vs off.
9. Reviewer `maintainability` findings: allow, low severity, non-blocking (recommended) vs keep correctness-only.
10. Near-match edit apply: build now, `auto` for small/medium models (recommended).
11. Text SEARCH/REPLACE edit channel: allow behind `auto` (recommended) vs JSON-only.
12. `think` tool for non-thinking models: ~120 prompt tokens per request in coding turns, A/B.
13. Mutation sample at standard for added tests (≤ 60 s).
14. Apply model: (a) a general small model may serve, (b) permission to pull a ≤ 2 B coder (~1 GB).
15. Speed switches now (T37) or straight to the lean A/B (T36); reclassify the 30B; one plan per turn; deterministic
    compaction; coder from the first turn; D87; draft model for speculative decoding (needs a download).
16. Bench policy: `trace=always`; rerun the 8 failed v2 tasks as the first A/B; budgets scaled by measured tok/s.
17. Stable-prompt rewording: ANSWER_RULES "maintainable code: separate modules, well commented" -> "match the
    project's conventions; comments only where the code is not self-explanatory".

---


## R1_quality (raw reviewer report)

# How CarlEgid can write BETTER code — read-only review of the coding pipeline (main, 2026-10-12)

Scope read: prompts (CODING_MODE / LEAN / coder role), modes, strategy, coding/turn, verification (session, static checks, red/green, mutation, review coordinator), assist (edit format, loop hooks, auto-format, probes), knowledge + repo_index, edit tools, reviewer, instruction-file mechanism, plus the three review docs (items already there are not repeated). Nothing edited, no model loaded; two fast test files run to confirm the mechanisms (`tests/unit/agents/prompts/test_stable_prompt.py`, `tests/unit/coding/verification/test_app_and_static_checks.py`: 23 passed).

## A. What CarlEgid already does well (at or beyond Aider / Claude Code / OpenHands / Cline parity)

- **Read-before-edit + stale-file guard** (`engine/coding/workspace/read_tracker.py`, `file_versions.py`; `engine/tools/files/edit.py:397-410`): no blind edits, VS Code edits caught (Claude Code parity).
- **Edit-time syntax guard** refusing edits that break parsing (`engine/coding/workspace/edit_guard.py`), atomic writes keeping CRLF/encoding, numbered excerpt + line shift after each edit (`edit.py:284-315`) — SWE-agent ACI style, better than Aider's plain diff.
- **Model-adaptive edit format** (block vs diff from measured failure rates, `engine/coding/assist/edit_format.py`) and the `HEAD[upto]TAIL` anchored edit; `fast_apply` fallback; `apply_patch`.
- **Repo map ranked by the repository index** (PageRank + impact + focus files, `engine/coding/analysis/code_map.py:228-289`), 5 000 chars, in the turn note (cache-safe): Aider's repo map, better ranked.
- **"Search before writing" duplicate-helper note** after an edit that adds a symbol (`engine/coding/repo_index/duplicates.py:168-186`) — nobody else has this.
- **Deterministic model-gap assists**: API cards of installed signatures, signature watch (callers left behind), dependency card, constraint checks at edit time, deprecation notes, runtime probes (`engine/coding/assist/loop_hooks.py`).
- **Verification package**: baseline → impact tests after each edit batch → final; flaky re-runs; pre-existing vs regression classification; **red/green proof of new tests** (ineffective test = blocking, `session.py:846-916`); changed-line coverage and mutation at thorough; security gate; claim checker + honest delivery report. This is well beyond Aider's auto-test and OpenHands' critic.
- **Acceptance-tests-first note** for bug/feature requests (`verification/loop_hooks.py:516-562`), reproduction-test-first protocol (`debug_mode.py`, `reproduction.py`), spec inference before a fix, hierarchical localization.
- **Independent fresh-context reviewer** with evidence-cited JSON findings, re-checked before being sent back (`finding_check.py`), project `.agents/checks` and "## Review guidelines" of CarlEgid.md/AGENTS.md (`review/checks.py`).
- **Layered instruction files** (CarlEgid.md > AGENTS.md/CLAUDE.md/.cursorrules/.clinerules, per-folder, `@path` imports, instruction lint), project hooks (after_edit / before_finish / before_tool), `/init` draft.
- **Prompt-cache discipline**: stable prompt per chat, notes appended (never edited), `with_edit_tools` byte-identical when no format applies — the contract I must respect below.
- Architect→editor, planner_model, best-of-N, agentless safe mode, lessons (error→fix), strategy reset from the best state, recitation, fresh restart: all present (several off pending A/B).

## B. Gaps, ranked by expected impact on code QUALITY

### B1. Project conventions almost never reach the model (highest impact)
Evidence:
- The prompt's project section is `project_profile` (languages, test framework, git, manifests) + CarlEgid.md if present; otherwise only the line "There is no CarlEgid.md file yet…" (`engine/coding/workspace/project.py:164-169`). The deterministic convention detector (`engine/coding/knowledge/detection.py:182-317`: indentation, quotes, naming, type hints, docstrings, f-strings vs format, pathlib vs os.path, error-handling style, dataclasses, test style; `linter_conventions` 399-461; JS 345-396) exists but its output reaches the prompt ONLY through `.carlegid/knowledge.md` (`knowledge/base.py:217-236`), which is generated only by `/init` or `team.py` and only after the user confirms a proposal (`init_draft.py:190`, `tools/orchestration/team.py:101-109`). On any project without a confirmed knowledge file the model gets zero convention facts.
- Worse: the **delegated coder** (CODING_MODE step 7 tells the model to hand large tasks to `delegate_task(agent='coder')`, `prompts.py:111-113`; team_mode and arena attempts also run it) gets `build_specialist_prompt(spec.role_prompt, workspace)` only (`specialist_runner.py:264-271`): no CODING_MODE, no CarlEgid.md/AGENTS.md, no knowledge digest, no repo map, no few-shot, no edit-format note. The brief (`delegation/brief.py`) carries no project notes either. The explorer gets `explorer_digest` (`specialist_runner.py:623-626`); the agent that WRITES code does not.
- The generic rules the model does get push the opposite way: `ANSWER_RULES` "Maintainable code: separate modules for each feature, well commented, self-explanatory names" (`prompts.py:54`, in every turn with tools) and the specialist line "modular, commented" (`prompts.py:483`) — these produce over-commented, over-split code in projects that are terse, and contradict CODING_MODE step 3 "in the style of the existing code".

Design:
1. `project_notes_with_files` adds a compact `### Detected conventions` block (≤ 600 chars, bullets from `extract_conventions`, cached per project by a content stamp of the sampled files) whenever the notes lack a Conventions section (no CarlEgid.md / knowledge file, or neither mentions conventions). Behind `agent.conventions_digest: true`. Prompt cache: it lives in the project section of the STABLE prompt, fixed for the chat; turns without an open project, conversation turns, and projects that already document conventions are byte-identical.
2. Coder sub-agent parity: `specialist_runner` for `agent == "coder"` (and arena/team runners) appends `with_edit_tools(CODING_MODE, …)`, `project_notes_section(root)` (notes + knowledge + conventions), and the size-gated few-shot to its system prompt; the brief stays as is. A sub-run is a fresh context anyway, so there is no cache cost; per run the prompt is stable.
3. Also hand the conventions digest to the independent reviewer brief (`review_task`) so "does not follow the project's style" has a yardstick.
Effort: 1–1.5 days incl. tests (prompt byte-identity tests for projects with/without conventions). Measure: a new per-turn metric "style conformance" (see B2) and the bench out-of-scope/diff-size columns; a micro-suite A/B on pass rate must not drop.

### B2. Lint after edit is critical-only and ignores the project's configuration; project lint arrives late and non-blocking
Evidence: post-edit diagnostics run `ruff check --isolated --select E9,F63,F7,F82,F811` (`engine/coding/analysis/diagnostics.py:29-30, 80`), so the project's `ruff.toml` / `[tool.ruff]` (line length, rule selection, per-file ignores, target version) is ignored on EVERY edit, and the result prints "Diagnostics: no errors." (`:123`) which the model reads as "lint clean". The project's own rules run only in the batch-end static check at standard+ (`static_checks.py:519-522`, project config honoured) where everything but E9/F63/F7/F82 is a *warning* (`:238`), capped at 8 lines, and the note asks to fix only the errors ("Fix the errors before going on", `:790-791`). The batch check itself runs only when the next tool batch contains no edit (`verification/loop_hooks.py:369-382`), so a model that edits and finishes sees the warnings only in the final report (non-blocking). mypy runs only at thorough and only if configured (`static_checks.py:557-561`); pyright never; tsc at standard is fine.
Comparison: Aider runs the configured linter after each edit and loops on its output; Claude Code users do it with PostToolUse hooks.
Design: in `write_and_report` (`edit.py:353`) and the patch/write paths, when the project configures a linter (ruff/eslint detected as in `static_checks.file_tools`), run it with the project config on stdin, keep only problems on **changed lines** (`static_checks.changed_lines`, before vs after; so legacy noise never shows), and append "N new lint problems on the lines you wrote (project rules): …" (cap 6) with the instruction to fix them. Keep the critical-only pass as the fallback when no config exists. Rename the fallback text to "Syntax / undefined-name check: ok" so it does not claim lint cleanliness. Setting `agent.edit_lint: project | critical` (default `project`; `critical` = today's bytes). Cache: tool-result text only (new message), prompt untouched. At standard, add mypy/pyright on changed Python files when the project configures either (detect `pyrightconfig.json` / `[tool.pyright]` too), new-problems-only, errors blocking only because the config is the project's contract. Effort: 1 day. Measure: the evidence already records a `kind="lint"` run (`session.py:971-976`); add `new_warnings_on_changed_lines` to the verification card and to `run_coding_bench` results; compare micro suite before/after (pass rate, time, warnings).

### B3. No self-review of the diff for quality; the reviewer is correctness-only by design
Evidence: `REVIEWER_ROLE` says "No style, naming or formatting remarks" (`review/reviewer.py:57`) and `findings.py:31` drops categories `style|nit|naming|formatting|cosmetic|typo`. The light-level in-context review checklist (`code_verifier.py:62-68`) has no quality items. CODING_MODE has no "review your own diff before finishing" step; the `minimal_diff` / `read_callers` fragments exist but are off (`agent.coding_prompt_fragment: ""`). So dead code, duplicated logic (beyond the new-symbol duplicate note), inconsistent naming, error handling that differs from the module's pattern, comment noise, and unrelated hunks are never surfaced unless the project wrote `.agents/checks`.
Design (two cache-safe parts):
1. **Self-review note at turn end** (once per turn, like the assist gate at `agent_loop.py:374-377`): when files changed and the diff is > N lines, `add_note` with the turn diff (`turn_diff`, capped) + a short checklist (leftover debug/TODO/pass, duplicated logic vs existing helpers named by the duplicate notes, names consistent with the file, error handling as in the module, docstrings/comments only where the file has them, no unrelated hunks, tests/docs updated) and "either make the edits or answer 'reviewed, nothing to change'". Max 1 round; not in lean/fast. Setting `agent.self_review: auto|on|off`.
2. **Reviewer "maintainability" category**, severity low only (duplicated logic, dead code, naming inconsistent with the surrounding file, comment noise), never blocking, shown in the card, sent to fix only when the project's review guidelines ask. Style categories stay dropped for small models unless the project opts in (`agent.review_maintainability`).
Effort: 0.5 day + 0.5 day. Measure: counts of `debug_code`/`maintainability` findings and duplicate notes per turn on the micro suite; diff size vs `solution/`; pass rate and time unchanged.

### B4. Minimal-diff / scope discipline has no in-turn signal
Evidence: the bench records "files changed outside the allowed scope" (`run_coding_bench.py` docstring) but the model only gets scope feedback when the user wrote "don't touch anything else" (`requirements.py` scope check) or as informational `goal_scope_notes` at the end. Reformatting of untouched lines is prevented for the formatter (`auto_format.apply_turn_hunks`) but not for the model's own edits.
Design: (a) one sentence in the EDIT step of CODING_MODE and LEAN ("change only the lines the request needs: no reformatting, renames or refactors of untouched code") — a one-time stable-prompt change for coding turns (owner decision D-b below); (b) deterministic "unrelated hunks" check at turn end: hunks in files neither named by the request, nor localized, nor on the call graph of the changed symbols → informational note + card row (same mechanics as ripple). Effort 0.5 day. Measure: bench out-of-scope count and `changes.diff` size vs reference.

### B5. Learning from the user's corrections is limited to error→fix lessons
Evidence: `lessons.py` learns only "same error signature → how it was fixed"; `proposals.propose_from_turn` proposes Decisions/Incidents only for strategy resets and regressions (`post_turn.py:222-225`); turn-kind votes learn only the coding/conversation classification. Nothing learns from (a) the user rewriting CarlEgid's lines afterwards (the file-version registry knows the bytes CarlEgid wrote and `changed_since_read` detects the change, but it is used only to refuse stale edits), (b) `undo_changes`, (c) a thumbs-down on a coding answer.
Design: at the start of the next coding turn in the same project, diff the lines CarlEgid wrote (registry) against the file now; when the user rewrote them, one side call summarises the style delta ("the user replaced the try/except with a guard clause; removed the comments") → a Conventions/Decisions knowledge *proposal* (confirm-only, as today) and a one-line turn note for this turn. `undo_changes` + a new request on the same file → Incidents proposal. Behind `agent.learn_from_user_edits` (default off until measured: it costs one side call). Effort 1.5 days. Measure: proposals accepted, repeated-correction rate across turns.

### B6. Tests the model writes get mutation feedback only at thorough
Evidence: `_final_mutation` runs at THOROUGH only (`session.py:692, 1121-1148`), note once, never blocking; the `test_writing` bench category is graded by mutants the model never sees. Red/green already proves a new test fails on the old code, but not that it discriminates subtle variants.
Design: at standard, when the turn ADDED or changed tests (`changes.tests` non-empty) and the related tests pass, run a cheap sample (≤ 6 mutants, ≤ 60 s, `mutation.MutationTester`) and give the survivors once (non-blocking). Setting `agent.mutation_on_new_tests`. Effort 0.5 day. Measure: `test_writing` kill ratio in suite v2, mutation card score.

### B7. Formatter runs only at turn end (and not in lean)
Evidence: `_format_turn` is called from the assist `turn_end_gate` (`assist/loop_hooks.py:372`); `self.assist = None if config.lean` (`agent_loop.py:195`), so lean turns never format; after formatting the model is told to re-read (`auto_format.py:92-93`), which costs a step when it edits again. Running the project formatter on the turn's hunks right after each write (inside `write_and_report`, same `apply_turn_hunks` logic, formatter from `detect_formatters` cached per turn) would show the model already-formatted diffs and correct line numbers. Effort 0.5 day; cache-safe. Lower impact than B1–B3.

### B8. Smaller items
- The initial analysis asks for a plan but nothing asks to **read the callers** before changing a public function (fragment `read_callers` off); signature watch catches it after the fact. Consider making the `read_callers` sentence part of the EDIT step (stable-prompt change, owner decision).
- `SHORT_REQUEST_WORDS = 60` (`requirements.py:52`) means most real requests get the deterministic requirement split only; fine for cost, but `acceptance_first` depends on having items — a one-line bug report may get no acceptance note. Check the live share.
- Conventions detection covers Python and JS/TS only (already in TODO "Known limitations"); Go/Rust rely on gofmt/rustfmt which is acceptable.

## C. Quick wins (< 1 hour each)

1. `static_checks.note_for_model` (`static_checks.py:790-791`): when the linter ran with the project's config, end with "Fix the errors; the warnings are the project's own lint rules: fix the ones on lines you wrote" (today only "Fix the errors before going on").
2. `diagnostics.format_diagnostics` (`diagnostics.py:123`): "Diagnostics: no errors." → "Syntax / undefined-name check: no errors (project lint runs at the end)" so the model does not read it as a clean lint.
3. Coder sub-agent: append `project_notes_section(root)` (and `explorer_digest`) to the coder's system prompt in `specialist_runner.py:264` — fresh context, no cache concern; test: a coder run on a project with CarlEgid.md sees its notes.
4. `code_verifier.IN_CONTEXT_REVIEW_PROMPT` (light/lean only, `code_verifier.py:62-68`): add two checklist lines (leftover debug/TODO/instrumentation; a new helper duplicating an existing one).
5. `config/coding_prompt_fragments.yaml`: add data-only fragments `self_review` ("before the final answer re-read your diff for dead code, duplicated helpers, names and error handling that differ from the file, unrelated hunks") and `conventions_first` ("before the first edit read 20 lines around the edit and copy its naming, quoting, docstring and error-handling style") so the owner can A/B them with `scripts/evolve_harness.py` today without code (default off, prompts unchanged).
6. `findings.py:31`: accept a `maintainability` category as severity-low, non-blocking (keep dropping `style/naming/formatting`), and name it in `REVIEWER_ROLE` — small reviewers get a place to put real duplication/dead-code findings instead of dropping them (reviewer context is fresh: no cache impact).
7. `review_task`: include the `Conventions` section of the knowledge file (when present) in the reviewer brief (`reviewer.py:170-193`), capped at 400 chars.

## D. Decisions for the owner

- **D-a Quality findings from the reviewer**: today's "no style/naming/formatting remarks" protects small models from noise. Allow a non-blocking `maintainability` category (B3.2, C6)? Suggested: yes, low severity, card only, unless the project's review guidelines make it blocking.
- **D-b Stable-prompt wording changes** (one-time cache cost for all turns of that kind, then stable again; they violate "unrelated turns byte-identical" only once): (1) reword `ANSWER_RULES:54` and `prompts.py:483` to "match the project's conventions; comments only where the code is not self-explanatory; new modules only where the project splits that way"; (2) add the minimal-diff sentence and `read_callers` to the EDIT step. Suggested: yes for (1) now; (2) through the fragment A/B first (C5), then promote.
- **D-c Edit-time project lint default** (B2): `project` (warnings on changed lines after every edit; a few hundred tokens per edit for small models) vs `critical` (today). Suggested: `project` for medium/large models, `critical` for the "small" size class, measured on the micro suite.
- **D-d Self-review step default** (B3.1): one extra model step per turn that changed files. Suggested: `auto` = standard+ and diff > 30 lines, off in lean/fast; A/B on the micro suite first (T36-style).
- **D-e Learning from user edits** (B5): proposals may be frequent on heavily hand-edited projects. Suggested: build behind `agent.learn_from_user_edits: false`, turn on after a week of live use.
- **D-f mypy/pyright at standard when configured** (B2): adds up to PROJECT_TIMEOUT_S to the final check. Suggested: yes, only when the project configures the checker.
- **D-g Cheap mutation sample at standard for added tests** (B6): ≤ 60 s per turn. Suggested: yes.
- **D-h Scheduling**: B1 (conventions + coder parity) and B2 first — they shape every line the model writes; then B3; B4–B7 after the pending A/Bs (T27, T36, D87) so the baselines stay comparable; respect the I205 restructuring window (file moves).

Measurement plan common to all items: `scripts/run_coding_bench.py --suite micro` A/B per setting (pass rate, seconds, steps, tokens), then suite v2 per category; add to the per-task record and the verification card: new lint warnings on changed lines (project config), formatter lines changed, duplicate notes, maintainability/debug_code findings, out-of-scope files, diff size vs `solution/`, mutation kill ratio for test-writing tasks. `scripts/evolve_harness.py` can carry the prompt fragments and the new settings as knobs (`bench/harness_knobs.yaml`).

Files most relevant: `engine/agents/prompts/prompts.py`, `engine/agents/specialists/specialist_runner.py`, `engine/coding/workspace/project.py`, `engine/coding/knowledge/detection.py`, `engine/coding/analysis/diagnostics.py`, `engine/coding/verification/static_checks.py`, `engine/tools/files/edit.py`, `engine/agents/review/reviewer.py`, `engine/agents/review/findings.py`, `engine/coding/strategies/code_verifier.py`, `engine/coding/assist/loop_hooks.py`, `engine/coding/verification/session.py`, `engine/coding/turn/lessons.py`, `engine/coding/knowledge/proposals.py`, `config/coding_prompt_fragments.yaml`.


## R2_speed (raw reviewer report)

# CarlEgid coding speed: where the time goes and how to make it faster with the same model

Read-only analysis (no files edited, no engine or model started). Sources: the 13-task `full-v2-20261007` coding bench (qwen3-coder:30b on Ollama 0.34, 14 119 s, 499 model calls, traces + events + run.json), the 125 coding-marked chat turns in `data/traces` (2026-10-06 .. 10-12, 1 079 model calls), `data/logs/engine.log`, `data/llamacpp-server.log`, `data/strategy_speeds.json`, `data/context_needs.json`. Scripts run: `scripts/profile_runs.py`, `scripts/waste_report.py` (both read-only) plus two throwaway analysers in the scratchpad (`analyze_traces.py`, `analyze_losses.py`). Caveat: the bench predates I206 (D85/D86, turn pin) and the move of qwen3-coder:30b to llama-server (settings.local.yaml, 2026-10-11); the chat traces straddle both. Today's campaign traces were excluded from the bench numbers.

## A. Where the time goes

### A1. One bench coding turn (mean 1 086 s, qwen3-coder:30b on Ollama, 27.7 steps/turn)

| Phase | s/turn | Share | Evidence |
|---|---:|---:|---|
| Step GENERATION (model writing) | 703 | 64.7% | traces eval_duration; 11.6 tok/s; 224 tok/step mean, 88 median |
| Step prefill (prompt reading) | 136 | 12.5% | 1 768 s; cold speed 287 tok/s, warm median 7 773 tok/s |
|  - of which lost-prefix full re-reads | 49 | 4.5% | 19 steps, 639 s; 9 right after a compaction (366 s) |
| Pre-step harness phases outside the agent loop | 68 | 6.3% | events.jsonl: requirements side question 26 s, localization 20 s, agentless safe mode 14 s (2 tasks, 176 s, both failed), routing/load 9 s |
| Compaction calls | 48 | 4.4% | 14 calls, 368 tok each, 44 s gen + the 45 s re-read above |
| Initial analysis call | 36 | 3.3% | 14 calls, num_predict 400 |
| Tool execution | 32 | 2.9% | 416 s; explore 330 s of it, run_tests 37 s |
| Verification runs + reviewer + waits | 34 | 3.1% | tests ~70 s total (1%), reviewer 151 s (1%) |
| Model load | 2 | 0.2% | |
| Bench overhead | 27 | 2.5% | |

Model time is 94% of the turn; verification is NOT the bottleneck (about 1-2%).

Generation by product (9 133 s of step generation): run_python 28% (60 of 67 calls are print-only debug probes = 2 500 s, 192 s/turn), edit_file 24% (419 tok/edit), write_file 12% (730 tok), run_shell 9%, update_working_memory 9% (15 calls x 559 tok = 806 s, 62 s/turn, asked for by CODING_MODE step 2), run_tests 7%, final text 4%, read_file 3%.

Prompt composition (chars): first step = tools 64% (34 tools, ~6.7k tokens), system 20%, request 9%, notes 7%. Last step (~73k chars, 17-35k tokens): tools 29%, assistant 27%, tool results 22%, notes 10%, system 9%. Median 26 of the 34 offered tools are never called; 47 tools were offered and never used (`find_tools` 0 uses). Largest injected notes: `[Recitation - step N]` 119 notes x 518 chars (the coder is classed "small" so K = 4), static-check notes 38 x 636, edit_file results median 1 290 chars (24.6% of all tool-result chars).

Prompt cache: median reuse 0.96 per step; the prefix is kept 1.000 of the time except at 16 boundaries. All 9 mid-turn "system prompt changed" losses are in fact compactions replacing messages[1:] (system identical) - D85 holds. Repeated work: 28 test re-runs with no change (393 s), 4 near-copy scripts, 2 same-range re-reads. Failed steps: 43 failed tool calls (521 s; run_tests "failures" are failing tests, edit_file 4 mismatches), 7 XML tool-call parse errors (each a full regeneration; one changed tools_hash and cost a 60 s cold re-read), 3 length truncations, 4 strategy resets, 4 `escalation_unavailable`.

### A2. Chat coding turns (125 turns, 63 843 s, median 3 steps)

model 84.5% (prefill 23.9%, generation 49.4%, load 5.0%), tools 14.9%, other 1.7%. Per model: qwen3-coder:30b 10.7 tok/s (Ollama), qwen3.5:4b 8.7 tok/s (!, slow mode: 22 loads, median 30 s, 2 020 s), qwen3.6-35B 3.8 tok/s. Cold first reads 8 059 s (12.6%); lost-prefix re-reads 73 steps / 4 887 s (7.7%): 36 "no visible change" of which 27 had a mid-turn model reload (evicted during a long tool run) and 16 a num_ctx change (all before the turn pin), 19 compactions (898 s), 6 side calls on the same model from another chat (384 s, pre-D86), 8 escalations (886 s). I206 `prefill_new_tokens` (128 steps since 10-11): median hit 0.96, true cold prefill 546 tok/s for the 4B, 170 tok/s for the 35B.

Escalation cost: 10 turns qwen3.5:4b -> qwen3-coder:30b; the 4B phase before the handoff averaged ~430 s, the handoff a 7-20 s load + a 36-155 s cold read; on 2026-10-09 the coder was itself in slow mode (4.3 tok/s: 2 342 s for 4 calls). Thinking on/off toggles (adaptive_thinking) do NOT lose the prefix (44 toggled steps, median prefill 2.1 s vs 1.8 s).

### A3. The backend today (llamacpp-server.log, since 2026-10-11)

qwen3-coder:30b on llama-server: eval 16.8 tok/s median at 16-20k context (n=15), 13.5 at 24k, 4.2 at 36k (one sample under GPU contention), vs 11.6 on Ollama in the bench: generation already about 30% faster. Cold prefill ~250 tok/s. Flags in use: `--cache-reuse 256`, `--spec-type ngram-mod` (draft acceptance 0-18% on most steps, 56-62% on edit-heavy steps, 100% on one 4 193-token write), `--slot-save-path data/llamacpp_slots` (passed, but no code ever saves/restores a slot: the folder is empty; grep finds no `/slots` call). Context is chosen by `speed_context` = request need x 1.25 (HEADROOM_RATIO) rounded to 4 096: today at 12:48:38 the server started at 24 576 for an escalated turn and at 12:54:59 it was stopped and restarted at 36 864 because the turn outgrew it (`_ensure_server`, `/home/user/PYTHON CODE/CarlEgid_MCB/engine/llm/backends/llamacpp/backend.py` lines 364-385): a full cold re-read mid-turn, "Slow first token 60 s" right after. `performance.pin_context_per_turn` protects only the Ollama planner.

## B. Ranked improvements (seconds saved per bench turn of 1 086 s; "A/B" = run_coding_bench.py protocol)

1. **Stop llama-server restarts and lost KV mid-turn** (-70..-150 s per affected turn; every turn that grows past need x 1.25 pays a cold re-read of 17-35k tokens at 250 tok/s plus 2-15 s startup). Evidence: engine.log 12:48-12:55 today; `context_needs.json` says turns need 20-24k while bench prompts reach 25-35k. Where: `engine/llm/backends/llamacpp/backend.py` `speed_context`/`_ensure_server`; `engine/llm/context/context_plan.py` HEADROOM_RATIO 1.25. Options: (a) pin the server context per turn from the learned growth (first prompt + p90 of max-first per model, like `turn_context_pin.py`), (b) save the slot before any stop and restore after start (`POST /slots/0?action=save|restore`, the path is already passed; ~1.2 GB for 24k q8 tokens), (c) `llamacpp.context_for_speed: false` (planner context, costs 1-2 expert layers: ~16.8 -> ~15 tok/s). Risk: (a) fewer experts on GPU from the start; (b) disk write time. A/B: `--suite v2 --label v2-ctxpin` vs current, count "llama-server ready" lines per task in engine.log and compare `profile_runs.py` prefill.
2. **One plan instead of three** (-60..-100 s, 6-9%). Today a coding turn writes: the requirements side question (26 s, `prompting.py` `prepare_requirements` -> `_early_query`), the initial analysis call (36 s, `_initial_analysis`, num_predict 400) and then CODING_MODE step 2 "PLAN: write with update_working_memory ..." (62 s, 559 tok/call) in `engine/agents/prompts/prompts.py`. Proposal: when the analysis ran, drop step 2 (the analysis is already appended as "## Your initial analysis"), and have the analysis call return the requirements fields too (one call). Settings: `agent.initial_analysis_min_words`, `agent.intent_contract`, prompt text; knob `coding_prompt_fragment` exists in `bench/harness_knobs.yaml`. Risk: pass rate on small models. A/B: `scripts/evolve_harness.py` knob coding_prompt_fragment with a fragment without step 2; or `run_coding_bench.py --suite micro --label micro-oneplan --baseline micro-full`.
3. **probe_nudge and failing_test_prefetch ON in full turns** (-60..-120 s if probes halve; debug scripts are 192 s/turn = 18%; the two failing-test tasks spent 130-170 s before the first step and re-ran the failing test 5-8 times). Settings `agent.probe_nudge: on`, `agent.failing_test_prefetch: on` (both `auto` = lean only). Code: `engine/coding/strategies/probe_scripts.py`, `engine/coding/analysis/failing_test_prefetch.py`. Risk: low (one note). A/B: T37 as written in TODO.md.
4. **Make compaction rarer and cheaper** (-40..-80 s; 12 compactions in 13 turns at ~90 s each = 83 s/turn). (a) Deterministic task state from the tool log instead of a model call (`fallback_summary` already exists in `engine/agents/loop/task_state_compactor.py`): -44 s each; (b) less prompt per step: recitation K is 4 for the coder (see 5) = 62k chars/13 turns, static-check notes, edit_file result windows (median 1 290 chars) -> `agent.recitation_every_steps` 12 or 0 for the coder, shorter edit results (`engine/tools/code/*` edit output); (c) on llama-server `--cache-reuse` keeps system+tools (~8.5k of 19k tokens) across the compaction cut, so the re-read already shrinks ~45%. Risk: (a) summary quality. A/B: knob `recitation_every_steps` [0, 4, 8, 12] exists; count `compaction` events per task.
5. **Take qwen3-coder:30b out of the "small" class** (-15..-30 s average, -90 s on bug tasks). Dense-equivalent 30^0.7 x 3^0.3 = 15.04 <= `agent.assist_small_max_b` 16 -> SMALL in `engine/coding/assist/model_profile.py`: triggers agentless safe mode on bug fixes (`agentless_mode: auto`, 176 s on 2 tasks, both failed; "reproduction test discarded (setup error)" x2 in the log), recitation every 4 steps, kv_cache_floor, quant advice, workflow examples. Setting: `agent.assist_small_max_b: 14` or `agent.agentless_mode: off`. A/B: knob `agentless_mode` on `--suite v2 --category bugfix_single`.
6. **Smaller coding tool set / lean harness (D87, T36)** (-40..-70 s: 6.7k tool tokens re-read cold ~2.5 times per turn = 55 s, plus fewer compactions and less attention per token). `agent.harness: lean` offers 18 tools (`engine/agents/strategy/harness_profile.py`), no analysis/requirements/working memory/recitation. Risk: lost capability (find_tools was never used). A/B: T36 (`--suite micro --harness-profile full|lean`, then v2).
7. **Short-circuit test re-runs without a change** (-10..-25 s; 28 steps, 393 s). `engine/tools/code/tests.py`: same command and no file changed since the last run -> cached result + one line; the LEAN prompt already says "run the tests again only after a change". Low risk.
8. **Invalid tool calls** (-10..-30 s; 7 XML parse errors + 4 edit mismatches = 2-4%). On llama-server the OpenAI bridge parses differently: measure with `tool_call_telemetry`/`tool_reliability.json` first; `agent.constrained_recovery_models` is the existing experiment.
9. **Route coding chats to the coder from the start** (chat data: 10 escalations, ~430 s on the 4B before each handoff + 36-155 s cold read). `router.agent_model` already names the coder; the escalated turns were "route qwen3.5:4b (chosen)". `performance.cost_aware_escalation` is ON since 10-11 but has no coder turns in the traces yet.
10. **Residency blind to llama-server (live hazard, not in the bench data)**: `ResidencyPolicy.loaded()` reads only Ollama /api/ps (`engine/llm/residency/residency.py`), so during a coder turn on llama-server no model is "resident": aux jobs on qwen3.5:4b (title, memory extraction, localization picks, ripple judge, knowledge summary) run at once and `before_ollama_load` (`engine/llm/residency/backend_yield.py`) stops the idle coder server when the 4B does not fit beside it (5.5 GB + 3.5-4.4 GB on 8 GB) - the server is idle between steps while a tool runs. Seen today 13:15:49 at a turn boundary; verify mid-turn on the next live coding turn (engine.log "stopped to give its VRAM"). Fix: count the llama-server model as resident / defer side calls while the backend has a turn active. Also `llamacpp.idle_timeout_s: 600` stops the server during a >10 min tool run or permission wait.
11. Speculative decoding draft model (`llamacpp.draft_model`): n-gram acceptance is high only on edits; a small draft would need a download (owner's permission) and VRAM that costs an expert layer. Unmeasured, optional.

## C. Settings already present that the data says to switch

Switch on / change: `agent.probe_nudge: on` and `agent.failing_test_prefetch: on` (item 3); `agent.recitation_every_steps: 12` (or 0 for the coder) (item 4); `agent.assist_small_max_b: 14` or `agent.agentless_mode: off` (item 5); `agent.harness: lean` only after T36; `llamacpp.context_for_speed` keep, but needs the per-turn pin / slot save (item 1, code).
Verified working in the traces/log: `performance.pin_context_per_turn` ("kept at 65536 for the rest of the turn" on 10-12; 16 mid-turn num_ctx changes before 10-11, none after), `agent.stable_prompt_per_chat` (system prompt identical at all 39 mid-turn prefix changes), `agent.stable_tool_set` (tools_hash changed mid-turn only after a parse error), `performance.cold_prefill_stats` (strategy_speeds.json: cold 1 568 vs inflated 15 289 tok/s for the 4B), `performance.slow_mode_ratio` (13 events, re-plans logged), `residency.defer_side_calls` (6 side-call losses, all pre-10-11), `agent.compaction_structured` (7 `compaction_failed` now fall back).
Shipped but not working as hoped: `agent.script_repair_by_edit` used 2 times vs 23 near-copy scripts (hint too weak); `agent.read_file_multi_path` 0-1 uses; `residency.rewarm_chat_cache` never appears in the log; `--slot-save-path` never used (item 1b).

## D. Decisions for the owner

1. Pin the llama-server context per turn and/or save-restore slots (code change, no setting today) - or accept the restarts.
2. Make residency aware of the llama-server model so 4B side calls are deferred during a coder turn (code change).
3. One plan per coding turn: remove CODING_MODE step 2 when the analysis ran and merge requirements into the analysis call (prompt change, A/B first).
4. T37 now (probe_nudge/failing_test_prefetch on in full turns) or straight to T36 (lean)?
5. Reclassify the 30B MoE (assist_small_max_b 14) or just turn agentless off for it.
6. Compaction summary without a model call (saves ~44 s each, loses the model's own summary).
7. Coding chats on the coder directly instead of 4B -> escalation.
8. Draft model for speculative decoding (needs a download) - optional.
9. D87 smaller tool set, as already queued.

A/B protocol for all of the above: CarlEgid idle (the bench refuses a busy GPU), `scripts/evolve_harness.py` staging engine with the knobs in `bench/harness_knobs.yaml` (harness, probe_nudge, failing_test_prefetch, recitation_every_steps, agentless_mode, coding_prompt_fragment; `assist_small_max_b`, `initial_analysis_min_words` and `llamacpp.*` would need adding to ALLOWED_SETTINGS or a staging settings.local), or `scripts/run_coding_bench.py --suite micro --label X` then `--baseline X --compare-only`; after each run `scripts/waste_report.py --label X` and `scripts/profile_runs.py --label X` (prefill, compactions, debug-script share), and grep engine.log for "llama-server ready" per task. Scratch analysers: `/tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/70448193-475f-42ac-9464-225487cf651a/scratchpad/analyze_traces.py` and `analyze_losses.py` (read-only, reusable on any trace folder).


## R3_harness_gaps (raw reviewer report)

# CarlEgid coding agent vs the best coding agents — read-only comparative review (2026-10-12)

Scope: repo `/home/user/PYTHON CODE/CarlEgid_MCB` at main 26306c7f, nothing edited, no engine started, no model loaded. Below `ROOT` = that path. Rejected/done items were checked against TODO.md ("Not adopted", I1-I30 round, T27-T29/T36/T46, I205-I208), docs/DEVELOPMENT_RULES.md and docs/REVIEW_AGENTS_SELF_2026-10-11.md section C, so nothing below re-proposes what was refused (cloud mode, 7-role team, DAP debugger, devcontainers, auto-commits per edit) or what is already queued (T10 X1, T27-T29, T36-T38, T46, I3 fresh_restart, D1 architect-editor, D108 container sandbox, C1-C8).

Measured facts used (read-only from `ROOT/data`): `edit_stats.json` qwen3.5:4b edit_file 24 ok / 9 failed (27%), write_file 19/1; qwen3-coder:30b edit_file 81/5 (6%), write_file 32/0. `tool_call_stats.json` qwen3.5:4b 616 native / 4 schema / 10 unknown_tool. Traces (`data/traces`, `data/bench/runs`): 22 "text to replace not found", 0 "appears N times", 0 "changed since read", 0 "merged by the apply model" (the apply model has never run on this machine), 0 syntax-guard refusals. Bench: full-v2-20261007 38% (13 tasks), v2-english 62% (8), v1 88%.

## (A) Feature matrix — CarlEgid vs Claude Code (CC), Aider, OpenHands (OH), Cline, Cursor, SWE-agent (SWE), Codex CLI

Legend: HAS / PARTIAL / MISSING; the others' column names who the technique is identified with.

| Technique | CarlEgid | Where (ROOT/…) | Others |
|---|---|---|---|
| Exact search/replace edit, uniqueness check, whitespace/indent tolerance | HAS | engine/tools/files/edit.py (`apply_replacement`, `_find_tolerant`, `_reindent`) | Aider diff, Cline replace_in_file, CC Edit |
| Fuzzy/near-match block apply when old_text is slightly wrong | PARTIAL: only for apply_patch hunks (patch.py NEAR_MATCH 0.88) and only as a *window offer* for edit_file (`best_match_block`, shown, not applied) | edit.py `offer_window`; patch.py `_locate` | Cline (line-trimmed + block-anchor fallback), Aider (whitespace-flex + `...` elision), Roo (0.9 fuzzy) |
| Anchored "HEAD[upto]TAIL" span edit (no retyping of the middle) | HAS (unique to CarlEgid) | edit.py `find_upto_span` | — |
| Edit by symbol name (whole def) | HAS | engine/tools/files/symbol_edit.py | — (Serena-like) |
| Edit by line range with a fresh numbered window | PARTIAL: built, `agent.edit_line_ranges: false`, never A/B'd | edit.py `_edit_lines`, engine/tools/framework/tool_variants.py | SWE `edit start:end` |
| Unified diff with tolerant hunk placement | HAS | engine/tools/files/patch.py | Aider udiff, Codex apply_patch |
| Whole-file rewrite for small files / lesser models | HAS (block format, ≤150 lines) | engine/coding/assist/edit_format.py | Aider "whole" default for lesser-known models |
| Edit format chosen per model from MEASURED failures | HAS (unique) | edit_format.py EditStats | Aider: static per-model table |
| Apply model merging a failed/lazy edit (Cursor instant-apply) | PARTIAL: built, inactive here (needs a *coder* model ≤½ the main model's size; none installed for the 4B; qwen3.5:4b is not "coder" for the 30B) | engine/coding/strategies/fast_apply.py `_candidates` | Cursor apply, Morph |
| Edit-time syntax guard (refuse unparsable result) | HAS | engine/coding/workspace/edit_guard.py | SWE ACI linter guardrail |
| Post-edit: diff + numbered excerpt + line shift + linter in the same step | HAS (unique combination) | edit.py `write_and_report`, `edit_excerpt`; engine/coding/analysis/diagnostics.py | Cline re-reads final content; Aider auto-lint |
| Read-before-edit, stale-file detection (sha/mtime/inode) | HAS | engine/coding/workspace/file_versions.py | CC, Cline |
| Repo map ranked by personalized PageRank over symbol refs/imports | HAS (+ co-change, tests, semantic RRF) | engine/coding/repo_index/pagerank.py, retrieval.py; engine/coding/analysis/code_map.py (5000 chars, coding turns only) | Aider repo map |
| LSP / call graph / outline / lookup_api | HAS | engine/coding/lsp, engine/tools/code/intel.py, graph.py | Cursor, Cline (partial) |
| Lint after every edit, errors fed back | HAS (critical rules per edit; batch static checks; type checkers at standard) | diagnostics.py; engine/coding/verification/static_checks.py | Aider --auto-lint (default on) |
| Tests after edit batch, failures fed back mid-turn | HAS (debounced impact run → step note) | engine/coding/verification/loop_hooks.py `before_tool_calls` | Aider --auto-test (opt-in) |
| Baseline/regression detection at light level | PARTIAL: `agent.verification_light_baseline: false` | engine/core/settings/agent.py | — |
| Fix rounds / retry on failure | HAS (2 per turn; adaptive off, T27) | engine/agents/review/coordinator.py, levels.py | Aider second try (+25-36 pts) |
| Plan / act split | HAS (per-chat Plan first, read-only tools, plan card) | engine/agents/modes/plan_mode.py | Cline Plan/Act, CC plan mode |
| Plan-then-edit in one model (short no-tool analysis before step 1) | HAS (num_predict 400, appended as step note, same prefix) | engine/agents/loop/prompting.py `_initial_analysis` | Aider architect (same model) |
| Architect → editor with two models | HAS, off (D1 until T29) | engine/agents/strategy/architect_editor.py | Aider |
| Todo list (TodoWrite / update_plan / Focus Chain) | HAS | engine/tools/personal/todos.py; recitation every K steps engine/agents/loop/recitation.py | CC, Codex, Cline |
| Working memory / scratchpad | HAS (update_working_memory; "Code state" auto section) | engine/tools/personal/memory.py; engine/coding/turn/work_state.py | OH, Cline memory bank |
| `think` no-op tool (structured reasoning between tool calls) | MISSING (adaptive native thinking exists for hybrid models; qwen3-coder:30b has no thinking capability) | engine/agents/loop/adaptive_thinking.py | Anthropic think tool, SWE-agent variants |
| Instruction files (CarlEgid.md/AGENTS.md/CLAUDE.md/.cursorrules/.clinerules, subfolders, @imports, lint, /init) | HAS (layered D40b; C2 gating bug queued) | engine/coding/knowledge/folder_instructions.py, imports.py, instruction_lint.py, init_draft.py | CC CLAUDE.md, Codex AGENTS.md, Cursor rules |
| Path-scoped rule files (`.cursor/rules/*.mdc` with `globs`, `.clinerules/` directory, `.github/copilot-instructions.md`) | PARTIAL (folder-scoped only; root `.cursorrules`/`.clinerules` files only) | folder_instructions.py | Cursor, Cline |
| Skills (SKILL.md, progressive disclosure), keyword-triggered packs | HAS (packs = OH microagents; SKILL.md folders; learned skills; forked skills off) | engine/agents/prompts/instruction_packs.py; engine/memory/agent_skills.py | CC skills, OH microagents, Codex skills |
| Hooks on tool/turn events | HAS (after_edit, before_finish, before/after_tool, prompt_submit, turn_stop, chat_start; project + global) — PARTIAL on CC's PreCompact / SubagentStop / SessionStart | engine/coding/workspace/project_hooks.py | CC hooks |
| Context compaction keeping first + tail, summarising the middle | HAS (block policy; structured task-state compaction; fallback summary without a model) | engine/llm/context/context_builder.py; engine/agents/loop/task_state_compactor.py | OH LLMSummarizingCondenser, CC auto-compact, Cline /smol |
| Restart from summary / task hand-off | HAS, off (I3 fresh_restart, T27) | engine/agents/loop/fresh_restart.py | Cline new_task, CC |
| Old tool-output masking | HAS | context_builder.py MASK_TRIGGER_TOOL_OUTPUTS; engine/coding/analysis/output_digest.py | OH observation masking |
| Fresh-context sub-agents (explore, coder, reviewer) | HAS (0 spontaneous delegations measured; harness delegation + Agent Gate built) | engine/agents/specialists/*, engine/agents/loop/harness_delegation.py | CC subagents, Codex, Cline subagents |
| Harness-driven decomposition of multi-file tasks | HAS, off, never A/B'd | engine/agents/strategy/sequential_parts.py | — |
| Independent reviewer that did not write the code; claim checker | HAS | engine/agents/review/reviewer.py, claims.py | CC /review (partial elsewhere) |
| Checkpoints / undo / worktrees | HAS (file restore points, git command snapshots, best-state restore on reset, worktrees) | engine/coding/workspace/checkpoints.py, command_snapshot.py, worktrees.py | Cline checkpoints, CC rewind, Codex worktrees |
| Sandboxed tests/commands | HAS (bubblewrap, per-purpose; container profile = D108) | engine/sandbox | Codex seatbelt/landlock, OH docker |
| Agentless safe mode (localize → repro → K patches → validate → majority) | HAS (auto for small models on bug tasks) | engine/coding/strategies/agentless.py | — (Agentless/Kimi-Dev research) |
| Best-of-N / arena / tree search / cross-tests / critic | HAS (auto at deep; tree search off; T18) | engine/agents/strategy/best_of_n.py, tree_search.py; engine/coding/strategies/arena.py | — |
| Test-first: reproduction test, acceptance tests first, failing-test prefetch, red/green proof | HAS (prefetch auto = lean only, T37/T46) | engine/coding/analysis/reproduction.py, failing_test_prefetch.py; verification/redgreen.py | — |
| Debugging protocol, SBFL localization, spec inference, bisect, trace, ddmin, probes | HAS (unique set) | engine/agents/modes/debug_mode.py; engine/coding/analysis/spectrum.py, spec_inference.py; engine/coding/assist/minimize.py, probes/ | — |
| Mutation testing of changed lines, ineffective-test finding, coverage of changed lines | HAS (thorough) | engine/coding/verification/mutation.py, findings.py, coverage.py | — |
| Constrained decoding for tool calls | PARTIAL: only the ONE-shot recovery of invalid calls (X1, off, T10) + JSON-schema side questions; no grammar on normal calls (by design: "Let Me Speak Freely") | engine/agents/loop/constrained_recovery.py; engine/coding/assist/structured.py | Ollama/llama.cpp grammars |
| Text-format tool-call repair (Qwen XML, Llama, Gemma, …) + telemetry | HAS | engine/agents/loop/tool_call_repair.py, engine/agents/tool_choice/tool_telemetry.py | — |
| Text SEARCH/REPLACE edit blocks (no JSON escaping of code) as an edit channel | MISSING in the agent loop (used only inside Agentless sampling) | agentless.py | Aider diff format, OH (older), Cline |
| Tool set fitted to small contexts; sticky tool list; stable order | HAS | engine/agents/tool_choice/tool_fit.py, tool_stability.py | — |
| Few-shot for ≤9B models; "Next step" rule hints; recap; escalation to a bigger model | HAS | engine/agents/tool_choice/few_shot.py; engine/coding/assist/next_step.py, recap.py, escalation.py | — |
| Lean harness profile, auto by measured outcomes | HAS (off until T36) | engine/agents/strategy/harness_profile.py, harness_choice.py | — |
| Language packs with guides | HAS (16 languages) | engine/coding/language_packs | — |
| Benchmark harness: suites, gate, compare-tool, waste report, knob search | HAS | scripts/run_coding_bench.py, waste_report.py, bench/harness_knobs.yaml | Aider polyglot bench |

Net: CarlEgid has or exceeds every proven technique of the seven tools except three genuine gaps (deterministic near-match edit apply; a text edit-block channel; a `think` tool) and a handful of built-but-off switches that have not been measured.

## (B) Ranked list — missing or partial techniques by expected impact on code quality with qwen3.5:4b, qwen3-coder:30b MoE, qwen3.6-35B-A3B

Every design: a setting with off = byte-identical prompts; tool-result-only changes cost nothing in the prompt cache (results are new messages appended to the transcript).

### B1. Deterministic near-match apply for edit_file / multi_edit (new) — impact HIGH for the 4B, effort SMALL
- Evidence: all 14 measured edit_file failures and all 22 traced ones are "text to replace not found" (0 ambiguous, 0 stale, 0 guard). Each one costs a whole model step (~tens of seconds to minutes at ~12 tok/s) and often a re-read. The apply model that should catch them has never run here.
- Design: in `ROOT/engine/tools/files/edit.py` `apply_replacement`, after `_find_tolerant` fails, reuse patch.py's near-match rule (every line similarity ≥ 0.6, average ≥ 0.88, best window better than the second by ≥ 0.04, same line count as old_text) via `best_match_block`; apply only when the match is unique under that margin; the result says "matched approximately lines a-b (N characters differed)" and shows the replaced original lines above the diff, so the model sees exactly what went. Then the existing path: syntax guard, restore point, diagnostics, excerpt. Setting `agent.edit_near_match: off | auto | on` (auto = size class small/medium of engine/coding/assist/model_profile.py); EditStats records a distinct outcome `edit_file_near` so the edit-format policy can read it.
- Prompt-cache impact: none (tool results only; schema unchanged).
- A/B: `run_coding_bench.py --suite micro --model qwen3.5:4b --label near-off|near-on --repeat 2`, then m02/m03/m05 only on v2 bug tasks; compare EditStats failure share, steps per task, `waste_report.py` reread/failed_call counts, pass rate; refuse when wrong-place edits appear (check `changes.diff` of failed tasks).
- Risk: an edit landing on the wrong block; the margin rule, the shown original lines and the restore point bound it. Keep the window offer (B3) for everything the margin refuses.

### B2. Text SEARCH/REPLACE edit blocks recognised as edit_file calls (new) — impact HIGH for 4B / 35B, effort MEDIUM
- Why: a JSON tool-call argument forces small models to escape multi-line code (`\n`, `\"`, backslashes); Aider's whole leaderboard rests on text-format edits because models "struggle with diff-formatted edits" least in that form, and CarlEgid's own Agentless pipeline already samples SEARCH/REPLACE text blocks for exactly this reason. The 35B abliterated model's measured tool-call reliability of 0.28 (TODO I208) makes a non-JSON edit channel the most direct lever for it.
- Design: `ROOT/engine/agents/loop/tool_call_repair.py` gains one more recognised text format: a fenced block ```` ```edit path/to/file ```` containing `<<<<<<< SEARCH … ======= … >>>>>>> REPLACE` (several blocks = multi_edit), mapped to the normal edit_file/multi_edit call, so permissions, read-before-edit, syntax guard, restore point, diagnostics and EditStats are untouched; telemetry outcome `text_format` detail `edit_block`. For models of the small class (and any model whose measured edit_file failure share ≥ HIGH_FAILURE) the BLOCK_NOTE of edit_format.py gets one sentence showing the form (that note is already model-specific and sticky per chat, so the prefix stays stable within the chat). Setting `agent.text_edit_blocks: off | auto | on` (auto = small class + measured-weak models); off = recogniser disabled and note unchanged.
- Prompt-cache impact: ~60 tokens in the sticky edit note only when on; otherwise none.
- A/B: micro then the v2 bugfix categories with qwen3.5:4b and the 35B (`--label teb-off|teb-on`), metrics as B1 plus the share of edits arriving as text blocks; for the 35B compare against the X1 arm (T10) so the two are not confounded.

### B3. Turn on and A/B the line-range fallback already built (`agent.edit_line_ranges`) — impact MEDIUM, effort ZERO code
- C7 asked for it and it exists (edit.py `offer_window`, `_edit_lines`, tool_variants.py), still false and unmeasured; traces show 0 "Closest region" offers, i.e. it has never been exercised live. It changes the edit_file schema when on (two optional integers), which is allowed by the "off = byte-identical" rule and is sticky per chat. Add it to the T27 list: micro suite, qwen3.5:4b, off vs on; keep per model through `agent.strategy_overrides`. With B1 it covers what the margin refuses.

### B4. A `think` scratchpad tool for coding turns of models without native thinking (new) — impact MEDIUM for qwen3-coder:30b, effort SMALL
- qwen3-coder:30b has no `thinking` capability, so its only reasoning channel is prose beside tool calls; the waste report showed 25% of generated tokens in print-only probe scripts, i.e. the model "thinks by running code". Anthropic's think tool (τ-bench) and SWE-agent's ablations show a cheap structured scratchpad improves tool-use consistency where decisions chain. CarlEgid's update_working_memory is heavier (rewrites a notepad, counted as harness overhead) and the todo list is for steps, not reasoning.
- Design: `ROOT/engine/tools/orchestration/turn_control.py` adds `think(thought: string)` — read-only, no side effects, constant result "Noted.", never shown as a card; offered at the first request of a coding turn only when `agent.think_tool: off | auto | on` (auto = model without the thinking capability as adaptive_thinking.py already detects, size class ≤ medium, not lean); listed once in the sticky tool list (same mechanism as code_mode/run_helper: a fixed schema, prefix-stable within the chat). The CODING_MODE prompt is not touched (DEVELOPMENT_RULES forbids padding it); one sentence goes in the model-specific sticky note. narration_repeats.py already stops a model that loops on it.
- Prompt-cache impact: one ~120-token schema in the tool list when on; none when off.
- A/B: micro + v2 with qwen3-coder:30b; metrics: steps before the first change, debug_script count, pass rate, time; also check it does not fire for qwen3.5:4b (hybrid thinking) under auto.

### B5. A/B the built harness-driven decomposition (`agent.sequential_decomposition`) — impact MEDIUM on multi-file tasks, effort ZERO code
- Built (sequential_parts.py), off, no T-item measures it although the traces show 0 self-made splits and the multi-file v2 tasks (06_shapes_refactor, 08_split_utils_module, 17_monorepo_geo_units) are where the 38% pass rate is lost. Add to T27: `--suite v2 --category <multi-file>` on qwen3-coder:30b, off vs on; enable per model/task kind through strategy_overrides.

### B6. Make the apply model possible on this machine — impact LOW-MEDIUM, effort SMALL (+ an owner decision)
- fast_apply.py requires `profile.coder` and size ≤ ½ the main model: with qwen3-coder:30b as the main model, qwen3.5:4b is refused only for not being coder-tuned; with the 4B as the main model nothing ≤ 2 B is installed. Design: `agent.apply_model_general: false` → true lets a general small instruct model be the apply model (validate_merge already rejects any merge that adds or removes lines the edit does not explain, so the safety does not rest on the model); and/or the owner allows pulling a ≤2 B coder (e.g. qwen2.5-coder:1.5b, ~1 GB) — never without permission (memory rule). Cache impact: a side call on a second model; residency.py decides whether it fits next to the main one (it does: 4B + 30B MoE experts on CPU). Measure with the EditStats `fast_applied` outcome.

### B7. Baseline tests inside light/lean turns (`agent.verification_light_baseline`) — impact MEDIUM on "wrong fixes", effort ZERO code
- Built, off; C7 noted that lean cannot tell regressions. Include it as a third arm of T36 (`--harness-profile lean` with and without the baseline) so the lean decision is not taken against a profile that is blind to regressions.

### B8. Per-model read window (SWE-agent's 100-line finding) — impact LOW-MEDIUM, effort SMALL
- read_file's default `max_lines` "depends on the context"; SWE-agent measured that a ~100-line window with scrolling beat larger dumps for its models. Design: `agent.read_window_small_lines: 0` (0 = today); when set and the model is small class, the default window of read_file (not the maximum) is that value, and next_step.py's "outline first" rule already covers large files. Tool result only; A/B on micro (reread count, steps, pass).

### B9. Rule-file and hook parity — impact LOW (parity, not quality), effort SMALL
- `.cursor/rules/*.mdc` with `globs:` frontmatter, the `.clinerules/` directory form and `.github/copilot-instructions.md` as lower-priority read-only sources in folder_instructions.py, applying only when the turn touches a matching path (same mechanism as the per-folder notes, so the stable prompt does not move); verify C8's claim that `.clinerules` is not read (the module lists it). Hook events PreCompact / SubagentStop / SessionStart in project_hooks.py for Claude Code parity. Setting `agent.rule_files_extended: false`.

Not proposed (already covered or rejected): grammar-constrained normal tool calls (CarlEgid's "constrain only the recovery" stance is right; X1/T10 covers the 35B), a separate planner model (planner_model exists), fuzzy matching for apply_patch (exists), re-read after edit (exists), Cline new_task (= fresh_restart, T27), Aider auto-commits (restore points cover undo; owner's git policy), container sandbox (D108), architect-editor (D1/T29).

## (C) What CarlEgid does that the others do not — keep
1. Edit format chosen per model from measured failure rates, sticky per chat (edit_format.py); anchored `HEAD[upto]TAIL` edits; `replace_symbol` by qualified name; the syntax guard refusing an edit before it is written; the post-edit numbered excerpt with the line shift so no re-read is needed.
2. Edit-time facts no other tool computes: API cards of the installed signatures the edit starts using, signature watch over the call sites left behind, constraint checks ("stdlib only", protected files) at edit time, deprecation notes from the runs, dependency card, knowledge-cutoff rule, auto-format of only the turn's lines.
3. Verification depth: baseline + impact selection, red/green proof of new tests, ineffective-test and surviving-mutant findings, changed-line coverage, app check in a headless browser, deterministic security gate, claim checker that corrects the final answer against the evidence log, requirements / Intent Contract checked deterministically, ripple checklist.
4. Bug-fix machinery for small models: Agentless safe mode with majority vote, SBFL localization with skeleton picks, spec inference, failing-test prefetch, reproduction test states, runtime probes (edge cases, complexity growth, old-vs-new differential), ddmin minimisation, runtime trace, git bisect in a temporary worktree, best-state restore at a strategy reset, escalation to a bigger installed model.
5. Local-hardware engineering: prompt-cache contract enforced by tests, residency-aware side calls that extend the chat prefix, tool set fitted to 8k contexts, adaptive per-step thinking, harness profile chosen from measured outcomes with a noise margin, strategy overrides per model and task kind, tool-call repair for eight text formats with per-model telemetry, repetition / echo / capability / claim guards, quantization and KV-cache advice.
6. Measurement culture: bench suites with a release gate, `--compare-tool` grading of other agents under the same hidden checks, the waste report, knob search (evolve_harness), per-model model cards. None of the seven tools ships this.

## (D) Owner decisions
- D-A Build B1 (near-match apply) and B2 (text edit blocks) now, both off by default, and schedule their micro/v2 A/Bs right after T36 in the campaign? Suggested: yes, B1 first (smallest, targets 100% of the observed failure mode).
- D-B B2 opens a non-JSON edit channel (it maps onto edit_file, so permissions and guards are unchanged): acceptable, or keep edits JSON-only? Suggested: allow it behind `auto` (small + measured-weak models only).
- D-C B4 `think` tool: accept ~120 prompt tokens per request in coding turns of non-thinking models (qwen3-coder:30b) for the A/B? Suggested: yes, `auto` scope as described; decide by the A/B.
- D-D B6 apply model: (a) allow a general small model (qwen3.5:4b) to serve as the apply model for the 30B coder, and/or (b) permission to pull a ≤2 B coder (~1 GB) so the 4B main model gets one. Suggested: (a) now; (b) only after B1/B2 show what is left.
- D-E Add to the T27 list the zero-code A/Bs: `agent.edit_line_ranges` (B3), `agent.sequential_decomposition` on multi-file v2 tasks (B5), `agent.verification_light_baseline` as a T36 arm (B7). Suggested: yes, in that order.
- D-F Parity-only items (B8 read window, B9 rule files and hook events): now or after the campaign? Suggested: after the campaign.

Sources consulted for the comparison: [Aider lint/test](https://aider.chat/docs/usage/lint-test.html), [Aider edit formats](https://aider.chat/docs/more/edit-formats.html), [Aider leaderboard notes](https://aider.chat/docs/leaderboards/notes.html), [Aider repo map (secondary)](https://github.com/NousResearch/hermes-agent/issues/535), [Claude Code hooks](https://docs.claude.com/en/docs/claude-code/hooks), [Anthropic think tool](https://anthropic.com/engineering/claude-think-tool), [OpenHands condenser](https://docs.openhands.dev/sdk/arch/condenser), [OpenHands keyword microagents](https://docs.all-hands.dev/usage/prompting/microagents-keyword), [Cline plan/act](https://docs.cline.bot/core-workflows/plan-and-act), [Cline deep planning / Focus Chain / checkpoints](https://docs.cline.bot/features/deep-planning), [Cline new_task](https://docs.cline.bot/exploring-clines-tools/new-task-tool), [SWE-agent README](https://github.com/khangich/SWE-agent), [Codex CLI docs](https://developers.openai.com/codex/llms-full.txt), [Cursor instant apply](https://cursor.com/blog/instant-apply).


## R4_bench_failures (raw reviewer report)

# Why CarlEgid's coding tasks fail — read-only analysis of the recorded bench runs

Data read: `data/bench/results.jsonl` (47 rows: 32 pass / 15 fail), `data/bench/runs/**` (v1 artifacts; v2 run 20261007_031741 with run.json, events.jsonl, changes.diff, check.txt, 17 turn traces), `bench/tasks/*`, `bench/suite_v2/*` (hidden tests + reference solutions), `data/bench/campaign_20261007/*`, `scripts/waste_report.py --dir data/bench/runs/20261007_031741` (read-only run), engine sources. All v2 failures are from commit 17a5bd5 (2026-10-06), model qwen3-coder:30b, verification "standard", harness "full", 8 GB GPU with only 29-31 % of the model resident (trace `slow_first_token` events) → 11.6 tokens/s generation, steps of 20-200 s, so a 900-1500 s budget buys 20-46 steps. Nothing was edited or run that loads a model.

Compact per-task timelines I rendered are in `/tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/70448193-475f-42ac-9464-225487cf651a/scratchpad/tl/*.txt` (script `walk_trace.py` next to them) if the caller wants to re-check a claim.

## (A) Failure causes — 15 failed rows (7 v1, 8 v2; all 8 v2 failures are TIMEOUT = `stop_status: user_stop`, the bench killed the turn at the budget)

| # | Primary root cause | Count | Rows (task @ run label) | Key evidence |
|---|---|---|---|---|
| 1 | **Wrong understanding / wrong root cause** (fix addresses the symptom or misreads the spec) | 4 | v2/03_inventory_reservations; v2/04_library_late_fees; v1/07_js_fix @ v2-english; v1/07_js_fix @ full-v1-20261007 (FALSE DONE) | 03: patched `StockLedger.reserve` to accumulate per order_id; real bug is `Order.id = field(default=_next_id())` in models.py (reference solution) — its own debug output showed `{'ORD-00001': 2}` after order B and it did not notice. 04: charged `days_late - GRACE_DAYS` (spec: every day incl. grace once past it) and never touched receipts.py (hidden: 8 fails). 07 ×2: regex `\b\w` / `\b\w+` is ASCII-only; its own test strings ("café résumé naïve") have no accented first letter, so the self-test passed. |
| 2 | **Wrong directory — edits landed outside the working copy** (escaped into CarlEgid's own tree) | 3 | v2/02_report_dates (changes.diff EMPTY); v2/11_failing_test_slug; v1/06_large_file_edit @ v2-english (inferred from mtimes) | 02: `python_session` failed with `ModuleNotFoundError: ledger_report` (kernel cwd = chat workspace, `engine/tools/code/python_session.py:72,202`), the model then `cd /home/user/PYTHON CODE/CarlEgid_MCB`, found `bench/suite_v2/02_report_dates/repo` with `find`, and edited **the benchmark fixture** `bench/suite_v2/02_report_dates/repo/ledger_report/parsing.py` (+2 untracked test files there); correct diagnosis, right fix, wrong tree. 11: same excursion (`find /home/user/PYTHON CODE/CarlEgid_MCB ...`) and `edit_file` on `bench/suite_v2/11_failing_test_slug/repo/slugkit/slug.py`. v1/06 v2-english: work copy `pricing.py` mtime = copy time (09:48:59, never written), while the *previous run's* `20261005_102838/06_large_file_edit/pricing.py` was rewritten at 14:51:11, inside this task's window. Not flagged INVALID: the fixture guard (`run_coding_bench.py:1727-1760`, commit 2be66d2f, 2026-10-07) post-dates the campaign. |
| 3 | **Infrastructure: engine/model never answered (client ReadTimeout, 1 step, 0 tool calls)** | 3 | v1/08_refactor_dedupe @ v2-english (1800 s); v1/01, v1/02 @ v3-optimized (900/1800 s) | `errors: ["ReadTimeout: "]`, `tools: {}`. Not coding failures; the "v3-optimized" settings experiment hung the engine. |
| 4 | **Incomplete change** (part of the request done, rest never attempted) + **turn never terminates** | 2 | v2/01_invoice_rounding; v2/06_shapes_refactor | 01: fixed `line_vat` only, `line_net` still `float round` → hidden `test_net_half_up` fails; prompt said "gli importi devono restare Decimal". Fix in place at 164 s, then 670 s of `run_tests` ×7 with no change, re-reads, `git show`, debug scripts; `strategy_reset` at 577 s, `escalation_unavailable`. 06: base class + `require_positive` done, but `describe/__eq__/__lt__/__hash__` left in all three subclasses (hidden `test_base_class`: "Circle still defines describe"); at 553 s the model wrote "## Summary … successfully completed" and kept doing so 6× for 860 s, always with a tool call attached (`update_working_memory`, `run_tests`, "FINAL VERIFICATION" shell scripts). |
| 5 | **Never acted — probe loop ("analysis paralysis")** | 1 | v2/12_failing_test_recurrence | 0 edits to `planner/`; 11 `run_python` probes = 593 s (85 % avoidable per waste_report), 2 debug scripts written into `scripts/` (out of scope). It stated the cause correctly at 345 s ("Feb 29 + 1 month → Mar 29, should keep end-of-month") and kept writing "conceptual_analysis.py", "check_test_clues.py". Safe mode had produced 4 invalid samples (syntax error). |
| 6 | **Own tests never green** (test_writing task) + duplicate file | 1 | v2/13_write_tests_ledger | 7 of its tests fail on the unchanged code (`InsufficientFunds: needs 1010.01, has 1000.01` — deposit never covers amount+fee), fixed by trial and error for 1200 s; 2 `edit_file` failures (text not found / identical), `git checkout` of an untracked file, then `cp tests/test_ledger.py tests/test_ledger_backup.py` → duplicate 300-line test file in the diff; `compaction_failed: empty summary` ×2. |
| 7 | **Correct fix lost before the end (large file)** | 1 | v1/06_large_file_edit @ completo-v1 (4908 s, 63 steps, 21 `run_shell`, 21 `read_file`) | `pricing.py.backup` (12:27) holds the correct fix (TAX_RATE 0.22, duplicated discount line removed); the file graded at 12:40 is the original. The model made `.original`/`.backup` copies and ended with the original content. No trace (trace mode was off on 2026-10-05). |

Aggravating factors measured across the 13 v2 traces (`waste_report`: 499 model calls, 9 897 s generation, 46 % avoidable upper bound):
- Debug-script probes: **60 of 67 `run_python` calls**, 2 500 s = 25 % of all generation (12: 10 probes/593 s; 03: 8/408 s; 04: 5/410 s; 11: 7/292 s).
- Tests re-run with no change in between: 28 steps / 393 s (06: 4 reruns; 01: 7 `run_tests` total).
- Malformed tool calls (Ollama "XML syntax error … element <function> closed by </parameter>"): 8 events (03: **5**, 01: 1, 05 coder sub-agent: 1, v1 08: 1); each costs 1-2 extra full generations (`engine/agents/loop/model_call.py:47-100`).
- Failed tool calls: 43 steps / 521 s (reviewer `run_tests` on wrong targets, `edit_file` before `read_file`, `list_directory("shapes")` → "not a folder: /home/user/PYTHON CODE/CarlEgid_MCB/shapes" because `list_directory` resolves from the process cwd (`engine/tools/files/files.py:134 paths_from_process_cwd = True`) unlike `read_file`/`edit_file` (`engine/coding/workspace/paths.py:25-29`).
- Sub-agents hitting their 8-step limit: reviewer in 02 and 10 (`levels.py:38 REVIEW_STEPS = {STANDARD: 8}`; 02 reviewer: 4 of 5 `run_tests` failed on absolute/wrong targets, and its `git_diff` was of the fixture repo, i.e. the wrong tree), explorer in 03 (65 s, 37 s of them wasted).
- Mid-turn compaction: 45-90 s per compaction plus a 44-74 s cold first step after it (02, 03, 11, 12, 13); 13 had two empty-summary failures.
- Categories not observed: wrong language/toolchain (0), explicit give-up (0), main-loop step limit (max 46 of `coding_max_steps: 50`), truncated output (only the 400-token `analysis` calls in 01/04 ended with `done=length`).

Code-quality smells in PASSED v2 diffs (`changes.diff`): 10_utcnow_migration `_parse` has a dead `except ValueError` branch that re-runs the same expression plus a redundant `.replace("+00:00","Z")`, and an unrelated indentation change in `to_json`; 09_config_ini_to_toml adds a speculative "comma-separated string for backward compatibility" branch TOML can never produce and replaces validated `getboolean` with `bool(...)`; 05_agenda_tags duplicates the whole f-string in `format_event` if/else; 07 renames parameters but keeps `customers_by_city`; 3 of 5 passed diffs end files without a trailing newline; only 05 and 07 added tests (08/09/10 none); comment noise ("# Normalize tags", "# Calculate late fee"). Passed v1 rows left stray files in the project (`test_current.js`, `verify_median.py`, `config_loader_backup.py`, `pricing.py.backup`).

## Mapping cause → mechanism that should have caught it, and what is missing/mis-tuned

1. **Escaped working copy (cause 2).** `engine/coding/workspace/paths.py:25-29 resolve_code_path` accepts any absolute path; `is_freely_writable` (38-40) only decides whether to *ask*, and the bench auto-approves every permission (`scripts/run_coding_bench.py:1158 allow_once`), so in the bench the guard is void and for a real user it is a surprising "allow write to …/bench/…?" prompt. Triggers: (a) `python_session` kernel runs with `cwd=context.workspace` (`python_session.py:72, 202`) while `run_shell` uses the project (`execution.py:171-174`) → `ModuleNotFoundError` → the model concludes the project is elsewhere; (b) `list_directory` resolves relative paths from the process cwd (`files.py:134`); (c) the system prompt prints "Working folder of this chat: …/CarlEgid_MCB/data/workspace/<id>" *before* "Open project: …" and the harness notes hand the model absolute scratch paths inside the CarlEgid tree (`engine/coding/analysis/reproduction.py:196-211`; 11's "[Reproduction test first] … e.g. /home/…/CarlEgid_MCB/data/workspace/…/scratch/test_repro_slug.py"). Commit 2be66d2f (after the campaign) added the fixture guard and "never let the agent write into CarlEgid's own folders"; (a)-(c) are still open as of this reading.
2. **Non-termination (cause 4, and the reason every v2 failure is a timeout).** `engine/agents/loop/agent_loop.py:343-386`: an answer is final only when `turn.tool_calls` is empty; a model that attaches `update_working_memory`/`run_tests` to each summary never reaches the turn-end gates (requirements check, final verification, claim check, review). `progress.py:32-44` counts any new successful call (a new `run_shell` string) as progress, so `no_progress_limit: 6` (`config/settings.yaml:197`) never fires; `narration_repeats.py` (TEXT_SIMILARITY 0.85 on the first 600 chars) does not match "## Summary" vs "## Final Summary" vs "## Refactoring Complete ✅". `wrap_up_note: false` (`settings.yaml:470`) although the bench passes `request.time_budget_s` (`turn_notices.py:79-82`): the model never learns it has 20 % of the budget left. `waste_report` already detects `test_rerun`, the loop does not act on it.
3. **Probe loop (cause 5, aggravator everywhere).** `agent.probe_nudge: auto` = lean turns only (`settings.yaml:331`, `engine/coding/strategies/probe_scripts.py:34-40 enabled()`), while `harness: full` → the nudge never fired in these runs; probes are "progress".
4. **Incomplete / misread requirements (causes 1, 4).** `engine/agents/modes/requirements.py:51 SHORT_REQUEST_WORDS = 60` → a ≤60-word prompt is split by *lines*, so 01's and 13's checklists are fragments ("1. Le fatture a volte hanno un centesimo in meno. 2. Esempio: imponibile 10,25 € con IVA al 22% deve dare 3. IVA 2,26 €…", "5. The tests must 6. pass on the current code"). The recitation repeats only the first 4 open requirements (`engine/agents/loop/recitation.py:30 MAX_ITEMS = 4`, `:62`): in 04 requirement 5 (receipt line) and 7-12 were never recited and 5 was never implemented; in 06 "remove the duplicated methods" is implicit and no requirement captures it. The end-of-turn requirement judgement (`requirements.py` docstring, `coordinator.review_coding_turn`) never ran because the turns never ended.
5. **Verification gives false confidence (cause 1).** Impact runs can only run visible tests: 03 got "[Automatic tests after your edits] … All the tests that were run pass" after the wrong fix; 06 got 7× "ALL PASSED". The model's own reproductions live outside the project (01: `outputs/test_rounding_issue.py` — the generic system prompt says "to save elsewhere create the file in outputs/"; 03: four files in `data/workspace/<chat>/`) so neither impact nor red/green (`redgreen.py`) sees them; the "[Acceptance tests first]" note does not say *where* (project `tests/`). `session.py:460-469 _classify`: a test written in this turn that fails = "regression" → 04 saw "[regression] 7 test(s) fail" for its own acceptance tests *before* implementing, then weakened its tests to match its code.
6. **Safe mode accepted a partial patch (cause 2/5 in 11).** `engine/coding/strategies/agentless.py:298-305 select()` accepts `failures <= baseline_failures` + repro passed; the note (`:580-590 _why`) said "[Safe mode: a validated fix was applied] … keeps the related tests at 1 failing" while the user-named failing test still failed (Æ/ø/ß/Œ). In 12 all 4 samples were syntactically invalid (static check) → fallback with nothing.
7. **Claim check / trace retention (v1 07 FALSE DONE).** With no visible node tests, verification had "0 test results" and the claim "done" was accepted (`coordinator.claims_state`); `agent.trace: errors` (`settings.yaml:264`) kept no trace of that turn (nothing was flagged as a problem), so the only recorded false-done is unexplainable from data.
8. **Parse errors.** `model_call.py:47-100` recovers by re-asking (up to 2 extra generations per event); 8 events ≈ 3-6 min of budget; the family is known (`tool_call_repair.py` already parses Qwen3-Coder XML from text).
9. **Reviewer budget.** 8 steps (`levels.py:38`) spent largely on failing `run_tests` targets; no finding reached the model in 02/10.

## (B) Ranked fixes (expected effect on the v2 pass rate, baseline 5/13 = 38 %; v1 7/8)

1. **Project-root discipline for coding turns** — refuse (not ask) writes outside open project + chat workspace unless the call carries an explicit `outside_project_reason`; `python_session`/`run_python`/`list_directory` resolve from `context.code_root` and put the project root on `sys.path`; system prompt: "Open project" line first, "Working folder" after and marked "not the project"; harness notes use project-relative paths (`reproduction.suggest_path` scratch mode too). Effort: S-M (3 files + prompt). Verify: rerun v2/02, v2/11, v1/06 and assert `changes.diff` non-empty and `invalid` absent. Expected flips: **02 (certain — the fix was right), 11 (needs fix 4 too), v1/06 likely → +1 to +2 tasks.** Part done in 2be66d2f (guard); (a)-(c) above still open.
2. **Termination and budget awareness** — turn on `wrap_up_note` for coding turns with a request budget (and at 3 steps left); add a "done-with-tool-call" rule: ≥2 consecutive steps whose text contains completion markers (Summary/Complete/All requirements met) and whose only tool calls are non-mutating (`run_tests`/`update_working_memory`/read-only shell) → drop the calls, treat the text as final so the turn-end gates run; count a `run_tests` with no file change since the previous run as *no progress* (`progress.py`), and after 3 such reruns force the final answer. Effort: S. Verify: 01 and 06 traces must reach `turn_end_gate`/requirements check within budget (01 would have had 670 s, 06 860 s for fix rounds). Flips: 01 probable (requirements/claim check would question `line_net`), 06 possible (only if the requirement judgement flags the duplicated methods) → **+1 (+1 uncertain)**; all other tasks get their fix rounds back.
3. **Probe cap in the full harness** — `probe_nudge: on` (not lean-only), and after 3 probes without an edit refuse `run_python`/`python_session` print-only scripts with the nudge text until an edit or `run_tests` happens; probes do not count as progress. Effort: S. Verify: waste_report `debug_script` share < 10 %; rerun 12, 03, 11. Flips: **12 probable** (cause known at 345 s), 03/11 time-recovered → **+1 (+1 uncertain)**.
4. **Safe mode for failing_test requests** — the user-named failing test is the acceptance criterion: a patch that leaves it failing is "partial", the note must say so ("still fails on: …assert…") and keep the fix-round hint; also reject samples failing static checks earlier and resample once. Effort: S. Verify: 11 (the model found the manual-mapping approach at 572 s) → **+1 probable**.
5. **Requirements extraction quality** — model-based extraction for any coding prompt with >1 line or bullets (drop the 60-word line split); recite *all* open requirements (or rotate them) instead of `MAX_ITEMS = 4`; add deterministic kinds "keep type X" (Decimal), "only when <condition>" and "every bullet = requirement"; use the Intent Contract examples as red/green inputs where numbers exist. Effort: M. Verify: 04 ends with requirement 5 flagged unmet and fixed in a round; 01's checklist contains "Decimal in line_net and line_vat". Flips: 04 partial (grace-day semantics remain model-bound), 01 together with fix 2.
6. **Verification semantics** — new tests failing before any source edit = "acceptance pending" (non-blocking, not "regression"); `ineffective_test` not blocking for negative-case tests (assertions only `not in`/`raises`) or when the same test is listed as a *requirement's* negative case (05 burned 2 fix rounds, ~600 s); the acceptance-first note names the project tests folder and forbids `outputs/`/workspace for project tests so red/green and impact see them. Effort: S-M. No direct flips; saves 1-2 fix rounds per task and makes partial fixes (01, 03) detectable by red/green.
7. **Parse-error mitigation for Qwen3-Coder** — when `tool_reliability` shows ≥2 backend parse errors in a turn, switch that turn to text-tool mode immediately instead of retrying natively each time. Effort: S. Saves 3-6 min on affected turns (03).
8. **Reviewer effectiveness** — give the reviewer the project root, the exact test command and the turn's diff path; failed `run_tests` on bad targets should not consume steps; skip review when <25 % budget left. Effort: S.
9. **Bench hygiene** — `trace=always` for every suite in bench turns (v1 lost 07's false-done trace); record `stop_reason`; mark ReadTimeout rows `check_not_run`; scale `time_budget_s` by measured tokens/s (hardware-agnostic) or document that the 8 GB GPU halves the step count; clean stray files from the hidden-check folder.
10. **Model residency** — 29-31 % of qwen3-coder:30b on the GPU is the single largest time sink (prefill of 10-35k-token prompts, 45-90 s compactions). Either a smaller fully-resident model for the loop with the 30B as reviewer/critic, or `num_ctx` trimmed (fixed prompt ≈ 10-12k tokens incl. an 8k system prompt). Expected: 2-3× more steps per budget; indirect effect on every timeout.

Realistic projection after fixes 1-4 (+ bench rerun of the 8 failed tasks): v2 7-9/13 (54-69 %). 03, 04, 13 stay model-bound (wrong root cause, spec arithmetic, test arithmetic) unless an Arena/critic or a stronger model is used.

## (C) Verification gaps — where CarlEgid said OK and the hidden tests disagreed

1. v1/07_js_fix @ full-v1-20261007: `claimed_done=true`, `false_done=true`; no visible tests → "0 test results" counted as verified; no trace kept (`trace: errors`).
2. v2/03: "[Automatic tests after your edits] 1 run(s), 2 test result(s). All the tests that were run pass." after the wrong fix (visible tests don't exercise two orders; the model's reproduction scripts lived in `data/workspace/<chat>/`).
3. v2/06: 7× "Tests (pytest): ALL PASSED - 2 passed" and six model self-declarations "All requirements met"; the structural requirement was never checked (turn never ended → no requirement judgement).
4. v2/01: "probes: 0 probed, 0 findings", impact run green; `line_net` untouched and untested (own tests in `outputs/`).
5. v2/11: "[Safe mode: a validated fix was applied] … keeps the related tests at 1 failing (3 passing)" — the named failing test still failed.
6. v2/05 (passed): "ineffective_test" on `test_format_events_no_tags` (a legitimate negative case) → 2 fix rounds, model concluded "false positive from the verification system" and dismissed it.
7. v2/04: "[regression] 7 test(s) fail" for the model's own brand-new acceptance tests before implementation (`session.py:466-467`), pushing it to rewrite expectations to its implementation.
8. v2/02 reviewer: reviewed the *fixture* repo's `git_diff` (the wrong tree the model had edited), 4/5 `run_tests` failed, step limit — no finding.
9. v2/13: verification correctly reported 1 blocking finding; the mutation check never ran because the tests were never green — mechanism fine, model failed.

## (D) Owner decisions

1. Write scope in coding turns: hard refusal outside project+workspace (recommended) vs. today's permission prompt (void in the bench, confusing for users).
2. Enable `wrap_up_note` for coding turns with a time budget, and accept the "done-with-tool-call" forced finish (risk: cutting a turn that was about to edit).
3. `probe_nudge: on` in the full harness and a hard probe cap (3) — trade-off: fewer exploratory scripts for genuine investigations.
4. Safe-mode acceptance for failing_test requests: require the named test to pass (fewer "validated" notes, more fallbacks to the loop).
5. Requirements extraction: always model-based for multi-line coding prompts (+1 model call ≈ 10-20 s per turn) and recite all open items.
6. Verification semantics: "acceptance pending" instead of "regression" for new tests before implementation; `ineffective_test` demoted to non-blocking for negative cases.
7. Bench policy: `trace=always` in bench turns; rerun the 8 failed v2 tasks as the A/B for fixes 1-4 (same commit, same model) before touching anything else; decide whether budgets scale with measured tokens/s.
8. Model/hardware: keep qwen3-coder:30b at 30 % GPU residency (current) or move the loop to a fully-resident smaller model and keep the 30B as reviewer/critic — the dominant lever on the number of steps per budget.
