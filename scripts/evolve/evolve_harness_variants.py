"""
Knobs, variants and records of the offline harness evolution (scripts/evolve/evolve_harness.py): the knobs file, the
overlay of a variant, mutation and crossover, and the resumable store of the bench runs.
"""

from __future__ import annotations

import hashlib
import json
import random
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
KNOBS_FILE = PROJECT_DIR / "bench" / "harness_knobs.yaml"
FRAGMENTS_FILE = PROJECT_DIR / "config" / "coding_prompt_fragments.yaml"
BASE = "base"                                   # id of the baseline variant (the current configuration)
DEFAULT_RUN_SECONDS = 300.0                     # time of one task run before anything was measured


# The only settings a knob may change (a data file can never reach permissions, sandbox, network or security)
ALLOWED_SETTINGS = frozenset({
    "agent.recitation_every_steps", "agent.edit_format", "agent.edit_format_min_samples", "agent.verification",
    "agent.best_of_n", "agent.agentless_mode", "agent.agentless_samples", "agent.spec_inference", "agent.probe_cap",
    "agent.coding_options.temperature", "agent.coding_options.top_p", "agent.coding_options.top_k", "agent.assist",
    "agent.coding_options.repeat_penalty", "agent.few_shot_max_params_b", "agent.model_profiles", "agent.harness",
    "agent.coding_prompt_fragment", "agent.localization", "agent.localization_model_picks", "agent.probe_nudge",
    "agent.reproduction_tests", "agent.adaptive_thinking", "agent.initial_analysis_min_words",
    "agent.no_progress_limit", "agent.reset_restore_best", "agent.failing_test_prefetch", "agent.one_plan_per_turn",
    "agent.coding_lean_tools", "agent.coding_short_method", "agent.pre_step_budget_share",
    "agent.edit_result_context_lines", "agent.assist_small_max_b", "agent.agentless_measured",
    "agent.compaction_structured", "router.coding_to_agent_model"})


@dataclass(frozen=True)
class Knob:
    name: str
    setting: str
    values: tuple


def get_path(data: dict, dotted: str, default: Any = None) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def set_path(data: dict, dotted: str, value: Any) -> dict:
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return data


