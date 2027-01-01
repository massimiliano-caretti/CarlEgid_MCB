"""
The queued coding A/Bs of 2026-12-01 on a STAGING engine: each arm gets its own staging CarlEgid (a fresh data folder
under --stage, ports 8783 engine / 8784 interface, artifacts port off, channels off, CARLEGID_STAGING=1), runs the
coding bench against it and stops it. The live CarlEgid and its data are never touched.

    python scripts/bench/coding_ab_plans.py --plan i217 --stage <scratch folder> [--dry-run]

Plans (the minimal case sets of the TODO items; arms differ only in the flags or the overlay named):
  i217   I217 M0 e: micro suite (8 tasks), qwen3.5:9b; arms full (tool extras full, harness full), lean (harness lean),
         core (tool extras core, harness full)                                                          ~90 min
  f113b  F113b: 8 hard v2 tasks (bugfix_multi / failing_test), qwen3.5:9b; arms one (best-of-N off), n2full
         (2 attempts, each extra with the Arena's budget), n2split (2 attempts sharing one attempt's steps and time).
         The engine gets the same time_budget_s in every arm; the best-of-N arms' client stops later (--stop-margin-s:
         n2full the Arena attempt and its scoring, n2split the scoring after the shared budget), because the client's
         stop cancels the turn and would discard the attempts before their pick                          ~150 min
  f111b  F111b: micro m08 + v2 13 / 01 / 04, verification standard, qwen3.5:9b; arms A (6 mutants / 60 s, the
         defaults) and B (agent.mutation_standard_mutants 20 / mutation_standard_max_s 240 as the overlay)  ~70 min

Guards (the owner's GPU rules): it does not start, and an arm in progress is stopped (its bench terminated, its
engine stopped), as soon as a chat is in progress on the live CarlEgid (GET /api/chat-active/all, as
scripts/training/lora_backend_bench.py); the arms already finished are kept in <stage>/<plan>/state.json and a new run
resumes after them. Run it under the staging and GPU locks (flock). --dry-run: every arm's bench arguments checked
(--list), every overlay merged, and ONE staging engine started and stopped on the same ports: no model is called.
Exit codes: 0 done, 2 refused (a chat in progress, ports taken, engine not ready), 3 yielded to a chat.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

HERE = Path(__file__).resolve().parent
PROJECT_DIR = HERE.parents[1]
for folder in (PROJECT_DIR, HERE, HERE.parent / "evolve", HERE.parent / "training"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

BENCH_SCRIPT = HERE / "run_coding_bench.py"
ENGINE_PORT, INTERFACE_PORT = 8783, 8784          # the staging ports the owner approved (never 8770-8782 / 8786-8789)
ENGINE_MODULE = ("-m", "engine.main")                 # what a staging engine runs (a test swaps in a stub)
POLL_S = 20.0                                       # how often a running arm checks for a live chat
MODEL = "qwen3.5:9b"
BASE_OVERLAY = {
    "router": {"enabled": False},
    "llamacpp": {"models": []},
    # the live engine's idle connection to the shared Ollama would make the staging engine wait before loading
    "residency": {"external_wait_s": 0},
    "server": {"artifacts_port": 0, "account_required": False, "https": False},
}


@dataclass(frozen=True)
class Arm:
    name: str
    runs: tuple[tuple[str, ...], ...]               # one bench invocation per tuple (its own arguments)
    overlay: dict = field(default_factory=dict)     # settings over BASE_OVERLAY for this arm's staging engine


@dataclass(frozen=True)
class Plan:
    item: str
    minutes: int
    arms: tuple[Arm, ...]


MICRO = ("--suite", "micro", "--model", MODEL)
HARD_V2 = ("--suite", "v2", "--model", MODEL, "--task", "v2/02", "--task", "v2/03", "--task", "v2/11",
           "--task", "v2/12", "--task", "v2/19", "--task", "v2/24", "--task", "v2/28", "--task", "v2/30")
MUTATION_RUNS = (("--suite", "micro", "--model", MODEL, "--task", "micro/m08", "--verification-level", "standard"),
                 ("--suite", "v2", "--model", MODEL, "--task", "v2/13", "--task", "v2/01", "--task", "v2/04",
                  "--verification-level", "standard"))
# F113b: how long past the task budget the client waits before its stop (which cancels the turn, best-of-N included);
# the time_budget_s sent to the engine stays the task's in every arm. n2full: one Arena attempt (arena_attempt_timeout_s
# 900 s) and the scoring; n2split: the scoring of the attempts after the shared budget
N2FULL_MARGIN_S, N2SPLIT_MARGIN_S = "1200", "300"
WIDE_MUTATION = {"agent": {"mutation_standard_mutants": 20, "mutation_standard_max_s": 240}}

PLANS: dict[str, Plan] = {
    "i217": Plan("I217 M0 e", 90, (
        Arm("full", (MICRO + ("--tool-extras", "full", "--harness-profile", "full"),)),
        Arm("lean", (MICRO + ("--harness-profile", "lean"),)),
        Arm("core", (MICRO + ("--tool-extras", "core", "--harness-profile", "full"),)),
    )),
    "f113b": Plan("F113b", 150, (
        Arm("one", (HARD_V2 + ("--best-of-n", "off"),)),
        Arm("n2full", (HARD_V2 + ("--best-of-n", "2", "--best-of-n-budget", "full",
                                  "--stop-margin-s", N2FULL_MARGIN_S),)),
        Arm("n2split", (HARD_V2 + ("--best-of-n", "2", "--best-of-n-budget", "split",
                                   "--stop-margin-s", N2SPLIT_MARGIN_S),)),
    )),
    "f111b": Plan("F111b", 70, (
        Arm("A", MUTATION_RUNS),
        Arm("B", MUTATION_RUNS, WIDE_MUTATION),
    )),
}


class Refused(RuntimeError):
    """The run must not start or go on (exit code 2)."""


class Yielded(RuntimeError):
    """A chat started on the live CarlEgid: the arm in progress was stopped (exit code 3)."""


def chats_active() -> list:
    from lora_backend_bench import chats_active as live_chats

    return live_chats()


def engine_python() -> str:
    from evolve_harness_search import engine_python as python

    return python()


def arm_config(base_file: Path, arm: Arm, data_dir: Path) -> dict:
    """The staging engine's settings: the versioned settings + BASE_OVERLAY + the arm's overlay, own ports and data."""
    from evolve_harness_search import staging_config
    from engine.core.settings import load_raw_config, merge_config

    overlay = merge_config(BASE_OVERLAY, arm.overlay)
    return staging_config(load_raw_config(base_file), overlay, ENGINE_PORT, INTERFACE_PORT, data_dir)


def _port_taken(port: int) -> bool:
    from evolve_harness_search import _port_open

    return _port_open(port)


@contextmanager
def staging_engine(stage: Path, base_file: Path, arm: Arm, log: Callable[[str], None]) -> Iterator[tuple[str, dict]]:
    """A staging engine for the arm on ENGINE_PORT / INTERFACE_PORT; always stopped afterwards (its data kept)."""
    import yaml
    from evolve_harness_search import STAGING_ENV, StagingBenchRunner

    for port in (ENGINE_PORT, INTERFACE_PORT):
        if _port_taken(port):
            raise Refused(f"port {port} is taken (another staging instance?)")
    data_dir = stage / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    config_file = stage / "settings.yaml"
    config_file.write_text(yaml.safe_dump(arm_config(base_file, arm, data_dir), sort_keys=False, allow_unicode=True),
                           encoding="utf-8")
    env = {**os.environ, "CARLEGID_CONFIG": str(config_file),
           "CARLEGID_LOCAL_CONFIG": str(stage / "no-local-overlay.yaml"), STAGING_ENV: "1"}
    with (stage / "engine.out").open("ab") as engine_log:
        engine = subprocess.Popen([engine_python(), *ENGINE_MODULE], cwd=PROJECT_DIR, env=env,
                                  stdout=engine_log, stderr=subprocess.STDOUT)
        try:
            try:
                StagingBenchRunner(stage, config_file, [], log=log)._wait_ready(engine, ENGINE_PORT, stage)
            except Exception as exc:              # BenchRefused: never ready, or exited
                raise Refused(str(exc)) from exc
            log(f"  staging engine ready on {ENGINE_PORT} (data {data_dir})")
            yield f"http://127.0.0.1:{ENGINE_PORT}", env
        finally:
            engine.terminate()
            try:
                engine.wait(timeout=30)
            except subprocess.TimeoutExpired:
                engine.kill()
                engine.wait(timeout=10)
            log("  staging engine stopped")


def _bench(args: tuple[str, ...], url: str, env: dict, label: str, results: Path, log_file: Path) -> int:
    """One bench invocation; terminated (and Yielded raised) when a live chat starts meanwhile."""
    command = [engine_python(), str(BENCH_SCRIPT), *args, "--engine", url, "--label", label,
               "--results-dir", str(results)]
    with log_file.open("ab") as out:
        process = subprocess.Popen(command, cwd=PROJECT_DIR, env=env, stdout=out, stderr=subprocess.STDOUT)
        while True:
            try:
                return process.wait(timeout=POLL_S)
            except subprocess.TimeoutExpired:
                if chats_active():
                    process.terminate()
                    try:
                        process.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    raise Yielded("a chat started on CarlEgid")


def summarize(results: Path, labels: dict[str, str]) -> dict:
    """Per arm: tasks run, passed, median and total seconds, false done (from the bench's results.jsonl)."""
    rows: dict[str, list[dict]] = {name: [] for name in labels}
    by_label = {label: name for name, label in labels.items()}
    path = results / "results.jsonl"
    for line in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else []):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("label") in by_label and not row.get("skipped"):
            rows[by_label[row["label"]]].append(row)
    summary = {}
    for name, arm_rows in rows.items():
        seconds = [float(row.get("seconds") or 0) for row in arm_rows]
        summary[name] = {"tasks": len(arm_rows), "passed": sum(bool(row.get("passed")) for row in arm_rows),
                         "median_s": round(statistics.median(seconds)) if seconds else None,
                         "total_s": round(sum(seconds)),
                         "false_done": sum(bool(row.get("false_done")) for row in arm_rows)}
    return summary


