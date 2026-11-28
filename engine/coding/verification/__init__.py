"""
Test intelligence: evidence, baseline, impact selection, red/green proof, flaky and coverage checks.

LEVELS (setting agent.verification; budget agent.verification_max_s, 0 = by level)
  off        nothing
  light      impact tests only (after edit batches and at the end)                          default max 120 s
             + syntax checks of the changed files (built-in parsers, bash -n, node --check, gofmt -e)
             + with agent.verification_light_baseline (off by default) a baseline too: the cached one, else the
               tests of the files about to change (the whole suite only when measured to fit), so failures are
               told apart as regressions or pre-existing
  standard   baseline + impact + flaky re-run + red/green proof of new tests
             + full suite at the end when its estimated time fits the budget                default max 300 s
             + linters / compilers on the changed files (ruff or pyflakes, eslint, shellcheck, tsc, go vet,
               cargo check) + app check when a frontend file changed
  thorough   standard + changed-lines coverage (when a tool is installed) + full suite always  default max 900 s
             + mypy (when the project configures it) + app check always for web projects
Static checks (static_checks.py) report only NEW problems: the same check runs on the original version of the
changed files (restore point) and what was already there is not blamed on the turn. Nothing is ever installed.
The app check (app_check.py) starts the web app on a free port (sandboxed launcher of the agent), waits until it
answers, renders it in the headless browser (no interaction), collects uncaught errors / console errors / failed
same-origin requests / blank page + a screenshot, and stops it. Never for network users (no session for them,
the check_app tool refuses).
The budget is per turn: the baseline may use 30% of it, the intermediate impact runs 30%, the rest is kept for
the final verification. What does not fit is skipped and reported (not_run findings / evidence.skipped).
Generic command: agent.verification_command, or CarlEgid.md front matter `verification: {command: ...}`.
Deterministic security / quality gate (security_gate.py), only what the turn introduced (originals compared):
  every level  secrets in the changed files (blocking secret_leak, value always masked; gitignored .env-like files
               are the right place); every tool output of every chat is masked too (loop_hooks.mask_tool_output)
  standard+    SAST (built-in rules + bandit / semgrep with local rules), dependency audit when a manifest / lockfile
               changed (pip-audit|safety, npm audit, cargo audit, govulncheck, dotnet, bundle-audit; offline = not run)
  manifests    licenses of the new dependencies (thorough: always); generate_sbom tool: CycloneDX JSON
  thorough     mutation testing of the changed lines (mutation.py, isolated copy; surviving mutants given to the model
               once to strengthen the tests; mutation_test tool on demand)

PUBLIC API
----------
Per turn, the agent loop owns one session (`loop.verification`, None when not active: not coding, no open project,
plan mode, network user, fast effort, level off). Other components read it:

    from engine.coding.verification import session_for, VerificationSession

    session = loop.verification                  # or session_for(tool_context) from a tool
    session.evidence.summary()                   # dict, the single source of truth for claims:
        # tests_status: "passed" | "failed" | "only_pre_existing_failures" | "not_run"   (after the LAST edit)
        # tests_ran_after_last_edit, full_suite_after_last_edit, passing (count), failing, new_failures,
        # pre_existing_failures, last_full_run (dict|None), build_status, lint_status ("passed"|"failed"|"not_run"),
        # runs, skipped (reasons), edit_generation
    session.evidence.summary_text()              # one English line for prompts
    session.evidence.last_full_run()             # RunRecord | None
    session.evidence.last_run(kind="test")       # RunRecord | None  (kind: test | build | lint)
    session.evidence.records                     # list[RunRecord]; RunRecord.to_dict() for JSON
    session.last_report                          # VerificationReport | None (latest phase: baseline/impact/final)
    session.reports                              # all reports of the turn
    session.classify_ids(["tests/test_a.py::test_x"])   # id -> pre_existing | regression | unknown

    report = session.last_report
    report.findings                              # list[Finding]
    report.blocking                              # findings that send the model back to work
    report.to_dict()                             # {"phase", "ok", "findings": [...], "runs": [...], "skipped",
                                                 #  "duration_s", "proofs": [{"effective", "ineffective", "checked"}]}
    report.note_for_model(fix=False)             # plain English for a model note

    session.static_card()                        # StaticOutcome.to_dict() of the final check (None: not run)
    session.app_card()                           # AppCheckResult.to_card() of the turn (None: not run)
    session.security_card()                      # SecurityOutcome.to_dict() of the final check (None: not run)
    session.mutation_card()                      # MutationReport.to_dict() (None: not run)
    await session.run_mutation(files=None)       # mutation testing of the changed lines (MutationReport)
    await session.run_static(phase="impact")     # static checks of the files changed since the last check
    await session.check_app()                    # app check now (also used by the check_app tool via note_app_check)

    Finding.to_dict() -> {"kind": regression|pre_existing|ineffective_test|test_weakened|flaky|uncovered_lines|not_run|
                                  static_error|static_warning|app_error|app_warning|secret_leak|
                                  vulnerable_dependency|insecure_code|license_issue|surviving_mutant,
                          "severity": error|warning|info, "test_ids": [...], "files": [...],
                          "message": English text, "message_key"/"message_params": msg() template for translation,
                          "details": English details for the model, "blocking": bool, "confirmed": bool,
                          "lines": {file: [line, ...]} (uncovered_lines only)}
    Blocking kinds: regression, ineffective_test, test_weakened (once per turn), static_error, app_error (an app that
    did not start is an app_error with blocking False: it may be the environment), secret_leak;
    vulnerable_dependency / insecure_code / license_issue block only when new and clear-cut (Finding.block); surviving_mutant never blocks.

Driving a session directly (tests, other runners):

    session = VerificationSession(root, level="standard", max_seconds=300, python=sys.executable,
                                  store_dir=Path(...)|None, work_dir=Path(...)|None, executor=None,
                                  checkpoints=services.checkpoints|None, conversation_id="...", status=async_fn|None)
    await session.before_edit([path, ...])       # snapshot originals + baseline (once)
    session.note_edit(path)                      # after a successful edit
    session.note_run(RunRecord(...))             # a run made elsewhere (tool / shell)
    if session.impact_due: await session.run_impact()     # debounced related tests
    report = await session.finalize()            # final verification (None if nothing changed)
    session.cleanup()

Agent-loop hooks (engine/agents/loop/agent_loop.py calls these; see loop_hooks.py):
    create_session(loop), before_tool_calls(loop, calls), observe(loop, call, result), turn_end_gate(loop)
The run_tests tool attaches `result.test_record` (RunRecord with per-test ids) and marks failures that were
already failing in the baseline.

Test ids: pytest "tests/test_x.py::TestC::test_y[p]", unittest "tests.test_x.TestC.test_y", node "[file::]suite > test",
jest/vitest "src/x.test.ts::describe test", go "./pkg::TestName", cargo "crate::module::test", npm "npm test",
generic "command::<cmd>", a run that broke before reporting "[run]::<framework>".
"""

import importlib

# name -> the submodule that defines it. Imported on first use (PEP 562): importing ONE submodule of this package (a
# constant of evidence.py, say) no longer loads the whole verification stack (58 modules; I217 M3 a)
_EXPORTS = {
    **dict.fromkeys(("EvidenceLog", "RunRecord"), "evidence"),
    **dict.fromkeys(("APP_ERROR", "APP_WARNING", "BLOCKING_KINDS", "FLAKY", "INEFFECTIVE_TEST", "INSECURE_CODE", "KINDS",
                     "LICENSE_ISSUE", "NOT_RUN", "PRE_EXISTING", "REGRESSION", "SECRET_LEAK", "STATIC_ERROR",
                     "STATIC_WARNING", "SURVIVING_MUTANT", "TEST_WEAKENED", "UNCOVERED_LINES", "VULNERABLE_DEPENDENCY", "Finding"),
                    "findings"),
    **dict.fromkeys(("Selection", "is_test_file", "select_tests"), "impact"),
    "session_for": "loop_hooks",
    **dict.fromkeys(("LEVELS", "MAX_FIX_ROUNDS", "Budget", "VerificationReport", "VerificationSession"), "session"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value                       # cached: later lookups are plain attribute reads
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
