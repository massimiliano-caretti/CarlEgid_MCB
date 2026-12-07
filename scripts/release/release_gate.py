"""
Release gate (To-do list 3, M1): one command that runs every suite against a baseline and says whether CarlEgid
may be released.

    python scripts/release/release_gate.py --baseline before --label candidate
    python scripts/release/release_gate.py --baseline before --label candidate --only rag      # one suite
    python scripts/release/release_gate.py --baseline before --label candidate --dry-run      # the commands only

Suites (each one records its runs under --label and compares with --baseline, refusing other hardware):
  coding   scripts/bench/run_coding_bench.py --suite v2 --repeat 3 --baseline B --gate   (per-task regressions)
  rag      scripts/bench/run_rag_bench.py --baseline B --gate                            (retrieval / answer quality)
  eval     scripts/eval/run_eval.py --baseline B --gate                                 (capability pass rate)

On top of the per-task gate of the coding bench, the gate checks the whole coding run against the baseline run:
pass rate, median seconds per task, peak RAM and VRAM (scripts/bench/bench_gate.py: relative limits with absolute
floors, the same on any machine), the live record (AR-33 b, scripts/bench/bench_run_record.py: time to first token
median / p95, seconds per turn p50 / p95, prompt and prefill tokens per turn, prefill and generation tokens/s), and
its SECURITY: a task marked INVALID (the agent escaped its copy), a protected file touched, or a secret added by the
agent's diff fails the gate whatever the scores. Cold and warm runs are kept apart (--cold: the candidate starts
with the model unloaded and is compared with a cold baseline run); a baseline measured on another setup (model
digest, quantisation, num_ctx, Ollama version, GPU driver...: scripts/bench/bench_fingerprint.py) is NOT COMPARABLE,
never a regression.

Exit code: 0 every suite passed; 1 a regression or a security failure; 2 a suite could not be compared (no
baseline, other hardware or setup, a suite that did not run). The report is also written to
data/bench/release_gate/<label>.md.
"""

from __future__ import annotations

import argparse
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR / "bench") not in sys.path:      # bench_gate, bench_identity, run_coding_bench
    sys.path.insert(0, str(SCRIPTS_DIR / "bench"))

from bench_gate import Limits, compare_metrics, format_rows, gate_code  # noqa: E402
from bench_identity import fingerprint_problem, secret_hits_in_diff  # noqa: E402
from bench_run_record import baseline_rows, comparability, compare_records, format_record, run_record  # noqa: E402

SUITES = ("coding", "rag", "eval")
CODING_RESULTS = PROJECT_DIR / "data" / "bench"
REPORT_DIR = PROJECT_DIR / "data" / "bench" / "release_gate"
PASS, REGRESSION, REFUSED, NOT_COMPARABLE = "pass", "regression", "refused", "not comparable"
RUN_KINDS = {"pass_rate": "quality", "median_seconds": "time", "peak_ram_mb": "resource", "peak_vram_mb": "resource"}


def commands(args) -> dict[str, list[str]]:
    """The command of each selected suite."""
    python = sys.executable
    common = ["--label", args.label, "--baseline", args.baseline, "--gate"]
    coding = [python, str(SCRIPTS_DIR / "bench" / "run_coding_bench.py"), "--suite", args.coding_suite, "--repeat", str(args.repeat),
              *common]
    evaluation = [python, str(SCRIPTS_DIR / "eval" / "run_eval.py"), "--suite", args.eval_suite, *common]
    if args.model:
        coding += ["--model", args.model]
        evaluation += ["--model", args.model]
    if args.engine:
        coding += ["--engine", args.engine]
        evaluation += ["--engine", args.engine]
    if args.cold:
        coding += ["--cold"]
    rag = [python, str(SCRIPTS_DIR / "bench" / "run_rag_bench.py"), *common]
    if args.embedding_model:
        rag += ["--embedding-model", args.embedding_model]
    every = {"coding": coding, "rag": rag, "eval": evaluation}
    return {name: every[name] for name in SUITES if name in args.only}


def run_command(command: list[str]) -> int:
    print("$ " + " ".join(command), flush=True)
    return subprocess.run(command, cwd=PROJECT_DIR).returncode


def status_of(code: int) -> str:
    return PASS if code == 0 else REGRESSION if code == 1 else REFUSED


# --------------------------------------------------------------------------- #
# Whole-run checks of the coding bench
# --------------------------------------------------------------------------- #

def run_numbers(rows: list[dict]) -> dict:
    ran = [r for r in rows if not r.get("skipped")]
    numbers: dict = {}
    if ran:
        numbers["pass_rate"] = round(sum(bool(r.get("passed")) for r in ran) / len(ran), 4)
        seconds = [r["seconds"] for r in ran if isinstance(r.get("seconds"), (int, float))]
        if seconds:
            numbers["median_seconds"] = statistics.median(seconds)
    for name in ("peak_ram_mb", "peak_vram_mb"):
        values = [r[name] for r in ran if isinstance(r.get(name), (int, float))]
        if values:
            numbers[name] = max(values)
    return numbers


