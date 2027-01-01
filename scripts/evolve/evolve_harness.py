"""
Offline harness self-improvement (DGM-style, safe): tries VARIANTS of CarlEgid's harness settings on the coding bench
and proposes the winners. Variants are data, never code rewriting.

What varies: the whitelisted knobs of bench/harness_knobs.yaml (recitation interval, edit format, verification
level, best-of-N, Agentless safe mode, spec inference, coding temperature / top_p, few-shot examples, model-family
profiles, an alternative CODING_MODE fragment from config/coding_prompt_fragments.yaml). Every knob maps to one
setting of ALLOWED_SETTINGS (evolve_harness_variants.py): permissions, sandbox, network and security settings can
never be tuned.

How a variant runs: a STAGING engine (its own ports and a fresh data folder, chat channels and editor completion
off) is started with the current configuration (settings.yaml + settings.local.yaml) plus the variant's overlay;
scripts/bench/run_coding_bench.py runs the selected tasks against it (freeze_memory always on; the bench refuses a busy
GPU unless --allow-busy-gpu) and the staging engine is stopped again. The live engine is never touched.
The staging engine (StagingBenchRunner.staging_engine) runs with CARLEGID_STAGING=1 and never inherits a `staging`
section of the live configuration; scripts/evolve/evolve_comprehension.py reuses it (and this search) for the comprehension
prompts, whose texts reach only a staging engine (staging.prompt_overrides, engine/agents/prompts/prompt_overrides.py).

Search: a small evolutionary loop. Generation 0 = single/double-knob mutations of the baseline; every generation is
ranked by successive halving (all candidates with few repeats, the best 1/eta get more repeats, ...; the baseline
is measured at every rung); the survivors are mutated / crossed over into the next generation. Budget: total task
runs (--max-task-runs) and wall time of this invocation (--max-hours); when it runs out the search stops cleanly.
Resumable: every task run is recorded in data/evolve/<session>/evaluations.jsonl and the search is deterministic
(seeded), so running the same command again reuses the recorded runs and continues where it stopped.

Statistical guard: the best variant is compared with the baseline by a paired two-level bootstrap (tasks, then
repeats within a task). It is proposed only when
  better   the confidence interval of the pass-rate difference is above 0, or
  faster   pass rate not lower (mean difference >= 0, interval above -pass_tolerance) and the interval of the time
           ratio below 1 - min_speedup,
and only with at least --min-adopt-repeats repeats on both sides. Anything else: "no gain" / "worse" /
"insufficient data", and nothing is proposed.

Adoption is NEVER automatic. The run writes data/evolve/<session>/report.md (pass rate, variance across repeats,
time, tokens, confidence intervals, verdicts) and, when a variant wins, proposal.yaml (the settings overlay) and
settings.local.diff (what config/settings.local.yaml would become). The user applies it by hand, or with
    python scripts/evolve/evolve_harness.py --session NAME --apply
which writes config/settings.local.yaml after a timestamped backup (comments of that file are not preserved).

Usage (CarlEgid should be idle: the staging engine shares Ollama and the GPU):
    python scripts/evolve/evolve_harness.py --list-knobs
    python scripts/evolve/evolve_harness.py --suite v2 --category bugfix_multi --model qwen3-coder:30b --dry-run
    python scripts/evolve/evolve_harness.py --session s1 --suite v2 --task 03 --task 07 --model qwen3-coder:30b \\
        --population 6 --generations 2 --max-repeats 4 --max-task-runs 300 --max-hours 10
    python scripts/evolve/evolve_harness.py --session s1 ...same options...       # resume after a stop / budget end
    python scripts/evolve/evolve_harness.py --session s1 --report-only            # rebuild the report from the records
    python scripts/evolve/evolve_harness.py --session s1 --apply                  # adopt the proposal (backup first)
    python scripts/evolve/evolve_harness.py --knob verification --knob coding_temperature ...   # only some knobs
    python scripts/evolve/evolve_harness.py --suite swebench --limit 10 --bench-arg=--swebench-data=data/bench/swebench/v.jsonl

Code: this file is the entry point (task selection, cost estimate, arguments, main); the knobs, variants and records
live in evolve_harness_variants, the statistics, report and proposal in evolve_harness_stats, the staging bench
runner and the search in evolve_harness_search; every name stays importable from evolve_harness.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # noqa: F401  (tests patch evolve_harness.subprocess)
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
from engine.core.settings import load_raw_config, local_config_path, merge_config   # noqa: E402,F401
# The parts moved to sibling modules stay importable from here (other scripts and the tests import them)
from evolve_harness_variants import (  # noqa: F401
    KNOBS_FILE, FRAGMENTS_FILE, BASE, DEFAULT_RUN_SECONDS, ALLOWED_SETTINGS, Knob, get_path, set_path, load_knobs,
    base_values, variant_id, overlay_of, describe, mutate, crossover, _tokens, Store,
)
from evolve_harness_stats import (  # noqa: F401
    _by_task, summarize, score, _percentile, bootstrap_compare, verdict, ADOPTABLE, _pct, _num, evaluate_variants,
    pick_winner, proposal_diff, write_report, apply_proposal, _leaf_paths,
)
from evolve_harness_search import (  # noqa: F401
    BENCH_SCRIPT, ENGINE_START_TIMEOUT_S, ENGINE_STOP_TIMEOUT_S, STAGING_ENV, STAGING_OFF, BudgetExhausted,
    BenchRefused, BenchRunner, free_port, staging_config, engine_python, _port_open, StagingBenchRunner, Budget,
    SearchConfig, Evolver,
)

EVOLVE_DIR = PROJECT_DIR / "data" / "evolve"

# Bench options the search sets itself (or that would break comparability / the memory freeze)
RESERVED_BENCH_ARGS = ("--repeat", "--label", "--engine", "--results-dir", "--no-freeze-memory", "--raw",
                       "--compare-tool", "--compare-only", "--summary-only", "--check-only", "--list", "--baseline",
                       "--gate", "--allow-busy-gpu", "--suite", "--model", "--effort", "--task", "--category",
                       "--limit")


# --------------------------------------------------------------------------- #
# Command line and main
# --------------------------------------------------------------------------- #

def bench_arguments(args) -> list[str]:
    """The run_coding_bench.py options of the task selection (the search adds repeats, label, engine...)."""
    for extra in args.bench_arg:
        if extra.split("=", 1)[0] in RESERVED_BENCH_ARGS:
            raise ValueError(f"--bench-arg {extra}: set by the search itself or not allowed")
    command = ["--suite", args.suite, "--model", args.model, "--effort", args.effort]
    for task in args.task:
        command += ["--task", task]
    for category in args.category:
        command += ["--category", category]
    if args.limit:
        command += ["--limit", str(args.limit)]
    return command + list(args.bench_arg)


def estimate_task_count(args) -> int:
    """Selected v1 / v2 tasks (0 = unknown: external suites are counted after their first run)."""
    if args.suite in ("swebench", "polyglot"):
        return args.limit or 0
    try:
        sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))
        import run_coding_bench as rcb
        if args.suite == "v1":
            return len([p for p in rcb.TASKS_DIR.iterdir()
                        if p.is_dir() and (not args.task or any(p.name.startswith(t) for t in args.task))])
        return len(rcb.load_tasks(args.suite, list(args.task), args.category))
    except Exception:
        return 0


def max_cost(search: SearchConfig, task_count: int) -> int:
    """Upper bound of the task runs of the whole search (every candidate reaching every rung)."""
    rungs, repeats = [], search.min_repeats
    while True:
        rungs.append(min(repeats, search.max_repeats))
        if repeats >= search.max_repeats:
            break
        repeats *= search.eta
    alive, total = search.population, 0
    for _ in range(search.generations):
        total += alive * rungs[-1]                 # loose bound: every candidate to the top rung
    return (total + rungs[-1]) * max(task_count, 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline harness self-improvement on the coding bench "
                                                 "(proposes settings; never adopts them by itself)")
    parser.add_argument("--session", help="name of the session folder data/evolve/<session> (resume = same name)")
    parser.add_argument("--suite", default="v2", choices=("v1", "v2", "all", "swebench", "polyglot"))
    parser.add_argument("--task", action="append", default=[], metavar="ID")
    parser.add_argument("--category", action="append", default=[])
    parser.add_argument("--limit", type=int, default=0, help="swebench / polyglot: at most N tasks")
    parser.add_argument("--model", default="auto")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep", "heavy", "auto"))
    parser.add_argument("--bench-arg", action="append", default=[], metavar="ARG",
                        help="extra run_coding_bench.py option, e.g. --bench-arg=--swebench-data=FILE (repeatable)")
    parser.add_argument("--knob", action="append", default=[], help="tune only these knobs (default: all)")
    parser.add_argument("--knobs-file", default=str(KNOBS_FILE))
    parser.add_argument("--population", type=int, default=6)
    parser.add_argument("--generations", type=int, default=2)
    parser.add_argument("--eta", type=int, default=2, help="successive halving: keep 1/eta at each rung")
    parser.add_argument("--min-repeats", type=int, default=1)
    parser.add_argument("--max-repeats", type=int, default=4)
    parser.add_argument("--max-changes", type=int, default=2, help="knobs changed by one mutation at most")
    parser.add_argument("--max-task-runs", type=int, default=200, help="budget: task runs of the session in total")
    parser.add_argument("--max-hours", type=float, default=8.0, help="budget: wall time of this invocation")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--bootstrap", type=int, default=2000, help="bootstrap samples")
    parser.add_argument("--min-adopt-repeats", type=int, default=2)
    parser.add_argument("--pass-tolerance", type=float, default=0.05)
    parser.add_argument("--min-speedup", type=float, default=0.10)
    parser.add_argument("--allow-busy-gpu", action="store_true", help="passed to the bench (timings not comparable)")
    parser.add_argument("--keep-staging", action="store_true", help="keep the staging data folders")
    parser.add_argument("--list-knobs", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="show the plan and the budget, run nothing")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report from the records")
    parser.add_argument("--apply", action="store_true", help="write the session's proposal into settings.local.yaml")
    return parser


def _config_file() -> Path:
    return Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_DIR / "config" / "settings.yaml")


def main(argv: list[str] | None = None, runner_factory: Callable[..., BenchRunner] | None = None,
         evolve_dir: Path = EVOLVE_DIR) -> int:
    args = build_parser().parse_args(argv)
    config_file = _config_file()
    local_file = local_config_path(config_file)
    try:
        knobs = load_knobs(Path(args.knobs_file), only=args.knob or None)
    except (OSError, ValueError) as exc:
        print(f"Knobs: {exc}", file=sys.stderr)
        return 2
    config = load_raw_config(config_file)
    base = base_values(config, knobs)
    if args.list_knobs:
        for name, knob in knobs.items():
            print(f"{name:24} {knob.setting:36} current={json.dumps(base[name])} values={json.dumps(list(knob.values))}")
        return 0
    if args.apply:
        if not args.session:
            print("--apply needs --session", file=sys.stderr)
            return 2
        try:
            apply_proposal(evolve_dir / args.session, local_file)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0
    if args.min_repeats < 1 or args.max_repeats < args.min_repeats or args.eta < 2 or args.population < 1:
        print("Invalid search settings (min-repeats >= 1, max-repeats >= min-repeats, eta >= 2)", file=sys.stderr)
        return 2
    try:
        bench_args = bench_arguments(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    search = SearchConfig(args.population, args.generations, args.eta, args.min_repeats, args.max_repeats,
                          args.max_changes, args.seed)
    guard = {"samples": args.bootstrap, "confidence": args.confidence, "seed": args.seed,
             "min_repeats": args.min_adopt_repeats, "pass_tolerance": args.pass_tolerance,
             "min_speedup": args.min_speedup}
    task_count = estimate_task_count(args)
    session = args.session or datetime.now().strftime("%Y%m%d_%H%M%S")
    fingerprint = {"bench_args": bench_args, "knobs": {n: [k.setting, list(k.values)] for n, k in knobs.items()},
                   "base": base,       # more generations or a bigger budget may extend a session: not part of it
                   "search": {k: v for k, v in vars(search).items() if k != "generations"}}

    if args.dry_run:
        store_view = Store.__new__(Store)                 # nothing written: an in-memory store
        store_view.folder, store_view.state, store_view.records = evolve_dir / session, {}, []
        store_view.save_state = lambda: None               # type: ignore[method-assign]
        evolver = Evolver(store_view, knobs, base, None, search, Budget(args.max_task_runs, args.max_hours, task_count))
        print(f"Session {session}: bench {' '.join(bench_args)}; {task_count or 'unknown number of'} task(s)")
        print("Baseline: " + describe(base))
        print("Generation 1 candidates:")
        for vid in evolver.initial_population():
            print(f"  {vid}: {describe(evolver.variants[vid])}")
        print(f"Upper bound of the task runs: {max_cost(search, task_count)} (budget {args.max_task_runs}); "
              f"time budget {args.max_hours} h")
        return 0

    store = Store(evolve_dir / session)
    saved = store.state.get("search")
    if saved and saved != json.loads(json.dumps(fingerprint, default=str)) and not args.report_only:
        print(f"Session {session} was started with other settings (tasks, knobs, baseline or search): "
              "use a new --session to compare different setups", file=sys.stderr)
        return 2
    if not saved:
        store.state["search"] = json.loads(json.dumps(fingerprint, default=str))
        store.state["created"] = datetime.now().isoformat(timespec="seconds")
        store.save_state()
    stopped = ""
    evolver = Evolver(store, knobs, base, None, search, Budget(args.max_task_runs, args.max_hours, task_count))
    if not args.report_only:
        if runner_factory is None:
            sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))
            import run_coding_bench as rcb                 # GPU-busy refusal before anything starts
            ollama = (config.get("ollama") or {}).get("base_url")
            if not rcb.check_gpu_free(rcb.environment_facts(ollama_url=ollama), args.allow_busy_gpu):
                return 2
            live_port = int((config.get("server") or {}).get("engine_port") or 0)
            if live_port and _port_open(live_port):
                print(f"NOTE: the live engine is running on port {live_port}: the staging engines share Ollama and the "
                      "GPU with it, so nobody should use CarlEgid during the search.")
            runner = StagingBenchRunner(store.folder, config_file, bench_args, args.allow_busy_gpu, args.keep_staging)
        else:
            runner = runner_factory(store=store, bench_args=bench_args)
        evolver.runner = runner
        try:
            evolver.run()
        except BenchRefused as exc:
            stopped = str(exc)
            print(f"Stopped: {exc}", file=sys.stderr)
        stopped = stopped or evolver.stopped
    lines = evaluate_variants(store, evolver.variants, guard)
    winner = write_report(store, lines, knobs, base, guard, local_file, stopped)
    print(f"Report: {store.folder / 'report.md'}")
    if winner:
        print(f"Proposal: {winner['id']} ({describe(winner['changes'])}) is {winner['verdict']}: "
              f"see {store.folder / 'proposal.yaml'}; apply with --session {session} --apply")
    else:
        print("No variant beats the baseline beyond the noise.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
