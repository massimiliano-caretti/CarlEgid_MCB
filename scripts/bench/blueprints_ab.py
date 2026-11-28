"""
The paired runs of the blueprints A/B (eval/plans/blueprints-ab.yaml; report: scripts/bench/blueprints_ab_report.py).

    python scripts/bench/blueprints_ab.py run --model qwen3-coder:30b            # every v2 task x 3, A and B
    python scripts/bench/blueprints_ab.py run --model M --task 01 --task 07       # a subset (a smoke of the setup)
    python scripts/bench/blueprints_ab.py run --list                              # the schedule, nothing run
    python scripts/bench/blueprints_ab.py run --fake --results /tmp/x/results.jsonl --task 01 --task 02
                                                                                 # dry run: no engine, no model
    python scripts/bench/blueprints_ab.py report                                  # the Markdown report + decision

SCHEDULE: for each repetition (1..REPETITIONS), for each task in the suite's order, both arms one after the other
in an order drawn from a hash of (repetition, task) (interleaved A/B: cache and heat drift fall on both arms
alike). Each block is ONE run of scripts/bench/run_coding_bench.py (--suite v2 --task ID --repeat 1 --blueprints
on|off --plan blueprints-ab --plan-arm blueprints_on|blueprints_off --plan-seed REP), same model, effort and seed,
temperature 0 (the engine's turn), one run at a time.

RESUME: a block whose (task, repetition, arm) already has a graded or skipped row in the results is not run again;
one with only infrastructure failures is retried up to RETRIES times. Stop it at any moment and start it again.

THERMAL GUARD: before each block the CPU package temperature is read (psutil, then `sensors`); at PAUSE_AT_C or
more the run waits until it is below RESUME_AT_C (polling every POLL_S), so a hot machine never biases one arm.
CarlEgid must be running (its engine answers the turns); this script never starts or restarts it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blueprints_ab_report as report  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parents[2]
RESULTS = PROJECT_DIR / "data" / "bench" / "results.jsonl"
REPETITIONS = 3
RETRIES = 1
PAUSE_AT_C, RESUME_AT_C, POLL_S = 92.0, 80.0, 30.0
ARMS = {report.ARM_A: "off", report.ARM_B: "on"}


def v2_tasks(selectors: list[str] | None = None) -> list[tuple[str, str]]:
    """(key, id) of the v2 tasks in the suite's order (scripts/bench/coding_bench_tasks.py)."""
    sys.path.insert(0, str(PROJECT_DIR))
    from scripts.bench.coding_bench_tasks import load_tasks

    return [(task.key, task.id) for task in load_tasks("v2", selectors or None)]


def schedule(tasks: list[tuple[str, str]], repetitions: int = REPETITIONS) -> list[dict]:
    blocks = []
    for repetition in range(1, repetitions + 1):
        for key, task_id in tasks:
            arms = sorted(ARMS)
            if int(hashlib.sha256(f"{repetition}:{key}".encode()).hexdigest(), 16) % 2:
                arms.reverse()
            blocks += [{"task": key, "id": task_id, "seed": repetition, "arm": arm} for arm in arms]
    return blocks


def outcomes(rows: list[dict]) -> dict[tuple[str, int, str], list[str]]:
    found: dict[tuple[str, int, str], list[str]] = {}
    for row in rows:
        plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
        if plan.get("id") == report.PLAN and plan.get("arm") in ARMS:
            found.setdefault((row.get("task"), int(plan.get("seed") or 0), plan["arm"]), []).append(report.classify(row))
    return found


def pending(blocks: list[dict], rows: list[dict]) -> list[dict]:
    seen = outcomes(rows)
    left = []
    for block in blocks:
        kinds = seen.get((block["task"], block["seed"], block["arm"]), [])
        if "graded" in kinds or "skipped" in kinds or kinds.count("infra") > RETRIES:
            continue
        left.append(block)
    return left


# --------------------------------------------------------------------------- the thermal guard

