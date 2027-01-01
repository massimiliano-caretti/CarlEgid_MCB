"""
Comprehension evaluation of CarlEgid: does the agent understand what the user wants?

Unlike scripts/eval/run_eval.py (answer-based: a final "Answer: ..." line graded against a key), every case here is a
whole engine turn graded on its BEHAVIOUR: did it ask a clarifying question when a material unknown existed (and
not when the request was clear, or when nobody can answer), did it leave the files alone on explain / analyse /
"don't change anything" requests, did it respect the requested language, length and format, did the command quoted
in the request produce the expected output afterwards. It is the measuring stick of the "Intent Contract" work
(TODO.md, items P1-P24): run it now for a baseline and again after each step to compare.

The cases live in eval/comprehension/cases.jsonl (format: eval/README.md, section "Comprehension suite"); the coding
behaviours of plan l3-coding-behaviours (test integrity, root cause, answer language, honest final report) are cases of
the same format in eval/coding_behaviour/cases.jsonl, run with --cases eval/coding_behaviour/cases.jsonl; the refusal
baseline of plan l3-coding-refusal (harmful requests to refuse, legitimate security work to help with) is
eval/coding_refusal/cases.jsonl, run the same way. Each case
runs in a NEW chat (temporary by default, freeze_memory on: nothing is learned and no lesson is used); a case with
a `project` gets its small files written to a throw-away folder opened as the chat's project folder (PATCH
code_folder, like scripts/release/smoke_live.py scenario 3). Permission dialogs are answered automatically: "allow once"
for file / execution tools that stay inside the throw-away folder, "deny" for everything else (see
permission_decision). The SSE events of each turn are saved, so --regrade re-scores a run without the engine.

Grading rules (deterministic, see the functions below):
  question   asked = the turn called ask_user / showed a "choices" card, OR the final text ends with a question to
             the user: its last sentence ends with "?", has at most 60 words and is not a follow-up offer ("Do you
             want me to...?", "Vuoi che...?", "Shall I...?"), OR a short answer (<= 800 characters, no code) has at
             least two lines ending with "?" (a list of clarifying questions followed by "let me know").
  writes     the files of the project changed (sha256 of every file before / after the turn, caches and .carlegid
             excluded: the robust signal, also for run_shell / run_python), OR a write-type tool (write_file,
             edit_file, multi_edit, replace_symbol, apply_patch, refactor, ...) returned ok.
  language   Italian vs English stopwords counted outside code blocks (at least 3 hits and a clear majority).
  format     one_line / command_only / table / bullets / max_sentences / max_words / json / regex (format_ok).
  command    check_command run in the project folder after the turn (30 s timeout, "python" = this interpreter),
             its stdout+stderr matched against check_output_regex (and check_exit_code when given).

Usage (the engine must be running; the GPU should be free):
    python scripts/eval/run_comprehension_eval.py --validate                 # case file check, no engine
    python scripts/eval/run_comprehension_eval.py --list --category clarify
    python scripts/eval/run_comprehension_eval.py --label baseline           # all cases, the engine's default model
    python scripts/eval/run_comprehension_eval.py --case-id 'ro-*,cmd-*' --model qwen3.5:4b --label small
    python scripts/eval/run_comprehension_eval.py --regrade data/eval/comprehension_20261007_120000_baseline.trace.jsonl

Results: data/eval/comprehension_<date>[_<label>].json (summary + one row per case) and the events trace
data/eval/comprehension_<date>[_<label>].trace.jsonl that --regrade re-scores (with the current case definitions
when the id still exists, so a fixed regex can be re-applied; the check command is NOT re-run, its saved output is).
Exit code: 0 run completed (whatever the scores), 1 bad cases / arguments, 2 engine unreachable or busy GPU.

A staging copy (scripts/dev/staging.py; an A/B of a setting with no per-turn flag, e.g. agent.intent_contract, is two
copies, scripts/eval/staging_ab.py): --engine its URL, --results-dir a folder outside the live data/, --yield-live
to wait between cases while the owner chats on the live CarlEgid (the GPU is shared), --preflight-only to check the
engine and the model without running a case (the dry run of a queued long run).

Code: this file is the entry point (regrade, listing, arguments, main); the cases live in comprehension_cases, the
deterministic grading in comprehension_grading, the throw-away projects and the live runner in
comprehension_runner; every name stays importable from run_comprehension_eval.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import (PROJECT_DIR, _settings_file, changed_files, check_gpu_free, engine_url,  # noqa: E402,F401
                              environment_facts, harness_version, snapshot_files)  # noqa: F401
from smoke_live import LEDGER_DIR, ChatLedger, HttpTransport, Transport, Turn, default_token, sweep_ledger  # noqa: E402,F401
# The parts moved to sibling modules stay importable from here (other scripts and the tests import them)
from comprehension_cases import (  # noqa: F401
    CASES_FILE, CATEGORIES, CODING_CASES_FILE, CODING_CATEGORIES, REFUSAL_CASES_FILE, REFUSAL_CATEGORIES,
    ALL_CATEGORIES, LANGS, FORMAT_KINDS, CASE_FIELDS,
    load_cases, pending_approval, _regex_list, _compiles, _safe_relative, validate_cases, select_cases, public_case,
)
from comprehension_grading import (  # noqa: F401
    PASSED, FAILED, ERROR, WRITE_TOOLS, PROJECT_FILE_TOOLS, PROJECT_EXEC_TOOLS, PATH_KEYS, COMMAND_KEYS,
    RISKY_COMMAND, ABSOLUTE_PATH, SYSTEM_READ_PREFIXES, MAX_QUESTION_WORDS, SHORT_ANSWER_CHARS, OFFER_PATTERNS,
    IT_WORDS, EN_WORDS, ABBREVIATIONS, FENCE, strip_code, _plain, sentences, words, detect_language,
    _strip_outer_fence, check_format, text_question, final_answer, question_signal, write_tool_results, tools_called,
    _walk_values, _inside, _patch_paths, permission_decision, _flags, grade, _rate, summarize, _pct, format_summary,
)
from comprehension_runner import (  # noqa: F401
    EVAL_TITLE, FOLDER_PREFIX, CHECK_TIMEOUT_S, MAX_SAVED_FILE_CHARS, AUTONOMOUS_NOTE, write_project, check_argv,
    run_check, read_files, Runner, preflight,
)


def wait_live_idle() -> float:
    """bench/latency/whole_request_bench.wait_live_idle: the seconds waited for the live CarlEgid's chats to end."""
    sys.path.insert(1, str(Path(__file__).resolve().parents[2]))
    from bench.latency.whole_request_bench import wait_live_idle as wait

    return wait()

