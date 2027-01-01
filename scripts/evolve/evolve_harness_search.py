"""
Bench runners and search of the offline harness evolution (scripts/evolve/evolve_harness.py): the staging engine that
measures a variant with the coding bench, the budget, and the evolutionary search with successive halving.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Protocol

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
from engine.core.settings import load_raw_config, merge_config   # noqa: E402
from evolve_harness_stats import score  # noqa: E402
from evolve_harness_variants import (BASE, Knob, Store, crossover, describe, get_path, mutate,  # noqa: E402
                                     overlay_of, set_path, variant_id)

BENCH_SCRIPT = PROJECT_DIR / "scripts" / "bench" / "run_coding_bench.py"
ENGINE_START_TIMEOUT_S = 240
ENGINE_STOP_TIMEOUT_S = 30
# Environment flag of a staging engine: only then are staging.prompt_overrides read (engine/agents/prompts/prompt_overrides.py)
STAGING_ENV = "CARLEGID_STAGING"

# Chat channels and other background services that must not start a second time in the staging engine
STAGING_OFF = ("integrations.telegram.enabled", "integrations.discord.enabled", "integrations.matrix.enabled",
               "integrations.signal.enabled", "integrations.email.enabled", "integrations.browser_extension.enabled",
               "editor_completion.enabled")


class BudgetExhausted(RuntimeError):
    """The task-run or time budget does not allow the next evaluation."""


class BenchRefused(RuntimeError):
    """The benchmark refused to run (busy GPU, no task...): the search stops; resume later."""


class BenchRunner(Protocol):
    def run(self, vid: str, overlay: dict, repeats: int) -> list[dict]:
        """The bench rows of `repeats` repetitions of every selected task with the overlay applied."""


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def staging_config(config: dict, overlay: dict, engine_port: int, interface_port: int, data_dir: Path) -> dict:
    """The configuration of a staging engine: the current one + the variant, own ports and data, channels off."""
    # a `staging` section of the live configuration never reaches the staging engine: only the variant's overlay
    staged = merge_config({k: v for k, v in config.items() if k != "staging"}, overlay)
    staged = merge_config(staged, {"server": {"engine_host": "127.0.0.1", "engine_port": engine_port,
                                              "interface_port": interface_port, "lan_access": False},
                                   "paths": {"data_dir": str(data_dir)}})
    for dotted in STAGING_OFF:
        if get_path(staged, dotted.rsplit(".", 1)[0]) is not None:
            set_path(staged, dotted, False)
    return staged


def engine_python() -> str:
    configured = os.environ.get("CARLEGID_PYTHON")
    if configured:
        return configured
    default = Path.home() / "miniforge3" / "envs" / "chatbot_llm" / "bin" / "python"
    return str(default) if default.is_file() else sys.executable


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class StagingBenchRunner:
    """One staging engine per evaluation (fresh data folder), the bench as a subprocess against it."""

    def __init__(self, session_dir: Path, config_file: Path, bench_args: list[str], allow_busy_gpu: bool = False,
                 keep_staging: bool = False, log: Callable[[str], None] = print):
        self.session_dir = Path(session_dir)
        self.config_file = Path(config_file)
        self.bench_args = list(bench_args)
        self.allow_busy_gpu = allow_busy_gpu
        self.keep_staging = keep_staging
        self.results_dir = self.session_dir / "bench"
        self.log = log

    @contextmanager
    def staging_engine(self, vid: str, overlay: dict) -> Iterator[tuple[str, Path, dict, str]]:
        """
        A staging engine with the overlay (own ports, fresh data folder, CARLEGID_STAGING=1) for the duration of the
        block: yields (engine URL, staging folder, environment of the measuring subprocess, run label). The engine is
        always stopped and its data folder removed (unless keep_staging) afterwards.
        """
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        stage = self.session_dir / "staging" / f"{vid}_{stamp}"
        data_dir = stage / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        engine_port, interface_port = free_port(), free_port()
        config = staging_config(load_raw_config(self.config_file), overlay, engine_port, interface_port, data_dir)
        config_file = stage / "settings.yaml"
        config_file.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
        env = {**os.environ, "CARLEGID_CONFIG": str(config_file),
               "CARLEGID_LOCAL_CONFIG": str(stage / "no-local-overlay.yaml"),   # already merged: no second overlay
               STAGING_ENV: "1"}                    # only a staging engine honours staging.prompt_overrides
        label = f"evolve-{self.session_dir.name}-{vid}-{stamp}"
        engine_log = (stage / "engine.out").open("ab")
        engine = subprocess.Popen([engine_python(), "-m", "engine.main"], cwd=PROJECT_DIR, env=env,
                                  stdout=engine_log, stderr=subprocess.STDOUT)
        try:
            self._wait_ready(engine, engine_port, stage)
            yield f"http://127.0.0.1:{engine_port}", stage, env, label
        finally:
            engine.terminate()
            try:
                engine.wait(timeout=ENGINE_STOP_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                engine.kill()
            engine_log.close()
            if not self.keep_staging:
                shutil.rmtree(data_dir, ignore_errors=True)       # logs and the settings file stay for diagnosis

    def run(self, vid: str, overlay: dict, repeats: int) -> list[dict]:
        with self.staging_engine(vid, overlay) as (url, stage, env, label):
            command = [engine_python(), str(BENCH_SCRIPT), *self.bench_args, "--repeat", str(repeats),
                       "--label", label, "--engine", url, "--results-dir", str(self.results_dir)]
            if self.allow_busy_gpu:
                command.append("--allow-busy-gpu")
            self.log(f"    bench: {vid} x{repeats} (staging engine {url})")
            with (stage / "bench.out").open("ab") as bench_log:
                code = subprocess.run(command, cwd=PROJECT_DIR, env=env, stdout=bench_log,
                                      stderr=subprocess.STDOUT).returncode
            if code == 2:
                tail = (stage / "bench.out").read_text(encoding="utf-8", errors="replace")[-600:]
                raise BenchRefused(f"the benchmark refused to run (exit code 2):\n{tail}")
        rows = []
        results = self.results_dir / "results.jsonl"
        if results.is_file():
            for line in results.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("label") == label:
                    rows.append(row)
        if any(row.get("freeze_memory") is False for row in rows):
            raise BenchRefused("rows recorded without freeze_memory: not comparable")
        return rows

    def _wait_ready(self, engine: subprocess.Popen, port: int, stage: Path) -> None:
        deadline = time.monotonic() + ENGINE_START_TIMEOUT_S
        while time.monotonic() < deadline:
            if engine.poll() is not None:
                raise BenchRefused(f"the staging engine exited (code {engine.returncode}); see {stage / 'engine.out'}")
            from engine.core.platform import local_engine     # a staging engine may serve HTTPS as well

            if local_engine.running(port):
                return
            time.sleep(1)
        raise BenchRefused(f"the staging engine did not answer in {ENGINE_START_TIMEOUT_S} s; see {stage / 'engine.out'}")


@dataclass
class Budget:
    max_task_runs: int = 200
    max_hours: float = 8.0
    task_count: int = 0                          # selected tasks (0 = unknown until the first run)
    started: float = field(default_factory=time.monotonic)


@dataclass
class SearchConfig:
    population: int = 6
    generations: int = 2
    eta: int = 2
    min_repeats: int = 1
    max_repeats: int = 4
    max_changes: int = 2
    seed: int = 0


class Evolver:
    def __init__(self, store: Store, knobs: dict[str, Knob], base: dict[str, Any], runner: BenchRunner | None,
                 search: SearchConfig, budget: Budget, log: Callable[[str], None] = print):
        self.store, self.knobs, self.base, self.runner = store, knobs, base, runner
        self.search, self.budget, self.log = search, budget, log
        self.variants: dict[str, dict] = {BASE: {}}
        self.variants.update(store.state.get("variants") or {})
        self.rng = random.Random(search.seed)
        self.stopped: str = ""

    # -- evaluation ----------------------------------------------------------
    def _register(self, changes: dict) -> str:
        vid = variant_id(changes)
        if vid not in self.variants:
            self.variants[vid] = dict(changes)
            self.store.state["variants"] = {k: v for k, v in self.variants.items() if k != BASE}
            self.store.save_state()
        return vid

    def ensure(self, vid: str, repeats: int) -> None:
        """At least `repeats` recorded repetitions of the variant (runs only what is missing)."""
        needed = repeats - self.store.repeats_done(vid)
        if needed <= 0:
            return
        if self.runner is None:
            raise BudgetExhausted("report only: no new runs")
        tasks = self.budget.task_count or len(self.store.tasks()) or 1
        cost = needed * tasks
        if self.store.task_runs() + cost > self.budget.max_task_runs:
            raise BudgetExhausted(f"task-run budget: {self.store.task_runs()} done, {cost} more needed, "
                                  f"limit {self.budget.max_task_runs}")
        elapsed = time.monotonic() - self.budget.started
        estimate = cost * self.store.mean_run_seconds()
        if elapsed + estimate > self.budget.max_hours * 3600:
            raise BudgetExhausted(f"time budget: {elapsed / 3600:.1f} h used, the next evaluation needs about "
                                  f"{estimate / 3600:.1f} h, limit {self.budget.max_hours} h")
        self.log(f"  evaluating {vid} [{describe(self.variants[vid])}]: {needed} more repeat(s)")
        rows = self.runner.run(vid, overlay_of(self.variants[vid], self.knobs), needed)
        added = self.store.add(vid, rows)
        if not self.budget.task_count:
            self.budget.task_count = len({r["task"] for r in added if not r["skipped"]})
        if added and all(r["skipped"] for r in added):
            raise BenchRefused("every selected task was skipped (missing toolchains?)")

    # -- successive halving --------------------------------------------------
    def halving(self, population: list[str]) -> list[str]:
        """The candidates ranked by successive halving (best first); the baseline is measured at every rung."""
        alive = [vid for vid in population if vid != BASE]
        eliminated: list[str] = []
        rung = 0
        while alive:
            repeats = min(self.search.max_repeats, self.search.min_repeats * self.search.eta ** rung)
            self.ensure(BASE, repeats)
            for vid in alive:
                self.ensure(vid, repeats)
            # only the first `repeats` repetitions count at this rung: a resumed search (whose records may hold more
            # repeats of a variant) takes exactly the same decisions as the first one
            alive.sort(key=lambda v: score([r for r in self.store.rows(v) if r["repeat"] <= repeats]), reverse=True)
            if len(alive) <= 1 or repeats >= self.search.max_repeats:
                break
            keep = max(1, math.ceil(len(alive) / self.search.eta))
            eliminated = alive[keep:] + eliminated
            alive = alive[:keep]
            rung += 1
        return alive + eliminated

    def _children(self, parents: list[str], count: int) -> list[str]:
        children: list[str] = []
        attempts = 0
        while len(children) < count and attempts < count * 20:
            attempts += 1
            if len(parents) >= 2 and self.rng.random() < 0.3:
                a, b = self.rng.sample(parents, 2)
                child = mutate(crossover(self.variants[a], self.variants[b], self.rng), self.knobs, self.base,
                               self.rng, 1) if self.rng.random() < 0.5 else \
                    crossover(self.variants[a], self.variants[b], self.rng)
            else:
                child = mutate(self.variants[self.rng.choice(parents)], self.knobs, self.base, self.rng,
                               self.search.max_changes)
            vid = variant_id(child)
            if vid == BASE or vid in children or vid in parents:
                continue
            self._register(child)
            children.append(vid)
        return children

    def initial_population(self) -> list[str]:
        return self._children([BASE], self.search.population)

    def run(self) -> list[str]:
        """The whole search; returns every evaluated variant ranked (best first). Stops cleanly on budget end."""
        population = self.initial_population()
        ranked: list[str] = []
        try:
            for generation in range(self.search.generations):
                self.log(f"Generation {generation + 1}/{self.search.generations}: {len(population)} candidate(s)")
                ranked = self.halving(population)
                if generation + 1 == self.search.generations:
                    break
                elite = ranked[:max(1, self.search.population // 3)]
                population = elite + self._children(elite, self.search.population - len(elite))
        except BudgetExhausted as exc:
            self.stopped = str(exc)
            self.log(f"Search stopped: {exc}")
        return self.ranking()

    def ranking(self) -> list[str]:
        """Evaluated variants, most repeats first, then by score."""
        evaluated = [vid for vid in self.variants if vid != BASE and self.store.rows(vid)]
        return sorted(evaluated, key=lambda v: (self.store.repeats_done(v), score(self.store.rows(v))), reverse=True)
