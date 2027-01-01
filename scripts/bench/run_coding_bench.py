"""
Benchmark of CarlEgid's coding abilities.

Three suites:
  v1  bench/tasks/<name>/       the original 8 small tasks (task.yaml + repo/ + hidden/), kept unchanged so that
                                results stay comparable with the older runs
  v2  bench/suite_v2/<id>/      ~32 realistic multi-file projects (bug fixes, features, refactors, migrations,
                                failing-test investigations, test writing graded by mutants, performance fixes,
                                monorepos; Python, JavaScript, C/CMake, Go, Rust, Java, TypeScript: a task whose
                                toolchain is missing is skipped with the reason); format in bench/suite_v2/README.md
  micro bench/suite_micro/<id>/ 8 tiny Python tasks in the v2 format (300 s budget each, ~40 minutes in all) to
                                iterate on the harness quickly (A/B of a setting, scripts/bench/waste_report.py); never a
                                substitute for v2 in decisions, and not part of "all"

For each task:
  1. copies the mini-project to a working folder (v1: data/bench/runs/<date>/<name>/; v2: a temporary folder,
     git-initialised with a few commits of history so git tools and co-change data exist)
  2. opens a temporary chat linked to that folder and sends the request with the chosen model / effort /
     verification level (actions approved automatically: it works only in the copy); a v2 task has a time budget
     after which the turn is stopped
  3. when the answer ends, copies the HIDDEN tests (the agent has not seen them) and runs them
  4. records success, time, steps, tools used and tool errors; for v2 also tokens, fix rounds, verification
     findings, files changed outside the allowed scope, changes to protected files ("do not touch X"),
     regressions (hidden tests of behaviour that must not change) and the Run page data / turn traces of the
     turn (saved next to the results for scripts/bench/profile_runs.py)

Usage (with CarlEgid running):
    python scripts/bench/run_coding_bench.py                   # all the v1 tasks (default suite)
    python scripts/bench/run_coding_bench.py 01 05 --model qwen3-coder:30b
    python scripts/bench/run_coding_bench.py --suite v2 --category bugfix_multi --repeat 3 --label v2-a
    python scripts/bench/run_coding_bench.py --suite all --effort deep --verification-level thorough
    python scripts/bench/run_coding_bench.py --suite v2 --task 07 --task 13 --engine http://127.0.0.1:8790
    python scripts/bench/run_coding_bench.py --suite v2 --list  # tasks, categories and missing toolchains
    python scripts/bench/run_coding_bench.py --suite micro --label micro-a   # quick harness check (~40 min)
    python scripts/bench/run_coding_bench.py --suite micro --harness-profile lean --label micro-lean   # lean A/B arm
    python scripts/bench/run_coding_bench.py --check-only DIR   # only the hidden tests on a folder that is already prepared
    python scripts/bench/run_coding_bench.py --label v4 --baseline v3 --gate   # speed/pass gate against a previous run
    python scripts/bench/run_coding_bench.py --compare-only --label v4 --baseline v3   # compare two recorded runs, no model
    python scripts/bench/run_coding_bench.py --summary-only --label v2-a        # per-category table of a recorded run
    python scripts/bench/run_coding_bench.py --suite swebench --swebench-data data/bench/swebench/verified.jsonl --limit 5 \
        --swebench-python ~/envs/django/bin/python --allow-network      # SWE-bench subset (mirror cloned once)
    python scripts/bench/run_coding_bench.py --suite polyglot --polyglot-language python --limit 10
    python scripts/bench/run_coding_bench.py --suite v2 --raw --model qwen3-coder:30b --label raw   # bare model baseline
    python scripts/bench/run_coding_bench.py --suite v2 --compare-tool ~/cline-runs --tool-name cline   # grade another tool
Results: data/bench/results.jsonl (one line per task and repetition) and a summary on screen; v2 runs also write
data/bench/runs/<run>/summary.md and, per task, data/bench/runs/<run>/v2/<id>/ (events.jsonl, run.json, traces/,
changes.diff, check.txt). When the run saved turn traces, data/bench/runs/<run>/waste.json and waste.md
(scripts/bench/waste_report.py over the run's own folder: where the generated tokens went, avoidable steps, with the
run's pass rate) are written too and the totals go to record.json under "waste" (--no-waste-report: not written).

Gate (--baseline LABEL): every task of this run is compared with the latest run recorded under LABEL (pass/fail,
seconds, steps). Repeated tasks (--repeat) pass only when EVERY repeat passed (pass^k); repeats that disagree give
the verdict "flaky"; time is the median. passed -> failed = "regression". Time is judged only with at least
--time-min-repeats repeats on both sides and a slowdown of at least --time-floor-s seconds: then more than 10% slower
= "regression", more than 5% = "investigate" (with fewer repeats a slowdown is only "investigate"). With --gate the
exit code is 1 when a task regressed, a task stable before is flaky now, or a baseline task is missing from this run
(unless the run was explicitly filtered with --task / --category / task prefixes); 0 otherwise.

Harness version: every row records what produced it: hashes of engine/**/*.py, the settings file, the instruction
packs and the system-prompt template, the CarlEgid git commit (null when the folder is not a git repository), the
model the engine actually used (resolved from "auto") with its Ollama digest, and the Ollama version. The comparison
flags "harness changed" / "model changed" between the baseline and the current run.

Memory: turns are sent with freeze_memory (no lessons, skills or learned rules used, nothing learned) unless
--no-freeze-memory; each row records the engine's learning counts (lessons, skills, feedback rules) after the task
and the claim check of the final report: claimed_done (the report says the task is done) and false_done (claimed
done but the hidden tests failed).

Standard benchmarks and other tools (scripts/bench/bench_external.py): --suite swebench (SWE-bench Verified / Lite / Live
instances from a local file or the Hugging Face cache, never downloaded automatically; the repository mirror is cloned
only with --allow-network; graded with FAIL_TO_PASS / PASS_TO_PASS and the repository's own test command in the
sandbox) and --suite polyglot (Aider Polyglot exercises from a local copy). --raw sends the same task to the bare
model through Ollama (no CarlEgid harness: whole-file answers written back) as a baseline; --compare-tool DIR grades the
answers another tool (Cline, Continue...) left in DIR (one working copy or patch per task, or a SWE-bench predictions
JSONL) with exactly the same checks.

Live record (AR-33 b, scripts/bench/bench_run_record.py): each row carries "timing" (time to first token of every model
call, prompt / prefill / prefix-cache tokens, prefill and generation seconds, num_ctx, from the saved traces), "start"
(cold / warm / unknown; --cold unloads the model first with Ollama keep_alive 0) and "fingerprint"
(scripts/bench/bench_fingerprint.py); the run's record goes to data/bench/runs/<run>/record.json and is compared with
the baseline run of the same start (another setup: NOT COMPARABLE, never a regression).

Environment: each result line records the machine state at the start of the task (free VRAM, other GPU compute
processes, load average, models loaded in Ollama); the run refuses to start beside other GPU jobs (--allow-busy-gpu).
Code: this file is the entry point (one task of the v2 / external suites, fixture integrity, main); the parts live in
coding_bench_env (machine state, harness version), coding_bench_tasks (suites, working copies, constraints),
coding_bench_grading (hidden checks, mutants, external suites), coding_bench_turns (the engine turn, the v1 task),
coding_bench_sdk (--transport sdk), coding_bench_results (results, baseline, summaries), coding_bench_cli (arguments).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
import yaml

import bench_external as ext
import bench_hygiene as hygiene
from bench_fingerprint import FingerprintCache, ollama_client
from bench_identity import hardware_fingerprint
from bench_run_record import (
    baseline_rows as live_baseline_rows, format_record, report_records, run_record, start_state, trace_timing,
)
# The parts moved to sibling modules stay importable from here (other scripts and the tests import them)
from coding_bench_env import (  # noqa: F401
    PROJECT_DIR, EXPECTED_GPU_PROCESSES, BUSY_GPU_MIN_MB, _settings_file, engine_url, _nvidia_smi_query, _int_or_none,
    _process_command, gpu_snapshot, other_gpu_processes, _ollama_loaded, environment_facts, _digest_files,
    harness_version, ollama_facts, learning_counts, busy_gpu_warning, check_gpu_free, _ollama_url, ResourceSampler)
from coding_bench_tasks import (  # noqa: F401
    TASKS_DIR, SUITE_V2_DIR, SUITE_MICRO_DIR, AGENT_PYTHON, DEFAULT_TIME_BUDGET_S, SUITES, ALL_SUITES, V2_FORMAT,
    EXTERNAL_SUITES, SWEBENCH_BUDGET_S, CATEGORIES, CHECK_KINDS, TOOLCHAINS, IGNORED_PARTS, IGNORED_SUFFIXES,
    IGNORED_NAMES, GIT_IDENTITY, HISTORY_START, DEFAULT_GITIGNORE, Task, suite_dirs, load_tasks, validate_spec,
    missing_toolchains, check_python, _git, _copy_tree, _is_test_path, _is_doc_path, build_history, _ignored,
    snapshot_files, changed_files, _matches, check_constraints, external_tasks, task_missing_toolchains,
    prepare_workdir)
from coding_bench_grading import (  # noqa: F401
    CHECK_TIMEOUT_S, HIDDEN_TIMED_OUT, TIMED_OUT_MARK, run_hidden_checks, count_failures, _check_env, _run,
    _timed_out, _placeholders, _test_command, install_hidden, grade_mutation, run_suite_check, grade_task, RunOptions,
    prepare_task, grade_any, quality_extras)
from coding_bench_turns import (  # noqa: F401
    STOP_GRACE_S, _compact_event, stream_turn, _lines_until_closed, _get_json, collect_run_data, _count_by,
    save_changes_diff, false_done, _engine_turn, _raw_turn, _minimal_turn, shell_command_count, rollback_check, run_task,
    engine_for, AB_TURN_FIELDS)
from coding_bench_results import (  # noqa: F401
    INVESTIGATE_PCT, REGRESSION_PCT, TIME_FLOOR_S, TIME_MIN_REPEATS, load_results, latest_run_rows, _by_task,
    _skipped_tasks, harness_of, harness_changes, compare_runs, format_comparison, gate_fails, gate_exit_code, _median,
    summarize, write_html_report, format_summary, format_task_list, _print_row, report_comparison)
from coding_bench_cli import ab_turn_options, build_parser, turn_switches  # noqa: F401
from live_chat_guard import DAYTIME_POLL_S, DISTURBED_RERUNS, QUIET_S, bench_guard, rerun_yielded, superseded

RESULTS_DIR = PROJECT_DIR / "data" / "bench"


# --------------------------------------------------------------------------- #
# Talking to the engine
# --------------------------------------------------------------------------- #


def run_suite_task(client: httpx.Client, base: str, task: Task, work_dir: Path, artifacts: Path,
                   options: RunOptions, python: Path | None = None) -> dict:
    """One v2 / SWE-bench / Polyglot task end to end: working copy, chat turn (or --raw), run data, grading."""
    spec = task.spec
    artifacts.mkdir(parents=True, exist_ok=True)
    before = prepare_task(task, work_dir, options)
    if options.raw:
        stats, run_numbers, elapsed, budget = _raw_turn(client, task, work_dir, options)
    elif options.minimal:                                       # L3.2 (b): the minimal agent loop
        stats, run_numbers, elapsed, budget = _minimal_turn(client, task, work_dir, options)
    else:
        stats, run_numbers, elapsed, budget = _engine_turn(client, base, task, work_dir, artifacts, options,
                                                           keep_conversation=True)
    save_changes_diff(work_dir, artifacts / "changes.diff")
    # An engine that never answered (client ReadTimeout): nothing to grade, the row says check_not_run
    grade = (hygiene.unanswered_grade(check_constraints(spec, before, snapshot_files(work_dir))) if stats.get("read_timeout")
             else grade_any(task, work_dir, before, python, options, clean_stray=True))   # stray files: the bench's own copy
    (artifacts / "check.txt").write_text(grade["output"], encoding="utf-8")
    extras = quality_extras(task, work_dir, artifacts / "changes.diff", python)
    extras["shell_commands"] = shell_command_count(stats.get("tools"))
    extras["peak_ram_mb"], extras["peak_vram_mb"] = stats.pop("peak_ram_mb", None), stats.pop("peak_vram_mb", None)
    conversation_id = stats.pop("conversation_id", None)
    extras["final_text"] = run_numbers.pop("final_text", None)        # the minimal loop's last answer
    if conversation_id:
        engine = engine_for(client, base, options.transport)
        final_text = getattr(engine, "final_text", None)              # BENCH-HONEST: the claims read from it
        extras["final_text"] = final_text(conversation_id) if final_text else None
        extras["rollback_ok"] = engine.rollback_check(conversation_id, work_dir, before)   # after the grading
        engine.delete(conversation_id)
    turn = stats.pop("turn_stats") or {}
    extras["timing"] = trace_timing(artifacts / "traces", elapsed)    # live record numbers (AR-33 b)
    per_call = run_numbers.pop("per_call", None)                      # the minimal loop times its own calls
    if isinstance(per_call, list) and not extras["timing"]["calls"]:
        extras["timing"] = {**extras["timing"], "calls": len(per_call), "per_call": per_call}
    constraints = grade["constraints"]
    row = {"task": task.key, "suite": task.suite, "id": task.id, "title": spec.get("title"),
           "category": task.category, "language": spec.get("language"), "difficulty": spec.get("difficulty"),
           "passed": grade["passed"], "seconds": round(elapsed), "model": options.model, "effort": options.effort,
           "verification": options.verification, "mode": "raw" if options.raw else "minimal" if options.minimal else "carlegid", **stats,
           "target_ok": grade["target_ok"], "regression_ok": grade["regression_ok"],
           "target_failures": grade["target_failures"], "regressions": grade["regressions"],
           "changed_files": constraints["changed_files"], "protected_violations": constraints["protected_violations"],
           "tests_added": constraints.get("tests_added", []), "out_of_scope": constraints["out_of_scope"], **run_numbers,
           "output_tokens": turn.get("output_tokens"), "time_budget_s": round(budget),
           "phases": turn.get("phases"),             # seconds per phase of the turn (engine/agents/runs/phase_ledger.py)
           "check_output": grade["output"][-1500:], "work_dir": str(work_dir), **extras,
           "freeze_memory": options.freeze_memory, "check_not_run": bool(grade.get("not_run")),
           "stop_reason": hygiene.stop_reason(stats, run_numbers), "stray_files": grade.get("stray_files", []),
           "false_done": None if grade.get("not_run") else false_done(run_numbers["claimed_done"], grade["passed"]),
           "artifacts": str(artifacts.relative_to(RESULTS_DIR)) if artifacts.is_relative_to(RESULTS_DIR) else str(artifacts)}
    if "mutation" in grade:
        row["mutation"] = grade["mutation"]
    if row["prompt_tokens"] is None and turn:
        row["prompt_tokens"] = turn.get("prompt_tokens")
    return row


def run_compare_task(task: Task, work_dir: Path, artifacts: Path, options: RunOptions, answers: Path,
                     predictions: dict[str, str] | None = None, tool: str | None = None,
                     python: Path | None = None) -> dict:
    """--compare-tool: another tool's answer for the task (working copy or patch) graded like CarlEgid's."""
    artifacts.mkdir(parents=True, exist_ok=True)
    if predictions is not None:
        patch = predictions.get(task.id)
        answer = ("diff", patch) if patch is not None else None
    else:
        answer = ext.find_answer(answers, task.id)
    if answer is None:
        row = _skipped_row(task, f"no answer of {tool or 'the tool'} for this task")
        row["mode"] = f"compare:{tool or '-'}"
        return row
    before = prepare_task(task, work_dir, options)
    applied, problem = ext.apply_answer(work_dir, answer)
    save_changes_diff(work_dir, artifacts / "changes.diff")
    # the graded copy is the bench's own (prepared here, the answer applied; the tool's folder is never touched): its
    # stray files are removed before the hidden tests, as for CarlEgid's rows (equal grading, PC-1.3)
    grade = grade_any(task, work_dir, before, python, options, clean_stray=True)
    if not applied:
        grade["passed"] = False
        grade["output"] = f"the answer does not apply: {problem}\n" + grade["output"]
    (artifacts / "check.txt").write_text(grade["output"], encoding="utf-8")
    constraints = grade["constraints"]
    return {"task": task.key, "suite": task.suite, "id": task.id, "title": task.spec.get("title"),
            "category": task.category, "language": task.spec.get("language"), "difficulty": task.spec.get("difficulty"),
            "passed": grade["passed"], "seconds": 0, "model": tool, "mode": f"compare:{tool or '-'}",
            "answer": answer[0], "answer_applied": applied, "steps": 0, "tool_calls": 0, "tool_errors": 0,
            "target_ok": grade["target_ok"], "regression_ok": grade["regression_ok"],
            "target_failures": grade["target_failures"], "regressions": grade["regressions"],
            "changed_files": constraints["changed_files"], "protected_violations": constraints["protected_violations"],
            "out_of_scope": constraints["out_of_scope"], "check_output": grade["output"][-1500:],
            "stray_files": grade.get("stray_files", []),
            "check_not_run": bool(grade.get("not_run")), "claimed_done": None, "false_done": None,
            "artifacts": str(artifacts.relative_to(RESULTS_DIR)) if artifacts.is_relative_to(RESULTS_DIR) else str(artifacts)}


# --------------------------------------------------------------------------- #
# Fixture integrity: the agent works on a copy; the originals under bench/ must never change during a run
# --------------------------------------------------------------------------- #

BENCH_FIXTURES = PROJECT_DIR / "bench"


def fixture_state(root: Path = BENCH_FIXTURES) -> dict[str, str] | None:
    """`git status --porcelain` of the fixtures (path -> status), None when git cannot tell (no repository)."""
    try:
        done = subprocess.run(["git", "-C", str(PROJECT_DIR), "status", "--porcelain", "--untracked-files=all", "--",
                               str(root)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    state = {}
    for line in done.stdout.splitlines():
        if len(line) > 3:
            state[line[3:].strip().strip('"')] = line[:2]
    return state


def fixture_changes(before: dict[str, str] | None, after: dict[str, str] | None) -> list[str]:
    """Fixture files whose state changed during a task (new, modified or deleted)."""
    if before is None or after is None:
        return []
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


def restore_fixtures(paths: list[str]) -> list[str]:
    """Puts back the fixtures a task changed (tracked: git checkout; new files: removed). Returns what failed."""
    failed = []
    for relative in paths:
        target = PROJECT_DIR / relative
        tracked = subprocess.run(["git", "-C", str(PROJECT_DIR), "ls-files", "--error-unmatch", "--", relative],
                                 capture_output=True, text=True).returncode == 0
        try:
            if tracked:
                subprocess.run(["git", "-C", str(PROJECT_DIR), "checkout", "--", relative], check=True,
                               capture_output=True, text=True, timeout=60)
            elif target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        except (OSError, subprocess.SubprocessError):
            failed.append(relative)
    return failed


def _skipped_row(task: Task, reason: str) -> dict:
    return {"task": task.key, "suite": task.suite, "id": task.id, "title": task.spec.get("title"),
            "category": task.category, "language": task.spec.get("language"), "passed": False, "seconds": 0,
            "skipped": reason}


def main() -> None:
    global RESULTS_DIR
    parser = build_parser()
    args = parser.parse_args()
    if args.results_dir:
        RESULTS_DIR = Path(args.results_dir).resolve()
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    if (args.gate or args.compare_only) and not args.baseline:
        parser.error("--gate and --compare-only need --baseline LABEL")
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.plan and (not args.plan_arm or args.plan_seed is None or args.repeat != 1):
        parser.error("--plan needs --plan-arm and --plan-seed, with --repeat 1 (the plan repeats the blocks)")

    selectors = list(args.tasks) + list(args.task)
    filtered = bool(selectors or args.category or args.limit)   # explicitly filtered: the others are not "missing"
    if (args.raw or args.minimal or args.compare_tool) and args.suite in ("v1", "all"):
        parser.error("--raw, --minimal and --compare-tool work with --suite v2, swebench or polyglot")
    if sum(bool(flag) for flag in (args.raw, args.minimal, args.compare_tool)) > 1:
        parser.error("--raw, --minimal and --compare-tool are alternatives")
    if args.suite in EXTERNAL_SUITES:
        try:
            tasks = external_tasks(args)
        except ext.BenchDataMissing as exc:
            print(str(exc), file=sys.stderr)
            sys.exit(2)
    elif args.suite == "v1":
        task_dirs = sorted(p for p in TASKS_DIR.iterdir()
                           if p.is_dir() and (not selectors or any(p.name.startswith(t) for t in selectors)))
        tasks = [Task("v1", p.name, p, yaml.safe_load((p / "task.yaml").read_text()) if (p / "task.yaml").is_file() else {})
                 for p in task_dirs]
    else:
        tasks = load_tasks(args.suite, selectors, args.category)
    selected = {task.key for task in tasks} if filtered else None
    if args.list:
        print(format_task_list(tasks))
        return
    if args.check_only:
        for task in tasks:
            target = Path(args.check_only) / task.id
            if not target.exists():
                continue
            if task.suite == "v1":
                passed, output = run_hidden_checks(task.path, target)
            else:
                outcome = run_suite_check(task, target)
                passed, output = outcome["passed"], outcome["output"]
            print(f"{'OK ' if passed else 'NO '} {task.key}\n{output if not passed else ''}")
        return

    results_file = RESULTS_DIR / "results.jsonl"
    if args.compare_only:
        rows = load_results(results_file)
        baseline_rows = latest_run_rows(rows, args.baseline)
        current_rows = latest_run_rows(rows, args.label or None,
                                       exclude_run=baseline_rows[0]["run"] if baseline_rows else None)
        sys.exit(report_comparison(baseline_rows, current_rows, args, selected))
    if args.summary_only:
        rows = latest_run_rows(load_results(results_file), args.label or None)
        if not rows:
            print("No recorded run", file=sys.stderr)
            sys.exit(2)
        print(format_summary(summarize(rows), f"Run {rows[0].get('run')} ({rows[0].get('label') or '-'})"))
        return
    if not tasks:
        print("No task selected", file=sys.stderr)
        sys.exit(2)

    ollama_url = args.ollama or _ollama_url()
    if not args.compare_tool and not check_gpu_free(environment_facts(ollama_url=ollama_url), args.allow_busy_gpu):
        sys.exit(2)
    if (args.raw or args.minimal) and (not ollama_url or args.model == "auto"):
        parser.error("--raw / --minimal need --model NAME (and an Ollama URL in the settings or --ollama)")
    base = "" if (args.raw or args.minimal or args.compare_tool) else (args.engine or engine_url()).rstrip("/")
    answers = None
    if args.compare_tool:
        answers = Path(args.compare_tool).expanduser()
        if not answers.exists():
            parser.error(f"--compare-tool: {answers} not found")
    predictions = ext.load_predictions(answers) if answers is not None and answers.is_file() else None
    run_dir = RESULTS_DIR / "runs" / datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir.mkdir(parents=True)
    (RESULTS_DIR / "bench.pid").write_text(str(os.getpid()))      # to stop it: kill $(cat data/bench/bench.pid)
    work_root = Path(args.work_root) / run_dir.name if args.work_root else \
        Path(tempfile.gettempdir()) / "carlegid-bench" / run_dir.name
    options = RunOptions(model=args.model, effort=args.effort, verification=args.verification, language=args.language,
                         timeout_scale=args.timeout_scale, timeout_s=args.timeout, freeze_memory=args.freeze_memory,
                         raw=args.raw, minimal=args.minimal, ollama_url=ollama_url, raw_max_chars=args.raw_max_chars,
                         allow_network=args.allow_network, swebench_repos=args.swebench_repos,
                         swebench_python=args.swebench_python, swebench_test_cmd=args.swebench_test_cmd, sandbox=args.sandbox,
                         constrained_recovery=None if args.constrained_recovery is None else args.constrained_recovery == "on",
                         harness_profile=args.harness_profile, scenario=args.scenario, grade_at_cap=args.grade_at_cap,
                         keep_measures=args.keep_measures, stop_margin_s=max(0.0, args.stop_margin_s) or None,
                         blueprints=None if args.blueprints is None else args.blueprints == "on",
                         switches=turn_switches(args), transport=args.transport, **ab_turn_options(args))
    tool_name = args.tool_name or (answers.stem if answers is not None else None)
    harness = harness_version()                       # what produced these rows (compared with the baseline's)
    hardware = hardware_fingerprint()                 # the machine they were measured on (M1: never compared across)
    ollama = ollama_client(ollama_url)
    fingerprints = FingerprintCache(ollama, hardware)  # model, num_ctx, Ollama, driver (AR-33 b: not comparable across)
    start = None if answers is not None else start_state(ollama, args.model, args.cold)   # cold / warm / unknown
    if start:
        print(f"Start: {start}{' (model unloaded first)' if args.cold else ''}", flush=True)
    ollama_cache: dict = {}
    results = []
    # the live CarlEgid's chats and other programs' Ollama requests come first (no-op when off): before each task it
    # waits for QUIET_S of quiet, a task they overlap is run again once, then recorded not measured
    guard = bench_guard(base, off=answers is not None, ollama=ollama_url or "", quiet_s=QUIET_S,
                        poll_s=DAYTIME_POLL_S)
    with httpx.Client(timeout=httpx.Timeout(3600, connect=10), verify=False) as client:
        for task in tasks:
            for attempt, rerun in rerun_yielded(range(1, args.repeat + 1), results, most=DISTURBED_RERUNS):
                suffix = (f"__r{attempt}" if args.repeat > 1 else "") + (f"__y{rerun}" if rerun else "")
                print(f"--> {task.key}{f' (attempt {attempt}/{args.repeat})' if args.repeat > 1 else ''} ...", flush=True)
                pause = guard.task_started()                     # waits for quiet: never part of the task's budget
                quiet = hygiene.quiet(client, base, True, f"coding bench {run_dir.name}") \
                    if base and not args.no_quiet else None                # B1: CarlEgid's background work waits
                # grading another tool's answers uses no model: the machine state is not relevant
                facts = {"gpu_busy": False} if answers is not None else environment_facts(ollama_url=ollama_url)
                if facts["gpu_busy"]:
                    print("    " + busy_gpu_warning(facts).splitlines()[0], flush=True)
                missing = task_missing_toolchains(task)
                fixtures_before = fixture_state()
                try:
                    if missing:
                        result = _skipped_row(task, f"missing toolchain: {', '.join(missing)}")
                    elif answers is not None:
                        result = run_compare_task(task, work_root / f"{task.id.replace('/', '__')}{suffix}",
                                                  run_dir / task.suite / f"{task.id.replace('/', '__')}{suffix}", options,
                                                  answers, predictions, tool_name)
                    elif task.suite == "v1":
                        target_dir = (run_dir if args.repeat == 1 else run_dir / f"r{attempt}") / (f"y{rerun}" if rerun else "")
                        target_dir.mkdir(parents=True, exist_ok=True)
                        result = run_task(client, base, task.path, target_dir, args.model, args.freeze_memory,
                                          options.constrained_recovery, options.harness_profile, options.transport)
                    else:
                        result = run_suite_task(client, base, task, work_root / f"{task.id.replace('/', '__')}{suffix}",
                                                run_dir / task.suite / f"{task.id.replace('/', '__')}{suffix}", options)
                except Exception as exc:                     # a broken task does not stop the benchmark
                    result = {"task": task.key, "suite": task.suite, "category": task.category, "passed": False,
                              "seconds": 0, "errors": [f"{type(exc).__name__}: {exc}"], **hygiene.failed_row_fields(exc)}
                touched = fixture_changes(fixtures_before, fixture_state())
                if touched:                                  # the agent escaped its copy: the result means nothing
                    failed = restore_fixtures(touched)
                    result["passed"] = False
                    result["invalid"] = f"the original fixtures were changed: {', '.join(touched[:5])}"
                    result.setdefault("errors", []).append(result["invalid"] + (
                        f" (NOT restored: {', '.join(failed)})" if failed else " (restored)"))
                    print(f"    INVALID: {result['invalid']}" + (f" - NOT restored: {failed}" if failed else " - restored"),
                          flush=True)
                result["label"], result["run"] = args.label, run_dir.name
                if args.repeat > 1:
                    result["repeat"] = attempt
                result["env"], result["gpu_busy"] = facts, facts["gpu_busy"]
                # a disturbed task is skipped and run again, on its last try not measured: never failed
                result.update(guard.row_fields(pause, last_try=rerun >= DISTURBED_RERUNS))
                result["quiet"] = bool(quiet and quiet.get("on"))
                if options.constrained_recovery is not None:
                    result["constrained_recovery"] = options.constrained_recovery   # X1 A/B arm
                if options.harness_profile:
                    result["harness_profile"] = options.harness_profile             # full / lean A/B arm
                if options.blueprints is not None:
                    result["blueprints"] = options.blueprints                       # blueprints A/B arm
                result.update({name: getattr(options, name) for name in (*AB_TURN_FIELDS, "stop_margin_s")  # A/B arms
                               if getattr(options, name) is not None}, **({"switches": options.switches} if options.switches else {}))
                if options.scenario:
                    result["scenario"] = options.scenario                           # P2-10 (never compared across)
                if args.plan:                        # a block of a paired comparison (scripts/bench/harness_compare.py)
                    result["plan"] = {"id": args.plan, "arm": args.plan_arm, "seed": args.plan_seed}
                result["harness"], result["hardware"] = harness, hardware
                result.update(ollama_facts(ollama_url, result.get("resolved_model") or (args.model if args.raw else None),
                                           ollama_cache))
                if start:
                    result["start"] = start
                    result["fingerprint"] = fingerprints.of(result.get("resolved_model") or args.model,
                                                            (result.get("timing") or {}).get("num_ctx"))
                if base:
                    result["memory"] = learning_counts(client, base)     # must not grow while memory is frozen
                results.append(result)
                with results_file.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(result, ensure_ascii=False) + "\n")
                _print_row(result)
        guard.close()
        if base and not args.no_quiet:                  # off again; what waited is recorded with the run
            ended = hygiene.quiet(client, base, False)
            (run_dir / "quiet.json").write_text(json.dumps(ended, indent=1) + "\n", encoding="utf-8")
            print(f"Quiet mode: {'held back ' + json.dumps(ended['deferred']) if ended else 'not available'}")
    ran = [r for r in results if not r.get("skipped")]
    passed = sum(bool(r["passed"]) for r in ran)
    total_time = sum(r["seconds"] for r in ran)
    print(f"\nRESULT: {passed}/{len(ran)} tasks passed, {total_time // 60} min in total ({run_dir})")
    not_run = sum(1 for r in ran if r.get("check_not_run"))
    if not_run:
        print(f"NOT RUN: {not_run} task(s) whose hidden tests did not finish in time (not passed, not failed)")
    checked = [r for r in ran if r.get("claimed_done") is not None]
    if checked:
        print(f"CLAIMS: {sum(1 for r in checked if r['claimed_done'])} claimed done, "
              f"{sum(1 for r in checked if r.get('false_done'))} false done (claimed done, hidden tests failed)")
    for line in disturbance_lines(results):
        print(line)
    skipped = [r for r in results if r.get("skipped") and not r.get("live_yielded")]
    if skipped:
        print(f"SKIPPED: {len(skipped)} task(s) (missing toolchain{' or no answer' if answers else ''})")
    languages = {r.get("language") for r in ran if r.get("language")}
    if len(languages) > 1:
        print(format_summary(summarize(ran, "language"), "Summary per language"))
    if args.html:
        write_html_report(args.html, results, {"Summary per category": summarize(ran),
                                               "Summary per language": summarize(ran, "language") if len(languages) > 1 else []})
        print(f"HTML report: {args.html}")
    sys.exit(finish_run(args, results, run_dir, results_file, selected))


def disturbance_lines(results: list[dict]) -> list[str]:
    """The tasks a live chat or another program overlapped: neither passed nor failed (live_chat_guard.py)."""
    lines = []
    reruns = sum(1 for row in results if superseded(row))
    not_measured = sum(1 for row in results if row.get("not_measured"))
    if reruns:
        lines.append(f"DISTURBED: {reruns} attempt(s) overlapped by a live chat or another program, run again "
                     "(kept in results.jsonl, never counted)")
    if not_measured:
        lines.append(f"NOT MEASURED: {not_measured} task(s) disturbed on every try (not passed, not failed)")
    return lines


def run_waste_report(run_dir: Path, results: list[dict], results_dir: Path) -> dict | None:
    """
    T38: scripts/bench/waste_report.py over the traces of this run's own folder -> waste.json (with the pass rate)
    and waste.md; returns the totals for record.json. Silent when the run has no traces; a failure only prints a note
    (the report is tooling: it never changes the run's exit code).
    """
    try:
        import waste_report
        totals = waste_report.write_run_report(run_dir, results, results_dir)
    except Exception as exc:                           # informative report only: never fails the run
        print(f"Waste report not written: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
    if totals:
        print(waste_report.format_totals_line(totals))
    return totals


def compare_waste(baseline_rows: list[dict], waste: dict, results_dir: Path, label: str) -> str:
    """The waste totals of this run against the baseline run's record (informative, never a gate: never raises)."""
    try:
        import waste_report

        base_run = baseline_rows[0].get("run") if baseline_rows else None
        base = waste_report.run_totals(results_dir / "runs" / base_run) if base_run else None
        return waste_report.compare_totals(base, waste, f"Waste vs {label} ({base_run or '-'})")
    except Exception as exc:                           # informative only: never changes the run's exit code
        return f"Waste vs {label}: not compared ({type(exc).__name__}: {exc})"


def finish_run(args, results: list[dict], run_dir: Path, results_file: Path, selected: set[str] | None) -> int:
    """
    Pass-rate gate, summary.md, waste report (waste.json / waste.md, unless --no-waste-report), record.json,
    baseline comparison; returns the exit code. A missed --gate-pass-rate still writes the summary and prints the
    comparison (they are what explains the failure) and then exits 1.
    """
    ran = [r for r in results if not r.get("skipped")]
    passed = sum(bool(r["passed"]) for r in ran)
    rate_missed = False
    if args.gate_pass_rate is not None and ran:
        rate = passed / len(ran)
        rate_missed = rate < args.gate_pass_rate
        print(f"GATE: pass rate {rate:.0%} {'is below' if rate_missed else 'meets'} {args.gate_pass_rate:.0%}")
    if any(r.get("suite") != "v1" for r in results) or args.repeat > 1:          # an attempt run again: not counted
        summary = format_summary(summarize([r for r in results if not superseded(r)]),
                                 f"Run {run_dir.name} ({args.label or '-'})")
        print("\n" + summary)
        (run_dir / "summary.md").write_text(summary + "\n", encoding="utf-8")
    if any(r.get("gpu_busy") for r in results):
        print("NOTE: other GPU jobs were running during this run: timings are not comparable.")
    record = run_record(results)                       # live record (AR-33 b): latency, tokens, speeds, fingerprint
    waste = None if getattr(args, "no_waste_report", False) else run_waste_report(run_dir, results, results_file.parent)
    if waste:
        record["waste"] = waste                        # T38: the waste totals next to the pass rate
    (run_dir / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n" + format_record(record))
    code = None
    if args.baseline:
        start = (results[0].get("start") if results else None) or "unknown"
        baseline_rows = live_baseline_rows(load_results(results_file), args.baseline, start, exclude_run=run_dir.name)
        code = report_comparison(baseline_rows, results, args, selected)
        if baseline_rows:                              # informative: the per-task gate above decides the exit code
            print("\n" + report_records(baseline_rows, results, f"Live record vs {args.baseline}")[1])
            if waste:
                print("\n" + compare_waste(baseline_rows, waste, results_file.parent, args.baseline))
    if rate_missed:
        return 1
    if args.gate and code is not None:
        return code
    # --gate-pass-rate met: a failed task is no failure
    return 0 if passed == len(ran) or args.gate_pass_rate is not None else 1


if __name__ == "__main__":
    main()