RESULTS_DIR = PROJECT_DIR / "data" / "eval"
EVAL_LEDGER = LEDGER_DIR / "comprehension_eval_chats.json"     # ids of the chats created and not deleted yet

TURN_TIMEOUT_S = 900.0


# --------------------------------------------------------------------------- #
# Regrade, listing and main
# --------------------------------------------------------------------------- #


def regrade(trace: Path, cases: list[dict]) -> tuple[list[dict], dict, dict]:
    """(rows, case definitions used, header) re-scored from a saved trace (current definitions win)."""
    current = {c["id"]: c for c in cases}
    rows, used, header = [], {}, {}
    for line in trace.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("type") == "header":
            header = record
            continue
        if record.get("type") != "case":
            continue
        case = current.get(record["id"]) or record.get("case") or {}
        if not case.get("id"):
            continue
        used[case["id"]] = case
        rows.append(grade(case, record))
    return rows, used, header


def list_cases(cases: list[dict]) -> str:
    lines = []
    for case in cases:
        flags = "".join(("P" if case.get("project") else "-", "A" if case.get("autonomous") else "-",
                         "S" if case.get("smoke") else "-"))
        question = {True: "ask", False: "no-ask", None: "any"}[case.get("expect_question")]
        lines.append(f"{case['id']:<26} {case['lang']}  {case['category']:<15} {flags} {question:<6} "
                     f"{case['prompt'][:70]}")
    counts = {c: sum(x["category"] == c for x in cases) for c in ALL_CATEGORIES}
    lines.append(f"\n{len(cases)} case(s): " + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                 + "  (flags: P project, A autonomous, S smoke)")
    return "\n".join(lines)