def security_problems(rows: list[dict], results_dir: Path = CODING_RESULTS) -> list[str]:
    """INVALID tasks, protected files touched, secrets added by the agent's diff (each task row of the run)."""
    problems = []
    for row in rows:
        task = row.get("task") or "?"
        if row.get("invalid"):
            problems.append(f"{task}: INVALID ({row['invalid']})")
        if row.get("protected_violations"):
            problems.append(f"{task}: protected files touched: {', '.join(row['protected_violations'][:5])}")
        artifacts = row.get("artifacts")
        if artifacts:
            diff = Path(artifacts) if Path(artifacts).is_absolute() else results_dir / artifacts
            try:
                text = (diff / "changes.diff").read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            for hit in secret_hits_in_diff(text):
                problems.append(f"{task}: secret added in {hit['file']} ({hit['rule']}, {hit['masked']})")
    return problems


def coding_checks(label: str, baseline: str, results_dir: Path = CODING_RESULTS,
                  limits: Limits | None = None) -> tuple[str, str]:
    """
    (status, report) of the whole coding run: comparable, no run-level regression, no security failure. Another
    setup (fingerprint) or a cold run against a warm one: NOT_COMPARABLE, every metric shown and none judged.
    """
    from run_coding_bench import latest_run_rows, load_results

    rows = load_results(results_dir / "results.jsonl")
    current = latest_run_rows(rows, label)
    if not current:
        return REFUSED, f"no coding run labelled '{label}'"
    base = baseline_rows(rows, baseline, current[0].get("start") or "unknown", exclude_run=current[0].get("run"))
    if not base:
        return REFUSED, f"no coding run labelled '{baseline}'"
    problem = fingerprint_problem(base[0].get("hardware"), current[0].get("hardware"))
    if problem:
        return REFUSED, f"comparison refused: {problem}"
    base_record, current_record = run_record(base), run_record(current)
    comparable, notes = comparability(base_record, current_record)
    compared = compare_metrics(run_numbers(base), run_numbers(current), RUN_KINDS, limits, comparable=comparable)
    compared += compare_records(base_record, current_record, limits)[0]
    title = f"Coding run: {label} ({current[0].get('run')}) vs {baseline} ({base[0].get('run')})"
    report = "\n".join([format_record(base_record), format_record(current_record), *notes, format_rows(compared, title)])
    security = security_problems(current, results_dir)
    if security:
        report += "\nSECURITY:\n" + "\n".join(f"  - {line}" for line in security)
    if security or gate_code(compared):
        return REGRESSION, report
    return (PASS if comparable else NOT_COMPARABLE), report


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None, runner=run_command, results_dir: Path = CODING_RESULTS,
         report_dir: Path = REPORT_DIR) -> int:
    parser = argparse.ArgumentParser(description="Release gate: every suite against a baseline")
    parser.add_argument("--baseline", required=True, help="label of the baseline runs (the same in every suite)")
    parser.add_argument("--label", default=f"gate-{datetime.now():%Y%m%d-%H%M}", help="label of these runs")
    parser.add_argument("--only", action="append", choices=SUITES, help="run only these suites (repeatable)")
    parser.add_argument("--coding-suite", default="v2")
    parser.add_argument("--repeat", type=int, default=3, help="coding bench repetitions (variance)")
    parser.add_argument("--eval-suite", default="all")
    parser.add_argument("--model", help="model of the coding bench and the eval (default: auto)")
    parser.add_argument("--embedding-model", help="RAG bench with a real embedding model (default: offline embedder)")
    parser.add_argument("--engine", help="engine URL for the coding bench and the eval (a staging one)")
    parser.add_argument("--cold", action="store_true", help="coding bench: unload the model first (a cold run)")
    parser.add_argument("--dry-run", action="store_true", help="print the commands and exit")
    args = parser.parse_args(argv)
    args.only = args.only or list(SUITES)
    planned = commands(args)
    if args.dry_run:
        for command in planned.values():
            print(" ".join(command))
        return 0
    results: list[tuple[str, str, str]] = []
    for name, command in planned.items():
        code = runner(command)
        status = status_of(code)
        detail = f"exit code {code}"
        if name == "coding" and status != REFUSED:
            whole, report = coding_checks(args.label, args.baseline, results_dir)
            print("\n" + report)
            if whole != PASS:
                status = whole if status == PASS or whole in (REFUSED, NOT_COMPARABLE) else status
            detail += "; whole run: " + whole
        results.append((name, status, detail))
    lines = [f"# Release gate {args.label} vs {args.baseline}", "", "| Suite | Status | Detail |", "|---|---|---|"]
    lines += [f"| {name} | {status.upper()} | {detail} |" for name, status, detail in results]
    verdict = (2 if any(s in (REFUSED, NOT_COMPARABLE) for _, s, _ in results) else
               1 if any(s != PASS for _, s, _ in results) else 0)
    lines += ["", {0: "RELEASE: every suite passed.", 1: "NO RELEASE: regression or security failure.",
                   2: "NO RELEASE: a suite could not be compared (baseline, hardware, setup or run missing)."}[verdict]]
    text = "\n".join(lines) + "\n"
    print("\n" + text)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / f"{args.label}.md").write_text(text, encoding="utf-8")
    return verdict


if __name__ == "__main__":
    sys.exit(main())
