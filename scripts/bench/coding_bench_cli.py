"""
Command line of the coding benchmark (scripts/bench/run_coding_bench.py).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import bench_external as ext
from coding_bench_results import INVESTIGATE_PCT, REGRESSION_PCT, TIME_FLOOR_S, TIME_MIN_REPEATS
from coding_bench_tasks import CATEGORIES, EXTERNAL_SUITES, SUITES, SWEBENCH_BUDGET_S


def ab_turn_options(args: argparse.Namespace) -> dict:
    """RunOptions fields of the tool-count (I217 M0 e), best-of-N budget (F113b) and lean coding mode (G2.1) arms; None
    = the engine's setting."""
    best = None if args.best_of_n is None else 0 if args.best_of_n == "off" else int(args.best_of_n)
    return {"tool_extras": args.tool_extras, "best_of_n": best, "best_of_n_budget": args.best_of_n_budget,
            "coding_lean_mode": args.coding_lean_mode}


def build_parser() -> argparse.ArgumentParser:
    # allow_abbrev=False: "--gate" must never be read as an abbreviation of --gate-pass-rate (or the reverse)
    parser = argparse.ArgumentParser(description="CarlEgid coding benchmark", allow_abbrev=False)
    parser.add_argument("tasks", nargs="*", help="prefixes of the tasks to run (default: all)")
    parser.add_argument("--suite", choices=(*SUITES, "all", *EXTERNAL_SUITES), default="v1",
                        help="v1 = the 8 original tasks (default), v2 = the realistic suite, all = both; micro = 8 tiny "
                             "tasks (300 s each) to iterate on the harness quickly; swebench / "
                             "polyglot = standard benchmarks from a local copy (scripts/bench/bench_external.py)")
    parser.add_argument("--task", action="append", default=[], metavar="ID",
                        help="task id prefix or key (v2/07...); repeatable, same as the positional prefixes")
    parser.add_argument("--category", action="append", default=[], help=f"v2 category ({', '.join(CATEGORIES)}); repeatable")
    parser.add_argument("--repeat", type=int, default=1, help="run every task N times (variance)")
    parser.add_argument("--model", default="auto")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep", "heavy", "auto"),
                        help="effort of the turn (v2 tasks; v1 keeps the engine default)")
    parser.add_argument("--verification-level", dest="verification", choices=("off", "light", "standard", "thorough"),
                        help="coding verification level of the turn (v2 tasks; default: the engine's setting)")
    parser.add_argument("--language", help="interface language sent with the turn (status texts), e.g. en")
    parser.add_argument("--timeout-scale", type=float, default=1.0, help="multiplies the time budget of every v2 task")
    parser.add_argument("--timeout", type=float, help="time budget in seconds for every v2 task (overrides the task's)")
    parser.add_argument("--stop-margin-s", type=float, default=0.0,
                        help="seconds the client waits past the task budget before it stops the turn; the budget sent "
                             "to the engine (time_budget_s) is unchanged (best-of-N arms: the scoring after the "
                             "attempts; a stop cancels the turn)")
    parser.add_argument("--grade-at-cap", action="store_true",
                        help="grade the working copy as it was when the client stopped the turn: what the turn writes "
                             "after that is put back and listed in the row (writes_after_cap; scripts/bench/"
                             "cap_snapshot.py)")
    parser.add_argument("--engine", help="engine URL (default: from config/settings.yaml or $CARLEGID_CONFIG)")
    parser.add_argument("--work-root", help="folder for the v2 working copies (default: a temporary folder)")
    parser.add_argument("--results-dir", help="folder of results.jsonl and runs/ (default: data/bench; e.g. a staging run)")
    parser.add_argument("--list", action="store_true", help="list the selected tasks and exit")
    parser.add_argument("--label", default="", help="label of the run (e.g. 'phase1')")
    parser.add_argument("--check-only", metavar="DIR", help="runs only the hidden tests on a folder that is already prepared")
    parser.add_argument("--baseline", metavar="LABEL", help="compare with the latest run recorded under this label")
    parser.add_argument("--gate", action="store_true", help="with --baseline: exit code 1 only when a task regressed")
    parser.add_argument("--gate-pass-rate", type=float, metavar="RATE",
                        help="exit code 1 when the overall pass rate of this run is below RATE (0-1): the release gate")
    parser.add_argument("--constrained-recovery", choices=("on", "off"),
                        help="X1 A/B: invalid tool calls asked again with the tool's schema (on) or not (off) in every "
                             "turn; compare two labels with scripts/bench/constrained_recovery_ab.py (default: the setting)")
    parser.add_argument("--blueprints", choices=("on", "off"),
                        help="blueprints A/B: agent.blueprints on or off in every turn (engine/agents/modes/blueprint_turn.py); "
                             "the paired runs and their report: scripts/bench/blueprints_ab.py (default: the setting)")
    parser.add_argument("--evidence-ledger", choices=("on", "off"),
                        help="I220 A/B: agent.evidence_ledger on or off in every turn (default: the setting)")
    parser.add_argument("--task-ledger", choices=("on", "off"),
                        help="I220 A/B: agent.task_ledger on or off in every turn (default: the setting)")
    parser.add_argument("--debug-experiment-gate", choices=("off", "note"),
                        help="I220 A/B: agent.debug_experiment_gate of every turn (default: the setting); the paired "
                             "arms and their report: scripts/bench/harness_compare.py --arms ledger_off,...")
    parser.add_argument("--tool-extras", choices=("full", "core"),
                        help="tool-count A/B (I217 M0 e): the tool extras of every turn, full = keyword + semantic "
                             "extras, core = the base set alone (default: the engine's agent.tool_extras)")
    parser.add_argument("--best-of-n", choices=("off", "2"),
                        help="F113b A/B: best-of-N in every turn, off or exactly 2 attempts on a turn that changed files "
                             "(default: the engine's agent.best_of_n)")
    parser.add_argument("--best-of-n-budget", choices=("full", "split"),
                        help="F113b A/B, with --best-of-n 2: full = each extra attempt has the Arena's budget, split = "
                             "the attempts share one attempt's steps and time (default: agent.best_of_n_budget)")
    parser.add_argument("--harness-profile", choices=("full", "lean"),
                        help="harness profile of every turn (engine/agents/harness_profile.py): full = every layer, "
                             "lean = few model calls, context prepared by code (default: the engine's agent.harness)")
    parser.add_argument("--coding-lean-mode", choices=("off", "auto", "on"),
                        help="G2.1 A/B: the lean coding mode of every turn (terminal, editor, finish; "
                             "engine/agents/loop/lean_mode.py), off | auto | on (default: agent.coding_lean_mode)")
    parser.add_argument("--scenario", choices=("delegation", "concurrent", "turns30", "single", "team"),
                        help="P2-10 (scripts/bench/coding_bench_scenarios.py): the task delegated to a sub-agent, a "
                             "second client asking meanwhile, or 29 follow-up turns in the same chat (v2 / external)")
    parser.add_argument("--keep-measures", action="store_true",
                        help="v2 / micro: ordinary chats instead of temporary ones, so the engine keeps its measures "
                             "(tool_call_stats.json, speeds); for a staging engine (deleted after all the same)")
    parser.add_argument("--transport", choices=("httpx", "sdk"), default="httpx",
                        help="how the bench talks to the engine: httpx (default, the reference) or sdk (carlegid_sdk; "
                             "the same rows, plus turn.json with the SDK's TurnResult in each task's artifacts)")
    parser.add_argument("--html", type=Path, metavar="FILE", help="write a small HTML report of this run (summaries + tasks)")
    parser.add_argument("--compare-only", action="store_true",
                        help="with --baseline: compare the latest run of --label (default: the latest run) without running")
    parser.add_argument("--summary-only", action="store_true",
                        help="print the per-category summary of the latest run of --label (default: the latest run)")
    parser.add_argument("--investigate-pct", type=float, default=INVESTIGATE_PCT)
    parser.add_argument("--regression-pct", type=float, default=REGRESSION_PCT)
    parser.add_argument("--time-floor-s", type=float, default=TIME_FLOOR_S,
                        help="slowdowns smaller than this many seconds are never a regression")
    parser.add_argument("--time-min-repeats", type=int, default=TIME_MIN_REPEATS,
                        help="time regressions only with at least this many repeats on both sides")
    parser.add_argument("--no-freeze-memory", dest="freeze_memory", action="store_false",
                        help="let the turns use and update learned lessons/skills/rules (default: memory frozen)")
    parser.add_argument("--allow-busy-gpu", action="store_true", help="run even if other GPU compute processes exist")
    parser.add_argument("--no-quiet", action="store_true",
                        help="leave CarlEgid's background work running (default: quiet benchmark mode during the run)")
    parser.add_argument("--no-waste-report", action="store_true",
                        help="do not write waste.json / waste.md (scripts/bench/waste_report.py) for this run")
    parser.add_argument("--cold", action="store_true",
                        help="unload the model from Ollama before the run (keep_alive 0): a cold run, compared only "
                             "with cold runs (without it the run is labelled warm when the model is resident)")
    parser.add_argument("--limit", type=int, default=0, help="swebench / polyglot: at most N tasks")
    parser.add_argument("--allow-network", action="store_true",
                        help="swebench / polyglot: clone the missing repository mirror / exercises, npm and gradle "
                             "downloads (never done without this flag)")
    parser.add_argument("--swebench-data", help="SWE-bench instances: JSONL / JSON / parquet file or folder "
                                                "(default: data/bench/swebench/<dataset>.jsonl, then the HF cache)")
    parser.add_argument("--swebench-dataset", choices=tuple(ext.SWEBENCH_DATASETS), default="verified")
    parser.add_argument("--swebench-split", help="split in the Hugging Face cache (default: the dataset's)")
    parser.add_argument("--swebench-repos", help="folder of the repository mirrors (default: data/bench/swebench/repos)")
    parser.add_argument("--swebench-python", help="interpreter with the repository's dependencies installed (the tests "
                                                  "run with it)")
    parser.add_argument("--swebench-test-cmd", default="", help="test command template, e.g. '{python} -m pytest {tests}'")
    parser.add_argument("--swebench-budget", type=float, default=SWEBENCH_BUDGET_S, help="time budget per instance (s)")
    parser.add_argument("--polyglot-dir", help="local copy of github.com/Aider-AI/polyglot-benchmark "
                                               "(default: data/bench/polyglot)")
    parser.add_argument("--polyglot-language", action="append", default=[], choices=ext.POLYGLOT_LANGUAGES)
    parser.add_argument("--no-sandbox", dest="sandbox", action="store_false",
                        help="swebench / polyglot: run the test commands without CarlEgid's sandbox")
    parser.add_argument("--plan", metavar="ID", help="a block of a paired comparison plan (scripts/bench/harness_compare.py): "
                             "the rows carry plan id, arm and seed for the paired report")
    parser.add_argument("--plan-arm", choices=("minimal", "lean", "full", "blueprints_off", "blueprints_on", "ledger_off",
                                               "evidence_ledger", "task_ledger", "debug_gate"),
                        help="with --plan: the arm of this block")
    parser.add_argument("--plan-seed", type=int, help="with --plan: the seed (repetition) of this block")
    parser.add_argument("--raw", action="store_true", help="baseline: the same model through Ollama WITHOUT CarlEgid "
                                                           "(one request, whole-file answers written back)")
    parser.add_argument("--minimal", action="store_true", help="baseline L3.2 (b): the same model through a minimal "
                                                               "agent loop (list / read / write / run tests), no CarlEgid")
    parser.add_argument("--ollama", help="--raw: Ollama URL (default: from the settings)")
    parser.add_argument("--raw-max-chars", type=int, default=ext.RAW_MAX_CHARS, help="--raw: repository text shown")
    parser.add_argument("--compare-tool", metavar="DIR", help="grade the answers another tool left in DIR (a working "
                                                               "copy or a patch per task, or SWE-bench predictions JSONL)")
    parser.add_argument("--tool-name", help="--compare-tool: name recorded in the results (default: the folder name)")
    return parser


def turn_switches(args) -> dict:
    """The I220 agent switches of every turn of the run (the chat request's fields): {} = the engine's settings."""
    switches: dict = {}
    if getattr(args, "evidence_ledger", None):
        switches["evidence_ledger"] = args.evidence_ledger == "on"
    if getattr(args, "task_ledger", None):
        switches["task_ledger"] = args.task_ledger == "on"
    if getattr(args, "debug_experiment_gate", None):
        switches["debug_experiment_gate"] = args.debug_experiment_gate
    return switches