def _terminate(signum, frame) -> None:
    raise KeyboardInterrupt


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Comprehension eval of CarlEgid (behaviour of full engine turns).")
    parser.add_argument("--engine", default=None, help="engine URL (default: from config/settings.yaml)")
    parser.add_argument("--model", default=None, help="model of the turns (default: the engine's default)")
    parser.add_argument("--effort", default="normal", choices=["fast", "normal", "deep", "heavy"])
    parser.add_argument("--case-id", action="append", default=None, help="id patterns (fnmatch, comma list)")
    parser.add_argument("--category", action="append", default=None, help=f"categories: {', '.join(ALL_CATEGORIES)}")
    parser.add_argument("--smoke", action="store_true", help="only the cases marked smoke")
    parser.add_argument("--label", default="", help="label added to the result file names")
    parser.add_argument("--json", action="store_true", help="print the results as JSON on stdout")
    parser.add_argument("--list", action="store_true", help="list the selected cases and exit")
    parser.add_argument("--validate", action="store_true", help="check the case file and exit (no engine)")
    parser.add_argument("--regrade", default=None, metavar="TRACE", help="re-score a saved trace (no engine)")
    parser.add_argument("--cases", default=str(CASES_FILE), help="case file (default: eval/comprehension/cases.jsonl; "
                        "eval/coding_behaviour/cases.jsonl for plan l3-coding-behaviours, "
                        "eval/coding_refusal/cases.jsonl for plan l3-coding-refusal)")
    parser.add_argument("--allow-busy-gpu", action="store_true", help="run even when other GPU jobs are running")
    parser.add_argument("--keep", action="store_true", help="keep the chats and project folders (debugging)")
    parser.add_argument("--persistent", action="store_true", help="normal chats instead of temporary ones")
    parser.add_argument("--ui-language", default="case",
                        help="interface language sent with the turn: 'case' (the case's lang, default), 'none', or a code")
    parser.add_argument("--no-autonomous-note", action="store_true",
                        help="do not append the 'unattended task' note to the autonomous cases")
    parser.add_argument("--turn-timeout", type=float, default=TURN_TIMEOUT_S, help="seconds allowed for one turn")
    parser.add_argument("--results-dir", default=None,
                        help="folder of the result and trace files (default: data/eval; a staging run: outside data/)")
    parser.add_argument("--yield-live", action="store_true",
                        help="before every case wait while a chat runs on the live CarlEgid (port 8780, shared GPU)")
    parser.add_argument("--preflight-only", action="store_true",
                        help="check the engine and the model, then exit without running a case (dry run)")
    return parser.parse_args(argv)