def dry_run(plan: Plan, stage: Path, base_file: Path, log: Callable[[str], None]) -> int:
    """Each arm's bench arguments (--list) and overlay checked; one staging engine started and stopped."""
    for arm in plan.arms:
        arm_config(base_file, arm, stage / "data")
        for args in arm.runs:
            listed = subprocess.run([engine_python(), str(BENCH_SCRIPT), *args, "--list"], cwd=PROJECT_DIR,
                                    capture_output=True, text=True, timeout=120)
            tasks = [line.split()[0] for line in listed.stdout.splitlines()[1:] if line.strip()]
            if listed.returncode != 0 or not tasks:
                log(f"  arm {arm.name}: bench arguments refused:\n{listed.stdout[-400:]}{listed.stderr[-400:]}")
                return 2
            log(f"  arm {arm.name}: {len(tasks)} task(s) {' '.join(tasks)}")
    started = time.monotonic()
    with staging_engine(stage / "dry_run", base_file, plan.arms[0], log):
        pass
    log(f"dry run ok: the staging engine started and stopped in {time.monotonic() - started:.0f} s")
    return 0


def run_plan(plan_name: str, stage: Path, base_file: Path, log: Callable[[str], None]) -> int:
    plan = PLANS[plan_name]
    folder = stage / plan_name
    folder.mkdir(parents=True, exist_ok=True)
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.is_file() else {"labels": {}, "done": []}
    results = folder / "bench"
    for arm in plan.arms:
        if arm.name in state["done"]:
            log(f"arm {arm.name}: already done ({state['labels'][arm.name]})")
            continue
        if chats_active():
            raise Yielded("a chat is in progress on CarlEgid")
        label = f"{plan_name}-{arm.name}-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        state["labels"][arm.name] = label
        arm_stage = folder / label
        arm_stage.mkdir(parents=True, exist_ok=True)
        log(f"arm {arm.name} ({label}): {len(arm.runs)} bench run(s)")
        with staging_engine(arm_stage, base_file, arm, log) as (url, env):
            for args in arm.runs:
                code = _bench(args, url, env, label, results, arm_stage / "bench.out")
                if code == 2:
                    raise Refused(f"the bench refused to run; see {arm_stage / 'bench.out'}")
        state["done"].append(arm.name)
        state_file.write_text(json.dumps(state, indent=1), encoding="utf-8")
    summary = summarize(results, state["labels"])
    (folder / "summary.json").write_text(json.dumps({"plan": plan_name, "item": plan.item, "labels": state["labels"],
                                                     "summary": summary}, indent=1), encoding="utf-8")
    log(json.dumps(summary, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plan", required=True, choices=sorted(PLANS))
    parser.add_argument("--stage", required=True, type=Path, help="folder of the staging engines (never data/)")
    parser.add_argument("--config", type=Path, default=PROJECT_DIR / "config" / "settings.yaml")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    stage = args.stage.resolve()
    if (PROJECT_DIR / "data") in (stage, *stage.parents):
        print("refused: the staging folder must not be inside data/")
        return 2
    log = (lambda text: print(text, flush=True))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))     # `timeout` / the coordinator: the engine stops all the same
    try:
        if chats_active():
            raise Refused("not started: a chat is in progress on CarlEgid")
        if args.dry_run:
            return dry_run(PLANS[args.plan], stage / args.plan, args.config, log)
        return run_plan(args.plan, stage, args.config, log)
    except Refused as exc:
        print(f"refused: {exc}")
        return 2
    except Yielded as exc:
        print(f"yielded: {exc}; run the same command again to resume after the finished arms")
        return 3


if __name__ == "__main__":
    sys.exit(main())