def package_temperature() -> float | None:
    """The CPU package temperature in °C (None when unreadable)."""
    try:
        import psutil

        for name, entries in (psutil.sensors_temperatures() or {}).items():
            for entry in entries:
                if "package" in str(entry.label).lower() or name in ("k10temp", "zenpower"):
                    return float(entry.current)
    except Exception:                                    # no psutil, no sensors: try the command
        pass
    try:
        text = subprocess.run(["sensors"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"(?:Package id \d+|Tctl):\s*\+?([\d.]+)", text)
    return float(found.group(1)) if found else None


def cool_down(read: Callable[[], float | None] = package_temperature, sleep: Callable[[float], None] = time.sleep,
              say: Callable[[str], None] = print) -> float:
    """Wait while the CPU is at PAUSE_AT_C or more, until it is below RESUME_AT_C. Returns the seconds waited."""
    waited, value = 0.0, read()
    if value is None or value < PAUSE_AT_C:
        return waited
    say(f"    CPU at {value:.0f} °C: paused until below {RESUME_AT_C:.0f} °C")
    while value is not None and value >= RESUME_AT_C:
        sleep(POLL_S)
        waited += POLL_S
        value = read()
    return waited


# --------------------------------------------------------------------------- the blocks

def command(block: dict, model: str, effort: str, extra: list[str]) -> list[str]:
    return [sys.executable, str(PROJECT_DIR / "scripts" / "bench" / "run_coding_bench.py"), "--suite", "v2",
            "--task", block["id"], "--repeat", "1", "--blueprints", ARMS[block["arm"]], "--plan", report.PLAN,
            "--plan-arm", block["arm"], "--plan-seed", str(block["seed"]), "--label", f"{report.PLAN}-{block['arm']}",
            "--model", model, "--effort", effort, *extra]


def real_block(block: dict, model: str, effort: str, extra: list[str], results: Path) -> None:
    subprocess.run(command(block, model, effort, extra), cwd=PROJECT_DIR, check=False)


def fake_block(block: dict, model: str, effort: str, extra: list[str], results: Path) -> None:
    """The dry run: a synthetic graded row (deterministic from the block), no engine and no model."""
    digest = int(hashlib.sha256(f"{block['task']}:{block['seed']}:{block['arm']}".encode()).hexdigest(), 16)
    on = block["arm"] == report.ARM_B
    row = {"task": block["task"], "suite": "v2", "passed": bool(digest % 3), "seconds": 60 + digest % 40 + (8 if on else 0),
           "prompt_tokens": 9000 + digest % 2000, "eval_tokens": 800 + digest % 300, "model": model, "effort": effort,
           "protected_violations": [], "out_of_scope": [], "blueprints": on, "label": f"{report.PLAN}-{block['arm']}",
           "run": f"fake_{block['seed']:02d}_{block['task'].replace('/', '_')}_{block['arm']}",
           "plan": {"id": report.PLAN, "arm": block["arm"], "seed": block["seed"]}, "fake": True,
           **({"blueprint": {"size": ("direct", "light", "full")[digest % 3], "calls": digest % 3,
                             "prompt_tokens": 400 * (digest % 3), "eval_tokens": 120 * (digest % 3)}} if on else {})}
    results.parent.mkdir(parents=True, exist_ok=True)
    with results.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(row) + "\n")


def run(blocks: list[dict], results: Path, execute: Callable, model: str, effort: str, extra: list[str],
        guard: Callable[[], float] = cool_down, say: Callable[[str], None] = print) -> int:
    """Every pending block, one at a time; returns how many ran."""
    left = pending(blocks, report.load_rows(results))
    say(f"{len(left)} of {len(blocks)} blocks to run ({len(blocks) - len(left)} done)")
    for number, block in enumerate(left, 1):
        guard()
        say(f"[{number}/{len(left)}] {block['task']} repetition {block['seed']} {block['arm']}")
        started = time.monotonic()
        execute(block, model, effort, extra, results)
        say(f"    {time.monotonic() - started:.0f} s")
    return len(left)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The paired runs of the blueprints A/B")
    commands = parser.add_subparsers(dest="command", required=True)
    runs = commands.add_parser("run")
    runs.add_argument("--model", default="auto")
    runs.add_argument("--effort", default="normal")
    runs.add_argument("--task", action="append", default=[], metavar="ID", help="a subset of the v2 tasks")
    runs.add_argument("--repetitions", type=int, default=REPETITIONS)
    runs.add_argument("--results", default=str(RESULTS))
    runs.add_argument("--fake", action="store_true", help="dry run: synthetic rows, no engine, no model")
    runs.add_argument("--list", action="store_true", help="print the pending schedule only")
    runs.add_argument("extra", nargs=argparse.REMAINDER, help="after --: more run_coding_bench.py options")
    shown = commands.add_parser("report")
    shown.add_argument("--results", default=str(RESULTS))
    shown.add_argument("--out")
    shown.add_argument("--json")
    args = parser.parse_args(argv)
    if args.command == "report":
        return report.main(["--results", args.results] + (["--out", args.out] if args.out else [])
                           + (["--json", args.json] if args.json else []))
    blocks = schedule(v2_tasks(args.task), args.repetitions)
    results = Path(args.results)
    extra = [item for item in args.extra if item != "--"]
    if args.list:
        for block in pending(blocks, report.load_rows(results)):
            print(" ".join(command(block, args.model, args.effort, extra)))
        return 0
    if args.fake:
        run(blocks, results, fake_block, args.model, args.effort, extra, guard=lambda: 0.0)
    else:
        run(blocks, results, real_block, args.model, args.effort, extra)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