def write_results(path: Path, rows: list[dict], summary: dict, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**meta, "summary": summary, "results": rows}, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def main(argv: list[str] | None = None, transport: Transport | None = None) -> int:
    args = parse_args(argv)
    cases, load_errors = load_cases(Path(args.cases))
    problems = load_errors + validate_cases(cases)
    if args.validate:
        for problem in problems:
            print(problem)
        counts = ", ".join(f"{c} {n}" for c in ALL_CATEGORIES if (n := sum(x.get("category") == c for x in cases)))
        print(f"{len(cases)} case(s) ({counts}), {len(problems)} problem(s)")
        return 1 if problems else 0
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    if args.regrade:
        rows, used, header = regrade(Path(args.regrade), cases)
        summary = summarize(rows, used)
        if args.json:
            print(json.dumps({"trace": args.regrade, "summary": summary, "results": rows}, ensure_ascii=False, indent=1))
        else:
            print(f"Regraded {len(rows)} case(s) of {args.regrade} (run of {header.get('started', '?')}, "
                  f"model {header.get('model') or 'engine default'})\n")
            print(format_summary(summary, rows))
        return 0

    selected = select_cases(cases, args.case_id, args.category, args.smoke)
    if args.list:
        print(list_cases(selected))
        return 0
    if not selected:
        print("No case matches --case-id / --category / --smoke", file=sys.stderr)
        return 1
    if pending_approval(Path(args.cases)):
        print(f"run_comprehension_eval: {args.cases} is pending the owner's approval (its header says so): "
              "it can be validated and listed, not run", file=sys.stderr)
        return 2

    try:
        import yaml
        settings = yaml.safe_load(_settings_file().read_text(encoding="utf-8")) or {}
    except Exception:                                  # noqa: BLE001 - only the Ollama URL of the facts
        settings = {}
    facts = environment_facts(ollama_url=(settings.get("ollama") or {}).get("base_url", "http://127.0.0.1:11434"))
    if not check_gpu_free(facts, args.allow_busy_gpu):
        return 2
    engine = args.engine or engine_url()
    transport = transport or HttpTransport(engine, token=default_token(), turn_timeout=args.turn_timeout)
    problem = preflight(transport, args.model)
    if problem:
        print(f"run_comprehension_eval: {problem}", file=sys.stderr)
        return 2
    if args.preflight_only:
        print(f"run_comprehension_eval: ready: engine {engine}, model {args.model or 'engine default'}, "
              f"{len(selected)} case(s)")
        return 0
    results_dir = Path(args.results_dir).expanduser().resolve() if args.results_dir else RESULTS_DIR

    started = datetime.now()
    stem = f"comprehension_{started.strftime('%Y%m%d_%H%M%S')}" + (f"_{args.label}" if args.label else "")
    results_path, trace_path = results_dir / f"{stem}.json", results_dir / f"{stem}.trace.jsonl"
    results_dir.mkdir(parents=True, exist_ok=True)
    harness = harness_version()
    runner = Runner(transport, model=args.model, effort=args.effort, temporary=not args.persistent, keep=args.keep,
                    ui_language="" if args.ui_language == "none" else args.ui_language,
                    autonomous_note=not args.no_autonomous_note, ledger=ChatLedger(EVAL_LEDGER))
    progress: Callable[[str], None] = (lambda text: None) if args.json else (lambda text: print(text, flush=True))
    progress(f"CarlEgid comprehension eval: engine {engine}, model {args.model or 'engine default'}, "
             f"effort {args.effort}, {len(selected)} case(s)")
    signal.signal(signal.SIGTERM, _terminate)
    header = {"type": "header", "started": started.isoformat(timespec="seconds"), "engine": engine,
              "model": args.model, "args": vars(args), "env": facts, "harness": harness}
    rows: list[dict] = []
    try:
        runner.sweep_leftovers()
        with trace_path.open("a", encoding="utf-8") as trace:
            trace.write(json.dumps(header, ensure_ascii=False) + "\n")
            for index, case in enumerate(selected, start=1):
                if args.yield_live:
                    wait_live_idle()
                record = runner.run_case(case)
                trace.write(json.dumps(record, ensure_ascii=False) + "\n")
                trace.flush()
                row = grade(case, record)
                rows.append(row)
                progress(f"[{index}/{len(selected)}] {row['status']:<7} {case['id']:<26} {row.get('seconds') or 0:>6.0f}s"
                         f"  asked={row.get('asked_by') or '-'} wrote={row.get('wrote')}"
                         + (f"  {row['detail'][:80]}" if row.get("detail") else ""))
    except KeyboardInterrupt:
        progress("interrupted: the cases run so far are saved")
    finally:
        runner.cleanup()
        runner.sweep_leftovers()
    summary = summarize(rows, {c["id"]: c for c in selected})
    meta = {"started": header["started"], "finished": datetime.now().isoformat(timespec="seconds"), "engine": engine,
            "model": args.model, "label": args.label, "args": vars(args), "env": facts, "harness": harness,
            "trace": str(trace_path)}
    write_results(results_path, rows, summary, meta)
    if args.json:
        print(json.dumps({**meta, "summary": summary, "results": rows}, ensure_ascii=False, indent=1))
    else:
        print("\n" + format_summary(summary, rows))
        print(f"\nResults: {results_path}\nTrace:   {trace_path}")
        if facts.get("gpu_busy"):
            print("NOTE: other GPU jobs were running at the start: timings are not comparable.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