def load_knobs(path: Path = KNOBS_FILE, fragments_path: Path = FRAGMENTS_FILE,
               only: list[str] | None = None) -> dict[str, Knob]:
    """The knobs of the data file, validated against ALLOWED_SETTINGS (ValueError otherwise)."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    knobs: dict[str, Knob] = {}
    for name, spec in (raw.get("knobs") or {}).items():
        if not isinstance(spec, dict) or not spec.get("setting"):
            raise ValueError(f"knob {name}: 'setting' missing")
        setting = str(spec["setting"])
        if setting not in ALLOWED_SETTINGS:
            raise ValueError(f"knob {name}: setting {setting} is not in the whitelist (ALLOWED_SETTINGS)")
        values = spec.get("values")
        if values == "fragments":
            fragments = yaml.safe_load(Path(fragments_path).read_text(encoding="utf-8")) if Path(fragments_path).is_file() else {}
            values = [""] + sorted(str(key) for key in (fragments or {}))
        if not isinstance(values, list) or len(values) < 2:
            raise ValueError(f"knob {name}: at least two values are needed")
        if any(isinstance(v, (dict, list)) for v in values):
            raise ValueError(f"knob {name}: values must be scalars")
        knobs[str(name)] = Knob(str(name), setting, tuple(values))
    if only:
        unknown = [name for name in only if name not in knobs]
        if unknown:
            raise ValueError(f"unknown knob(s): {', '.join(unknown)} (see --list-knobs)")
        knobs = {name: knobs[name] for name in only}
    return knobs


def base_values(config: dict, knobs: dict[str, Knob]) -> dict[str, Any]:
    """The value of every knob in the current configuration (the baseline)."""
    return {name: get_path(config, knob.setting) for name, knob in knobs.items()}


def variant_id(changes: dict[str, Any]) -> str:
    if not changes:
        return BASE
    return "v" + hashlib.sha1(json.dumps(changes, sort_keys=True, default=str).encode()).hexdigest()[:8]


def overlay_of(changes: dict[str, Any], knobs: dict[str, Knob]) -> dict:
    """The settings overlay of a variant (nested mapping, like settings.local.yaml)."""
    overlay: dict = {}
    for name, value in sorted(changes.items()):
        set_path(overlay, knobs[name].setting, value)
    return overlay


def describe(changes: dict[str, Any]) -> str:
    return ", ".join(f"{name}={json.dumps(value)}" for name, value in sorted(changes.items())) or "(baseline)"


def mutate(changes: dict[str, Any], knobs: dict[str, Knob], base: dict[str, Any], rng: random.Random,
           max_changes: int = 2) -> dict[str, Any]:
    """1..max_changes knobs get another value; a knob back at its baseline value leaves the variant."""
    child = dict(changes)
    names = sorted(knobs)
    for name in rng.sample(names, k=min(len(names), rng.randint(1, max(1, max_changes)))):
        current = child.get(name, base.get(name))
        options = [v for v in knobs[name].values if v != current]
        if not options:
            continue
        value = rng.choice(options)
        if value == base.get(name):
            child.pop(name, None)
        else:
            child[name] = value
    return child


def crossover(a: dict[str, Any], b: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    child = {}
    for name in sorted(set(a) | set(b)):
        source = a if rng.random() < 0.5 else b
        if name in source:
            child[name] = source[name]
    return child


def _tokens(row: dict) -> int | None:
    prompt = row.get("prompt_tokens")
    output = row.get("output_tokens") if row.get("output_tokens") is not None else row.get("eval_tokens")
    if prompt is None and output is None:
        return None
    return int(prompt or 0) + int(output or 0)


class Store:
    """data/evolve/<session>/: state.json (search settings, variants) and evaluations.jsonl (one task run per line)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state_file = self.folder / "state.json"
        self.records_file = self.folder / "evaluations.jsonl"
        self.state: dict = json.loads(self.state_file.read_text(encoding="utf-8")) if self.state_file.is_file() else {}
        self.records: list[dict] = []
        if self.records_file.is_file():
            for line in self.records_file.read_text(encoding="utf-8").splitlines():
                try:
                    self.records.append(json.loads(line))
                except ValueError:
                    continue

    def save_state(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1, sort_keys=True, default=str), encoding="utf-8")
        tmp.replace(self.state_file)

    def rows(self, vid: str) -> list[dict]:
        return [r for r in self.records if r["variant"] == vid and not r.get("skipped")]

    def repeats_done(self, vid: str) -> int:
        return max((r["repeat"] for r in self.records if r["variant"] == vid), default=0)

    def task_runs(self) -> int:
        return sum(1 for r in self.records if not r.get("skipped"))

    def mean_run_seconds(self) -> float:
        seconds = [r["seconds"] for r in self.records if not r.get("skipped") and r.get("seconds")]
        return statistics.mean(seconds) if seconds else DEFAULT_RUN_SECONDS

    def tasks(self) -> list[str]:
        return sorted({r["task"] for r in self.records if not r.get("skipped")})

    def add(self, vid: str, bench_rows: list[dict]) -> list[dict]:
        """Bench rows of one invocation -> records; repeat numbers continue after the recorded ones."""
        offset = self.repeats_done(vid)
        seen: dict[str, int] = {}
        added = []
        for row in bench_rows:
            task = str(row.get("task"))
            seen[task] = seen.get(task, 0) + 1
            record = {"variant": vid, "task": task, "repeat": offset + int(row.get("repeat") or seen[task]),
                      "passed": bool(row.get("passed")), "seconds": float(row.get("seconds") or 0),
                      "tokens": _tokens(row), "skipped": bool(row.get("skipped")),
                      "gpu_busy": bool(row.get("gpu_busy")), "freeze_memory": row.get("freeze_memory", True),
                      "false_done": row.get("false_done"), "run": row.get("run"), "at": round(time.time(), 1),
                      "harness": (row.get("harness") or {}).get("engine")}
            added.append(record)
        with self.records_file.open("a", encoding="utf-8") as handle:
            for record in added:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.records.extend(added)
        return added
