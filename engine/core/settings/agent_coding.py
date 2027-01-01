"""
Settings of the coding review round of 2026-10-12 (docs/CODING_REVIEW_2026-10-12.md, TODO I209): edit-time lint,
self-review, write scope, near-match edits, turn termination, requirements, speed switches. A base class of
AgentSettings (agent.py), so they are read as `settings.agent.<name>` like every other agent setting.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CodingReviewSettings:
    # Coding/plan turns: the decisions and their reasons of the folded part kept by rules after the summary and in the
    # mid-turn task state (engine/agents/virtual_context/decisions.py); False = exactly the old behaviour
    compaction_decisions: bool = True
    # Lint right after every write (engine/coding/analysis/edit_lint.py): project = the critical diagnostics plus the
    # project's own linter (ruff.toml / [tool.ruff] / an eslint configuration) on the lines written in the turn, with the
    # problems listed in the tool result | critical = the critical diagnostics alone (the result text exactly as before)
    edit_lint: str = "project"
    # The project's formatter (engine/coding/assist/auto_format.py) on the turn's lines right after each write, also in
    # lean turns, so the model sees formatted diffs and real line numbers; false = at the end of the turn only
    format_on_edit: bool = True
    # New language-server errors right after each write (engine/coding/analysis/edit_lsp.py): VS Code's own diagnostics
    # (turns from its panel) or an already running language server's | warnings = errors and warnings | off = as before
    edit_lsp_diagnostics: str = "auto"
    # mypy / pyright in the batch-end static checks when the project configures them (engine/coding/verification/
    # type_checks.py), from this verification level: standard (default) | thorough (as before) | off
    type_checks: str = "standard"
    # python_session runs in the open project (current folder, the project first on sys.path, like run_python) and keeps
    # the chat's outputs/ for its files (engine/tools/code/python_session.py); False = the chat's working folder as before
    python_session_in_project: bool = True
    # Coding turns with an open project (engine/security/permissions/write_scope.py): project = writes, edits, patches
    # and files created by commands OUTSIDE the project and the chat's working folder are refused without a dialog;
    # ask = today's permission dialog. CarlEgid's own repository and data folder are refused in both modes
    write_scope: str = "project"
    # auto decides from what was MEASURED for the model on this machine when enough exists (engine/llm/catalogue/
    # model_card.py loop_fit): tool-call reliability below run_model_min_reliability or search/replace edits failing at
    # least half the time = safe mode, measured fine = the loop whatever the size; size class "small" only when nothing
    # is measured. False = the size class alone, as before
    agentless_measured: bool = True
    # Safe mode on a failing-test request: the test named by the user is the acceptance criterion. False = a patch
    # that leaves it failing is still applied, labelled PARTIAL (what still fails, fix hint); true = such a patch is
    # rejected and the agent loop starts from the localization
    agentless_require_named_test: bool = False
    # agentless_require_proof (agentless_checks.py; docs/research/2026-12-24-coding-failure-analysis.md): the safe mode
    # samples patches only when a test fails now (its reproduction test kept, a test named in the request or a related
    # test failing), and applies one only when such a test passes on it; otherwise nothing is changed and a short note
    # says so. Dev runs 2026-12-23/24: 5 of 5 applied patches (v2/02) had no such test, all wrong, all FALSE DONE,
    # 74-150 s each. False = as before ("validated" = breaks no passing test)
    agentless_require_proof: bool = True
    # One plan per coding turn (engine/agents/loop/one_plan.py): when the initial analysis runs, its call also lists
    # the requirements (and the Intent Contract lines) in the same answer, so the requirements side question is not
    # asked, and the PLAN step of the coding method no longer asks for an update_working_memory plan (the analysis is
    # the plan; the tool stays available). False = the three plans as before, every prompt and call byte-identical
    one_plan_per_turn: bool = False
    # Learning from the user's own edits (engine/coding/knowledge/user_edit_learning.py): at the start of a coding turn
    # the lines CarlEgid wrote in its last turns are compared with the files on disk; rewritten lines give a one-line
    # note and, after the turn, one side call that turns the style delta into a Decisions knowledge proposal; an undone
    # change named again gives an Incidents proposal. Confirm-only. False = nothing stored, every turn as before
    learn_from_user_edits: bool = False
    # GRK-02 tour of a change (engine/agents/review/tour.py): the delivery report of a turn that changed files also
    # groups its diff by dependency (imports, calls) or by kind and folder, each group with its hunks, its diff, the
    # tests covering it and its checks, with the base and head commit; a newer delivery of the same chat marks the
    # earlier tour superseded. No model call. False = the report exactly as before, nothing of it runs
    delivery_tour: bool = False
    # edit_file / multi_edit result (engine/tools/files/edit.py edit_excerpt): unchanged lines shown AFTER each changed
    # region of the numbered excerpt (the lines before are at most 5, never more than this). 8 = the excerpt as always
    edit_result_context_lines: int = 8
    # A general (not coder-tuned) small instruct model may serve as the apply model (coder models are still preferred;
    # owner decision 14a: on, nothing is downloaded)
    apply_model_general: bool = True
    # Near-match apply of edit_file / multi_edit (engine/tools/files/edit.py): an old_text remembered slightly wrong is
    # applied to the one block of the file it almost matches (apply_patch's margin rule), the result shows the replaced
    # original lines: off | auto (models of size class small / medium) | on
    edit_near_match: str = "auto"
    # How edit_file / multi_edit / apply_patch place their text (engine/tools/files/edit_match.py): exact = only an
    # exact, unique match (or replace_all; a patch's @@ line breaks a tie) is applied, a miss is an error showing the
    # occurrences or the closest region to copy, a file not read in the chat cannot be edited, a "... existing code
    # ..." sketch (write_file, replace_symbol) is refused; only leading / trailing spaces wrong = applied to the one
    # block it can be, re-indented and said (engine/tools/files/edit_indent.py); tolerant = as before: line-edge whitespace tolerated, fuzz
    # and near-match apply (edit_near_match), the apply model on a miss or a sketch, an exact unique old_text accepted
    # without a read
    edit_matching: str = "exact"
    # Text SEARCH/REPLACE edit blocks written in the answer (```edit path,     # recognised as edit_file / multi_edit calls (engine/agents/loop/edit_blocks.py): off | auto (size class small, or
    # measured edit_file failures >= 50%) | on; when on for a model its sticky edit note shows the form
    text_edit_blocks: str = "auto"
    # think(thought) scratchpad tool of coding turns (engine/tools/orchestration/turn_control.py): off | auto (models
    # without the thinking capability, size class small / medium, not lean) | on
    think_tool: str = "auto"
    # Delegated coder (delegate_task(agent='coder'), the Arena and team runs): its prompt carries the coding method,
    # the project notes (CarlEgid.md / AGENTS.md / CLAUDE.md, the knowledge digest), the repo map and the small-model
    # examples like a coding turn of the main loop (engine/agents/specialists/coder_context.py); False = the role
    # prompt and the workspace only, as before
    coder_project_context: bool = True
    # RT-7 (engine/agents/specialists/agent_prefix.py): an agent's prompt opens the same way on every run of it in a chat
    # (its tools in the order of its previous run there, the coder's repo map ranked for the task moved from the
    # instructions to the run's note), so a backend that still holds that prefix reads only the new part.
    # False = the instructions and tools exactly as before
    stable_agent_prefix: bool = False
    # Self-review note at the end of coding turns that changed files (engine/coding/assist/self_review.py): the turn's diff
    # and a short quality checklist, one extra model round at most. auto = verification standard or thorough and more
    # than self_review_min_lines changed lines (never in lean or fast turns) | on = every turn that changed files | off
    self_review: str = "auto"
    self_review_min_lines: int = 30
    # Changed files the request does not name, the localization did not pick and the changed code does not call
    # (engine/coding/assist/scope_check.py): one information note at turn end and a row of the verification card
    unrelated_hunks_note: bool = True
    # Refactor coding turns the bug / feature test misses (renames, module splits, migrations, speed-ups: REFACTOR_REQUEST
    # in engine/coding/verification/acceptance.py) get the localization too, deterministic only: no model side question,
    # no spec inference (engine/coding/analysis/localization/turn.py; CA-10). False = those turns as before (off until
    # the v2 pass-rate / time A/B)
    localization_refactor: bool = False
    # localized_code (engine/coding/analysis/localization/shown_code.py): the code of the localized places shown with the
    # localization note, whole files while they fit in 6,000 characters. off = the model opens them itself
    localized_code: str = "off"
    # ... and when less than this share of the turn's time budget is left (engine/agents/strategy/strategy_budget/:
    # the request's time_budget_s, else adaptive_strategies_budget_s); 0 = the time left never skips it
    review_min_budget_share: float = 0.25
    # run_tests calls of the reviewer on a target that does not exist: answered with the project's test files instead
    # of running, and not counted as review steps, this many times per review (0 = run and counted, as before)
    review_target_corrections: int = 2
    # At "standard" too, when the turn added or changed tests and they pass: a cheap sample (6 mutants, 60 s at most);
    # the survivors are told to the model once (never blocking) and shown in the verification card
    mutation_on_new_tests: bool = True
    # ... the size of that sample (F111b): mutants at most and seconds at most (6 / 60 = the sample as before; the
    # wider arm of the A/B is 20 / 240, the thorough run's size)
    mutation_standard_mutants: int = 6
    mutation_standard_max_s: float = 60.0
    # ... for the models of size class small (engine/coding/verification/small_turn.py): off | auto (only when the
    # request asks about the tests' quality: mutants, "do the tests catch") | on (as for the other models). Coding-turn
    # overhead bench 2026-12-13: 4.5 s of a 9B turn's end on a 3-file project, up to 60 s and one more step on a real one
    mutation_small_models: str = "auto"
    # Extras beyond the base tool set of the mode (tool_selector.extras_mode; the request's tool_extras overrides it):
    # full = keyword + semantic extras, as before | core = the base set alone, the rest through find_tools (I217 M0 e)
    tool_extras: str = "full"
    # Best-of-N's budget (agent.best_of_n): full = each extra attempt has the Arena's own budget (as before) | split =
    # the N attempts share ONE attempt's budget, steps/N and time/N each, the turn itself included
    # (engine/agents/strategy/best_of_n.py split_plan; F113b A/B, off until measured)
    best_of_n_budget: str = "full"
    # Test-integrity guard (engine/coding/verification/integrity_guard.py): pre-existing tests the turn removed, skipped,
    # emptied or asserted less, expected values changed with the code under test, backup / duplicate test files block
    # the end of the turn once (informational when the request asks to change the tests); False = not checked
    test_integrity_guard: bool = True
    # Probe cap (same module): after this many print-only scripts with no edit or test run in between, the next one is
    # not run (its result says why) until an edit or a run_tests happens; a probe never counts as progress. 0 = no cap
    probe_cap: int = 3
    # Drafts count as probes (same module): a script that defines a function / class named after one the request names
    # (moving_median_heap for "moving_median") is the change written outside the file (night trial 2026-12-20, v2/16:
    # eight drafts, ~290 s, no edit). off | auto (small models) | on
    probe_drafts: str = "auto"
    # Conventions detected on sample files (engine/coding/knowledge/conventions_digest.py): a compact block in the
    # project notes of coding turns when neither CarlEgid.md nor the knowledge file documents conventions (stable
    # prompt, cached per project); False = the notes exactly as before
    conventions_digest: bool = True
    # The reviewer may report a `maintainability` category (duplicated logic, dead code, naming inconsistent with the
    # surrounding file, comment noise): severity low, never blocking, shown in the card, sent to a fix round only when
    # the project's "Review guidelines" mention maintainability. False = correctness only (such findings are dropped)
    review_maintainability: bool = True
    # wrap_up_note_budgeted: a turn whose caller gave it a time budget (request.time_budget_s: the coding benchmark,
    # an automation) gets the wrap-up notes even with wrap_up_note off: one when 20% of the time is left, one at the
    # last 3 steps of the step limit. Turns without such a budget are unchanged (byte-identical)
    wrap_up_note_budgeted: bool = True
    # finish_on_repeated_summary: a step announcing the end of the work (Summary / Complete / all requirements met)
    # whose only tool calls cannot change the project (run_tests, memory/todo updates, read-only tools and commands),
    # twice in a row: the calls are dropped and the text is the final answer, so the end-of-turn gates run
    # (engine/agents/loop/finish_rules.py). Coding turns only; a step with an edit is never cut. False = as before
    finish_on_repeated_summary: bool = True
    # test_rerun_no_progress: a run_tests (or the same test shell command) with no file change and no other command
    # since the previous test run is NOT progress (it counts towards no_progress_limit); the third such re-run of a
    # turn adds one note ("finish or change something"). False = every new successful call is progress, as before
    test_rerun_no_progress: bool = True
    # impasse_rule (R20.13 / I212): a work turn records its failed commands, red test runs and
    # rejected / undone edits; the same attempt failing the same way three times is an impasse: one step note asks for
    # a different approach or a question to the user (ask_user), and the same attempt failing again after it ends the
    # turn with a question (engine/agents/strategy/impasse.py, engine/agents/loop/impasse_hooks.py). Acts only on an
    # impasse: otherwise prompts are byte-identical. False = not even imported, as before
    impasse_rule: bool = False
    # finish_when_green (2026-10-25, P2-10): the stall warning of a coding turn whose files changed and whose last test
    # run passed asks for the final answer (one note) instead of a strategy reset (finish_rules.done_when_green).
    # False = as before
    finish_when_green: bool = False
    # agentless_fix_only: the safe mode never runs on a request to write tests or refactor that asks for no fix
    # (engine/coding/strategies/agentless.py not_a_fix; 189 s on a write-tests task). False = as before
    agentless_fix_only: bool = True
    # same_pattern_sweep: an expression the turn's diff removed and still present elsewhere in the project gets one
    # note at the end of the turn (engine/coding/analysis/ripple/same_pattern.py; one step, only when it fires)
    same_pattern_sweep: bool = True
    # check_stated_dates: a weekday a coding step states against the calendar gets the true one in the next request,
    # once a turn, no extra call (engine/agents/loop/date_check.py note_reasoning). False = as before
    check_stated_dates: bool = True
    # repro_finish_gate: a bug fix whose reproduction test never failed before it, or still fails, gets one note asking
    # for red then green (engine/coding/analysis/reproduction.py end_note). Off: its cost in budget is not measured
    repro_finish_gate: bool = False
    # finish_diff_note: a coding turn that edited something reads its own diff (at most about 300 tokens) in one note
    # before the end (engine/agents/loop/finish_notes.py). Off: one more model step on every such turn
    finish_diff_note: bool = False
    # edit_keep_rejected: an edit the syntax guard refuses stays on the server and edit_file(fix_rejected, start_line,
    # end_line) patches it by line (engine/tools/files/rejected_edit.py). Off = the model writes it again
    edit_keep_rejected: bool = False
    # test_rerun_cache: run_tests with the same command and target, when no file under the project changed since the
    # last run (sizes and modification times), serves the last result with one line "(unchanged since the last run)"
    # instead of running the tests again (engine/tools/code/test_rerun_cache.py); the cache lasts one turn
    test_rerun_cache: bool = True
    # warm_test_runner: a `python -m pytest` run (run_tests, the verification session's test commands) is answered by a
    # warm server per project and interpreter that keeps pytest and its plugins imported and forks a fresh child per run
    # (engine/sandbox/core/warm_tests.py, helpers/pytest_warm.py), under the same sandbox; it is restarted when the
    # installed packages or a conftest/pytest config change, and anything it cannot answer exactly runs cold.
    # False = every test run starts a new interpreter as before
    warm_test_runner: bool = True
    # text_tools_after_parse_errors: after this many backend tool-call parse errors in one turn (Ollama cannot read
    # the model's call markup: "XML syntax error ... element <function> closed by </parameter>" with Qwen3-Coder) the
    # rest of the turn runs without native tool definitions: the tools are described in a step note and the calls are
    # read from the text (engine/agents/loop/tool_call_repair.py). 0 = every parse error is retried natively, as before
    text_tools_after_parse_errors: int = 2
    # requirements_model_extraction: the requirements checklist of a multi-line or bulleted coding request is listed
    # by the resident model (one side question) whatever its length, the deterministic line split staying the
    # fallback (engine/agents/modes/requirements.py). False = the model only for requests over 60 words, as before
    requirements_model_extraction: bool = True
    # evidence_ledger: an edit adding calls to a library the model may not know (not used elsewhere in the project,
    # installed after its training cutoff, installed version off the lockfile, not installed) gets claims with the
    # version read offline (engine/coding/knowledge/versions.py), the sources for THAT version and a request to run a
    # check; lookup_api / read_file / fetch_webpage / the API card attach sources, type checks / targeted runs / tests
    # confirm or contradict; one note at the final answer while claims stay uncertain; confirmed facts cached per
    # (package, version, environment). Replaces the knowledge-cutoff note. False = prompts exactly as before
    evidence_ledger: bool = False
    # task_ledger: a structured task state per chat (engine/coding/turn/task_ledger.py): requirements and invariants,
    # open assumptions, decisions with the alternatives discarded, evidence, debugging hypotheses / experiments,
    # residual work and the plan grouped by system boundary; kept in the working memory and the durable task state,
    # carried whole through compactions, fresh restarts and crash resumes. False = nothing changes (byte-identical)
    task_ledger: bool = False
    # debug_experiment_gate: the debugging loop symptom -> hypotheses -> prediction -> experiment -> result ->
    # decision (engine/agents/modes/debug_experiments.py): note = a fix that edits a second subsystem while two
    # hypotheses are still open and no experiment told them apart gets one note (never a block). off = as before
    debug_experiment_gate: str = "off"
    # (these three can also be set by a single coding turn, the chat request's own fields: TURN_SWITCHES below)
    # investigation: /investigate <goal> opens a per-chat notebook (engine/agents/modes/investigation.py): nothing
    # happens until the owner types it, and a chat without one is byte-identical. Not measured yet; false = no tool,
    # no note, the command is plain text.
    # blueprints: a coding task of several needs gets a blueprint in the project (.carlegid/blueprints, engine/coding/
    # blueprint/): needs with scenarios and measures, steps with their files and order, proofs run to settle each
    # need, a deterministic audit before the work. The library and its command line work on their own; the
    # agent's use is off until the paired benchmark measures it (phase C). False = turns exactly as before
    blueprints: bool = False
    investigation: bool = True
    investigation_suggest: bool = True      # a turn that hit a wall suggests the mode, once per chat
    investigation_note_chars: int = 1400    # the notebook's summary in the turn note
    # coding_lean_tools: the base tools of a coding turn are the lean set plus find_tools (explore too in a project of
    # 30+ source files); the rest of CODING_TOOLS is not sent but stays callable by name and through find_tools
    # (engine/agents/tool_choice/tool_selector/coding_base.py). False = CODING_TOOLS as before. Off: the audit of
    # 2026-10-31 models -21% generation, but whether it costs tasks is the paired benchmark's question
    coding_lean_tools: bool = False
    # coding_lean_tools_small: that lean base for the models of size class small (model_profile: <= assist_small_max_b)
    # even with coding_lean_tools off (plan 2026-12-13 G1.11: 18 of 27 base tools never used, ~5k tokens of schemas)
    coding_lean_tools_small: bool = True
    # Small models in the coding loop (docs/plans/PLAN_CODING_BEAT_OPENHANDS.md, Group 1): off | auto (size class small,
    # model_profile.on_for_size) | on.
    # coding_direct_start: no model call before step 1: the requirements from the deterministic split, no no-tool
    # analysis call (step 1 thinks and plans), the deterministic localization (no model picks, no spec inference).
    # Bench 2026-12-12: 25-30 s of a 240 s budget. off = those calls as before
    coding_direct_start: str = "auto"
    # coding_final_gate: the deterministic end gate (engine/coding/verification/final_gate.py) in place of the model
    # checks (self-review, independent review, unrelated-hunks note, the requirements and ripple judges, a fix round for
    # ripple items that are not required: they stay on the card; engine/coding/verification/small_turn.py; the claim
    # rewrite stays): it sends the model back, at
    # most coding_final_gate_rounds times, on a project command failing after the last edit, changed files outside
    # the request ("revert or justify"), old names left after a rename, paths the request protects; it never reverts
    coding_final_gate: str = "auto"
    coding_final_gate_rounds: int = 2
    # requirements_met_needs_evidence: the requirements judge's "MET" stands only on something run or checked (the final
    # code exercised after the last change with nothing failing, or the request's deterministic checks of that
    # requirement passed: engine/coding/verification/request_checks.py); otherwise the requirement stays unchecked
    # (bench 2026-12-12, task 10: "met" with invented evidence after a failing script). False = the judge's word as before
    requirements_met_needs_evidence: bool = True
    # property_checks (LAB-3, engine/coding/verification/properties/): the requirements of a coding turn that only running
    # code can show ("every returned date is UTC", "sorted by date", "never raises on empty input", "under 50 ms for
    # 10,000 items") run as property checks in the sandbox against the changed Python functions at the end-of-turn
    # check; a failure goes back to the model, a check not run is "not checked". A turn with no such requirement pays
    # a substring scan of the request (microseconds). property_checks_max_s: the time box of one run
    property_checks: bool = True
    property_checks_max_s: float = 30.0
    # coding_thinking_budget: a step whose thinking passes coding_thinking_budget_tokens is stopped and asked again
    # with thinking off (bench v2/12: one 81 s step of 2,571 thinking tokens renamed a project function and broke it)
    coding_thinking_budget: str = "auto"
    coding_thinking_budget_tokens: int = 800
    # think_budget_carry (engine/agents/loop/think_carry.py; docs/research/2026-12-24-coding-failure-analysis.md): a step
    # stopped by that budget is asked again with the end of its reasoning as a note (kept in the request, so the prefix
    # stays an extension), and after think_budget_carry_stops stops in a turn its later steps do not think. Dev runs
    # 2026-12-23/24: 20 stops threw away 663 s of reasoning (19-118 s each); 11 of the 20 retries re-read a file the
    # turn had already read. off (until a GPU run) | auto (small models) | on
    think_budget_carry: str = "off"
    think_budget_carry_chars: int = 1600      # the end of the reasoning carried (about 400 tokens)
    think_budget_carry_stops: int = 2         # stops in a turn after which its steps think no more
    # cut_call_note (engine/agents/loop/cut_call.py; same analysis): an answer stopped at the output limit whose tokens
    # went into a tool call the model server kept back (Ollama returns no partial call) gets a note that names the
    # limit and asks for the call again in pieces of about half of it, instead of the generic "stopped mid-sentence"
    # (dev runs: 14 such cuts, 1,204 s, 13 in failed tasks). off (until a GPU run) | auto (small models) | on
    cut_call_note: str = "off"
    # cut_write_resume (engine/agents/loop/cut_write.py; same analysis): the first part of a write_file cut at the output
    # limit is kept in memory and the model goes on from its end with edit_file. cut_call_note is not enough: it only
    # asks for the same text again in pieces, so what was written is paid for twice, with less time left. Ollama gives
    # that text only with its log-probabilities, asked for in every step that has an output limit: their cost is not
    # measured yet. off (until a GPU run) | auto (small models) | on
    cut_write_resume: str = "off"
    # step_output_cap (engine/agents/loop/step_output_cap.py): with the caller's real time budget (bench, automation), one
    # step writes at most step_output_time_share of the time left at the turn's measured speed (num_predict); Ollama
    # does not stream a tool call's body, and night trial v2/18 lost 260 s to one 7,833-token step. off | auto (small
    # models) | on
    step_output_cap: str = "auto"
    step_output_time_share: float = 0.6
    # step_output_ceiling (engine/agents/loop/endless_call.py): with or without a deadline, a step of a local model that
    # may call a tool writes at most this many tokens (twice when it thinks). Trial 2026-12-31: a call still being
    # written after 12,506 tokens and 9 minutes; the longest finished answer of 6,055 had 9,579. 0 = no limit
    step_output_ceiling: int = 10_240
    # acceptance_minimal (engine/coding/verification/acceptance.py): the acceptance-tests-first note asks for ONE short
    # test of the main behaviour instead of every case of every requirement (night trial 2026-12-20: ~480 s of a 9B's
    # generation went to its own test files). off (default until a GPU trial measures it) | auto (small models) | on
    acceptance_minimal: str = "off"
    # kept_behaviour_check (engine/coding/assist/probes/kept_behaviour.py): when the request keeps the results (a
    # speed-up or a refactor "without changing the results"), the end-of-turn probes also feed records built from the
    # keys the code reads, with colliding fields, the changed classes are compared with their version before the turn
    # (class_probe.py: v2/06, 4 recorded turns), and a behaviour change old -> new blocks the final answer like a crash
    # (night trial v2/15: a dedup rewrite that doubled pairs was delivered as done). off (until a GPU trial) | auto | on
    kept_behaviour_check: str = "off"
    # near_variant_checks (engine/coding/assist/probes/near_variants/): at the end of a coding turn the changed Python
    # functions run on close neighbours of the examples of the request and of the tests (other letters of the same
    # Unicode class, n-1 / n+1, one more item, other month ends), before and after the turn; what stands out is told to
    # the model once, as facts. No model call. property_checks and kept_behaviour_check are not enough: the first needs a
    # property stated in words, the second a request that keeps the results, and neither compares a neighbour with the
    # example, so a fix for the visible example only passes both (dev nights 2026-12-23/24: 5 of 48 failures, "visible
    # tests green, hidden test fails"). off (until a GPU trial) | auto (small models) | on
    near_variant_checks: str = "off"
    # candidate_fixes (engine/coding/strategies/candidate_fixes.py, TODO CODE-NBEST): at a bug turn's first failing
    # reproduction, when the time left fits at least two, 2-4 diverse candidate fixes of the localized code, each run in
    # an isolated copy against the reproduction and the related tests; the passing one with the smallest diff is applied
    # through the loop's edit_file. No model call when only one fits. off (until a GPU run) | auto (small models) | on.
    # candidate_fixes_max: candidates at most (2-4); candidate_fixes_time_share: of the seconds left; candidate_fixes_max_s:
    # the slice's ceiling (also the slice of a turn with no deadline)
    candidate_fixes: str = "off"
    candidate_fixes_max: int = 3
    candidate_fixes_time_share: float = 0.5
    candidate_fixes_max_s: float = 240.0
    # second_opinion (engine/coding/strategies/second_opinion.py, TODO CODE-SECOND): when the small model is stuck on a
    # coding turn (a strategy reset due, the probe cap reached, the verification failed twice) while a test fails, ONE
    # call of a larger installed model on the localized step (the failure, the localized code, the diff, the hypotheses)
    # for a diagnosis and an edit: a note, or with candidate_fixes on the edit checked in an isolated copy and applied
    # when it passes. No call when it does not fit the time left. off (until a GPU run) | auto (small models) | on.
    # second_opinion_model: "" = the escalation's ranking of the installed models (never pulled); second_opinion_
    # placement: cpu (num_gpu 0: the chat's model stays on the GPU) | gpu (may swap the chat's model out);
    # second_opinion_per_turn: at most, each on a new stuck signal; _time_share / _max_s: the call's slice of the time
    # left and its ceiling; _tokens: the answer at most
    second_opinion: str = "off"
    second_opinion_model: str = ""
    second_opinion_placement: str = "cpu"
    second_opinion_per_turn: int = 1
    second_opinion_time_share: float = 0.6
    second_opinion_max_s: float = 180.0
    second_opinion_tokens: int = 600
    # decode_diet (engine/coding/assist/decode_diet.py, CODE-SPEED; docs/research/2026-12-22-decode-diet.md): fewer
    # generated tokens on a coding turn, with no tool schema changed. The editing tip (edit_format.py) gets one sentence:
    # old_text holds only the lines that change plus one unique line next to them, new_text the same lines as they must
    # become, and no narration before a tool call; an edit_file / multi_edit that re-sent 8+ unchanged lines gets a
    # short note (at most twice a turn). Night trial ca0-new3arm-r1: 7,099 of 65,589 generated tokens (225 s) were edit
    # lines written twice. off (until a GPU run) | auto (small models) | on
    decode_diet: str = "off"
    # stable_prefix (engine/agents/loop/stable_prefix.py, CODE-SPEED; docs/research/2026-12-22-prefix-reuse.md): a
    # thinking step whose request does not end with a user message gets one short user note (kept as a step note), so
    # Ollama's qwen3.5 renderer, which draws think blocks on the assistant messages after the last user message only
    # when the request thinks, renders the history the same whatever the flag. Night trial ca0-new3arm-r1: 28 steps of
    # 141 read again 27,000 cached tokens (20 s), one more re-read the whole prompt after a reload (13 s).
    # off (until a GPU run) | auto (coding turns) | on (every turn)
    stable_prefix: str = "off"
    # prompt_diet (engine/coding/assist/prompt_diet.py, CODE-SPEED; docs/research/2026-12-22-prompt-diet.md): a coding
    # turn's prompt without what the model already has, cut when a text is first sent (never in a message already
    # sent: the cached prefix stays) and with no tool schema changed: the general method that CODING_MODE replaces
    # (its sandbox lines kept), the lines a note re-quotes from the tool result right above it, the project root in the
    # paths of the notes, the attempts the previous step back already listed, pytest's own frames and warnings in the
    # pre-fetched failure. Night trial ca0-new3arm-r1 replay: 338 of 13,866 prompt tokens per call (2.4%), 0.36 s of
    # prompt reading per task. off (until a GPU run) | auto (small models) | on
    prompt_diet: str = "off"
    # debug_stuck_handoff (engine/agents/modes/debug_mode/stuck_handoff.py; study 2026-12-22 item 7): while the debugging
    # protocol is in its HYPOTHESES / INSTRUMENT stages with no fix in, a step whose only lack of progress is a probe
    # that ran is not counted by the stuck counter (no "step back" in the middle of the investigation the protocol asks
    # for; night trial v2/03 CALL 11); the probe counter's nudge and cap, the repeated-call note and the persistent-error
    # trigger still decide, and 4 such steps per turn at most. off (until a GPU run) | auto (small models) | on
    debug_stuck_handoff: str = "off"
    # test_evidence (engine/coding/assist/test_evidence/, docs/research/2026-12-22-test-writing.md): a test-writing
    # request gets one note before step 1 - for "the tests must pass on the current code", what the named Python /
    # JavaScript code returns and raises on generated inputs (run in the sandbox, no model call), plus the runner, its
    # assertions, the import line and batches of 8 tests - and run_tests keeps node's expected / actual values.
    # off (until a GPU run) | auto (small models) | on; test_evidence_max_s caps the sandboxed run
    test_evidence: str = "off"
    test_evidence_max_s: float = 8.0
    # coding_lean_mode (plan 2026-12-13 G2.1; engine/agents/loop/lean_mode.py): a coding turn of the main agent on a
    # project shows the model three tools (terminal = the chat's persistent shell, editor = read_file / write_file /
    # edit_file / undo_changes, finish) under a short static method, with every deterministic guard kept (snapshot,
    # protected paths, syntax refusal, baseline / impact tests, the final gate, reversible deletes) and the stuck
    # watch. off (default until the paired A/B lean vs full vs OpenHands, eval/plans/ca0-lean3.yaml) | auto (size
    # class small) | on. Also a request field (the bench's lean arm)
    coding_lean_mode: str = "off"
    # coding_agent_offers: certain = a coding turn offers only the agents a name, a file or a trigger matches (no
    # topic, similarity, learned or autonomous offers, no embedding of the agents' descriptions); explicit = only the
    # agents the user names; all = as any turn
    coding_agent_offers: str = "certain"
    # flaky_rerun_skip_deterministic: a failure that cannot be flaky (ImportError, SyntaxError, a module that does not
    # load) is not re-run alone to check flakiness (bench 2026-12-12: 3.3 s each). False = as before
    flaky_rerun_skip_deterministic: bool = True
    # coding_keyword_guard: in a coding turn the tool keywords ignore quoted code, paths and identifiers
    # (test_due_on_sunday adds no calendar tool) and add at most 2 tools; the ones cut stay callable by name
    coding_keyword_guard: bool = True
    # coding_embed_wait_cap: a coding turn waits at most 1.5 s for its request's embedding; after it the turn goes on
    # with the text searches while the embedding model finishes loading for the next turns. 154 recorded turns waited
    # 9.7 s on average (20 s, then no embedding at all, in 26) for one to three extra tools, mostly unrelated to code.
    # False = as long as it takes, as before (off until a GPU run)
    coding_embed_wait_cap: bool = False
    # coding_no_personal_context: a coding turn carries no memory index, no space section, a one-line date, only the
    # memories at least context_budget.HIGH_SIMILARITY similar to the request (feedback memories always: they say how
    # to work), no agents note for a mere text similarity and no unsolicited to-do reminder (only when asked). False =
    # the personal context as before (41% of the system prompt in the audit's trace)
    coding_no_personal_context: bool = True
    # coding_short_method: LEAN_CODING_MODE and the answer rules replace the general method, CODING_MODE and the memory
    # guide in the full profile too, under a coding identity. False = as before. Off: the short method has not won its
    # A/B yet (harness_profile.py: the question of the benchmark), and it drops the rules on delegation and todos
    coding_short_method: bool = False
    # coding_single_plan: the initial analysis is the plan of a coding turn: the method no longer asks for an
    # update_working_memory plan and the tool is not sent (still callable by name), also in the turns too short for an
    # analysis, so the prefix stays the same across a chat. False = as before
    coding_single_plan: bool = True
    # coding_trust_failing_test: a failing test shown by the pre-fetch is the reproduction (no reproduction-test,
    # acceptance or REPRODUCE orders, the stages start after it, the code shown counts as read), and a script under the
    # project's scripts/ or a new file nothing imports is scratch for the debugging stages
    # (engine/coding/analysis/failing_test_reproduced.py). False = as before
    coding_trust_failing_test: bool = True
    # step_note_expiry: at each compaction of a coding turn only the latest step note of a kind stays (recitation and
    # recap share one slot; static checks, automatic tests, step back, reflection, recall): window.expired_step_notes.
    # False = they stay until a trim
    step_note_expiry: bool = True
    # probe_cap_strict: only a change to a file reopens the scripts (engine/coding/strategies/probe_scripts.py), inline
    # `python -c` / `node -e` commands count, and the cap's refusal arrives as a note before the next generation.
    # False = a test run reopens them and the refusal comes after the script was written, as before
    probe_cap_strict: bool = True
    # probe_cap_new_target: past the cap a script still runs when it uses a project name no script of the turn used yet,
    # up to twice the cap (same module; recorded dev runs: 2 of 6 refusals, both failed runs of v2/03). Off until measured
    probe_cap_new_target: bool = False
    # Procedure guards of a coding turn (measured: 75 steps, 0 of 29 tests passing, "complete"):
    # one_python: run_python, run_tests, install_package and python / pip of run_shell use one interpreter (the
    # project's venv, else python_executable: engine/tools/code/python_shims.py); install_package skips what is already
    # installed there. install_timeout_s: pip's time limit (a CUDA torch is > 2 GB; command_timeout_s if larger).
    # untested_edits_limit: edits of a project with tests before the next one is refused until run_tests (0 = off).
    # plan_gate: a task the difficulty estimate marks for a plan writes no file before update_todos holds the plan.
    # missing_library_gate: a write importing a library that is NOT INSTALLED is followed by a blocking note, and the
    # next write is refused until install_package, a run, or a change of library. False / 0 = as before
    one_python: bool = True
    install_timeout_s: float = 1800.0
    untested_edits_limit: int = 12
    plan_gate: bool = True
    missing_library_gate: bool = True
    # pre_step_budget_share: share of a request's time budget the work before the first step may take, deterministic
    # steps first (engine/agents/strategy/pre_step_budget.py). 0 = no cap. Off (the audit's value is 0.08): it means
    # fewer localized ranges on slow machines, and only the paired benchmark can price that
    pre_step_budget_share: float = 0.0
    # coding_compact_results: edit results without the diff when the numbered excerpt is shown, run_python results
    # without the script's path when it worked, list_directory without dates and padding also outside a project.
    # False = the longer texts as before. A repeated run_tests result is short either way (test_rerun_cache.repeat_output)
    coding_compact_results: bool = True
    # coding_quiet_notes: in coding turns no static-check note with no new error (warnings go on the final card), no
    # automatic recall. False = as before. No reflection note when the failing tests changed, with or without it
    # (loop/progress.py _failing_tests_moved)
    coding_quiet_notes: bool = True
    # Hooks and commands of Claude Code's format (engine/coding/workspace/claude_hooks.py, engine/agents/custom/
    # file_commands.py): claude_hooks reads the project's .claude/settings.json "hooks" block (authorized like
    # CarlEgid.md); stop_hook_continuations caps the times a Stop / SubagentStop hook's "block" makes one run go on;
    # file_commands lists .claude/commands and .carlegid/commands (project and home) as "/" commands. False = not read
    claude_hooks: bool = True
    stop_hook_continuations: int = 2
    # The opt-in parts of the hooks (engine/coding/workspace/hook_mcp.py), off = configurations and turns as before.
    # hook_extra_events: the post_compact, subagent_start and model_request events (model_request: before each model
    # request, observes and may block, never changes it). hook_mcp_handler: a hook whose action calls a tool of a
    # connected MCP server ({mcp_tool, arguments}), authorized with its set and then through the tool's permission path
    hook_extra_events: bool = False
    hook_mcp_handler: bool = False
    file_commands: bool = True
    # project_mcp: the open folder's .mcp.json servers are offered after the owner approves that list once (engine/
    # integrations/mcp_project.py; a changed file asks again). read_claude_home: the owner's ~/.claude/CLAUDE.md
    # (memory.claude_instructions_file) joins the instructions next to CarlEgid.md. False = not read
    project_mcp: bool = True
    read_claude_home: bool = True
    # PC-8.11: a green verification records the environment that produced it (sandbox, image, interpreter, packages,
    # lock files, setup commands; engine/coding/verification/environment_record.py) with the turn's proof and the
    # project, so the same check can run again there. Metadata only; False = nothing recorded
    verification_environment_record: bool = True
    # The baseline started in the background just before the first model call of a coding turn, while the model reads
    # and plans (engine/coding/verification/early_baseline.py; only when it would test the whole suite; any call but a
    # read waits for it): off | auto (size class small) | on. off = the baseline starts at the first edit as before
    verification_early_baseline: str = "auto"
    # The final verification's static, security and test-integrity checks beside the related tests (session_final.py;
    # the findings in the same order; an original copy of the project waits for them). False = one after the other
    verification_parallel_final: bool = True
    # PC-8.6: bug-fix turns run the Bug Reproducer role before the first edit (its test is confirmed by a run, never by
    # its words) and the delivery shows the same reproduction run on the old and on the new code, or the blocker
    # (engine/coding/verification/bug_reproduction.py). False = the ordinary reproduction-test-first note only
    bug_reproducer_first: bool = False
    # PC-8.7: targeted checks beyond the module's tests (engine/coding/verification/targeted_checks.py): the callers of
    # the changed code and the contracts the patch can break (API: compatibility and permissions; migration: old data
    # and recovery; refactor: preserved behaviour), given back to the agent once, then shown in the proof; with it the
    # agent is asked once why it edited existing tests when it did not say. False = not run
    targeted_checks: bool = False
    # EV-6 (EV26-11): before a coding turn's first edit, the impact list of the files about to change from the import
    # graphs, the repository index, settings keys and generated-file headers, each link observed or inferred, unknowns
    # said; its tests join the turn's runs and the model gets one note (engine/coding/verification/impact_preview.py).
    # False = nothing computed
    impact_preview: bool = False
    # PC-8.7: the delivery lists the existing tests the agent edited, with the reason in its own words (tests_edited.py;
    # it only reports). False = not listed
    tests_edited_notice: bool = True
    # PC-8.14: a frontend change is delivered with one user path followed in the headless browser on the old and on the
    # new code: the steps' outcomes, console errors, screenshots before and after (engine/coding/verification/
    # frontend_qa.py; the path declared in CarlEgid.md, derived from the change, or proposed by the Frontend QA role).
    # The browser the app check finds; nothing downloaded. False = the app check as before
    frontend_qa: bool = False
    # RG-7: adversarial verification of the reviews on demand (review_changes, /review, /review-branch, the forge
    # watcher; engine/agents/review/adversarial.py): each finding still shown after the re-check goes to N verifiers
    # asked to refute it, kept on a majority, with its votes and a failure scenario. review_verifiers: N (0 = from the
    # effort: fast 1, normal 3, deep 5, heavy 7). False = the findings as the re-check left them (as before)
    review_adversarial: bool = False
    review_verifiers: int = 0
    # RG-7: the deep review at night (engine/assistant/scheduler/deep_review.py): the projects listed, inside the window,
    # while CarlEgid is idle and the shared GPU lock file (deep_review_gpu_lock; "" = none) is free, get a review
    # with the heavy effort and the adversarial vote; the result goes to the inbox. Read at start-up; False = no job
    deep_review: bool = False
    deep_review_projects: list[str] = field(default_factory=list)
    deep_review_window: str = "01:00-06:00"
    deep_review_gpu_lock: str = ""


# The switches a single turn may set for itself: the chat request's fields of the same names (the coding bench's
# paired arms, scripts/bench/harness_compare.py --arms ledger_off,evidence_ledger,task_ledger,debug_gate). A request
# without them leaves the turn on the settings, exactly as before
TURN_SWITCHES = ("evidence_ledger", "task_ledger", "debug_experiment_gate")


def turn_setting(loop, name: str, default=None):
    """agent.<name> for this agent loop: the turn's own value (AgentConfig.agent_overrides, set from the request's
    TURN_SWITCHES fields) when it has one, else the setting (duck-typed: any object with _config / _services)."""
    overrides = getattr(getattr(loop, "_config", None), "agent_overrides", None) or {}
    if name in overrides:
        return overrides[name]
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, name, default) if agent is not None else default
