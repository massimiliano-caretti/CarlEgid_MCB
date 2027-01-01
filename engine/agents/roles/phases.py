"""
Where a run's time went, in the performance analyst's five buckets, and two versions compared on the same load.

  buckets(phases)        {"gpu_wait", "inference", "tools", "tests", "other"} seconds of ONE run, from either shape
                         CarlEgid records:
                           the turn trace / run record split (engine/agents/runs/phase_split.py): waiting_s, prefill_s,
                           decode_s, model_unsplit_s, tools_s with by_tool (the test tools moved to "tests"),
                           permission_s and overhead_s in "other";
                           the activity ledger's categories (engine/agents/runs/phase_ledger.py, a bench row's
                           "phases"): waiting_loading, prefill, generation, tools_search, tests_review, the rest
  compare(a, b)          per bucket: the median of each version, the ratio and a seeded bootstrap interval of the
                         difference of the medians (b - a); "no clear difference" when the interval includes 0
  read_runs(path)        the runs of a file: a bench results.jsonl (rows with "phases"), a trace .jsonl (its last
                         "phases" record) or a JSON list of phase dicts

Stdlib only, deterministic (seeded): the same files give the same numbers. Nothing is measured here.
"""

from __future__ import annotations

import json
import random
import statistics
from pathlib import Path

from engine.agents.runs.phase_ledger import TEST_TOOLS

BUCKETS = ("gpu_wait", "inference", "tools", "tests", "other")
LEDGER = {"waiting_loading": "gpu_wait", "prefill": "inference", "generation": "inference",
          "tools_search": "tools", "tests_review": "tests"}
BOOTSTRAP_ROUNDS = 2000
SEED = 7
CONFIDENCE = 0.95


def _seconds(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def buckets(phases: dict) -> dict[str, float]:
    """The five buckets of one run's phases (unknown parts count as 0)."""
    found = dict.fromkeys(BUCKETS, 0.0)
    if not isinstance(phases, dict):
        return found
    if any(key in phases for key in ("prefill_s", "decode_s", "tools_s", "waiting_s")):
        tests = sum(_seconds(item.get("seconds")) for item in phases.get("by_tool") or []
                    if isinstance(item, dict) and item.get("name") in TEST_TOOLS)
        found["gpu_wait"] = _seconds(phases.get("waiting_s"))
        found["inference"] = sum(_seconds(phases.get(key)) for key in ("prefill_s", "decode_s", "model_unsplit_s"))
        found["tests"] = tests
        found["tools"] = max(0.0, _seconds(phases.get("tools_s")) - tests)
        found["other"] = _seconds(phases.get("permission_s")) + _seconds(phases.get("overhead_s"))
        return found
    for key, value in phases.items():
        found[LEDGER.get(key, "other")] += _seconds(value)
    return found


def _interval(first: list[float], second: list[float], rounds: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)
    differences = sorted(statistics.median(rng.choices(second, k=len(second)))
                         - statistics.median(rng.choices(first, k=len(first))) for _ in range(rounds))
    tail = (1 - CONFIDENCE) / 2
    return (round(differences[int(tail * (rounds - 1))], 3), round(differences[int((1 - tail) * (rounds - 1))], 3))


def compare(baseline: list[dict], candidate: list[dict], rounds: int = BOOTSTRAP_ROUNDS, seed: int = SEED) -> dict:
    """The comparison of two versions' runs (lists of phase dicts) per bucket, with its uncertainty."""
    first = [buckets(run) for run in baseline]
    second = [buckets(run) for run in candidate]
    result: dict = {"runs": [len(first), len(second)], "phases": {}}
    if len(first) < 2 or len(second) < 2:
        result["uncertainty"] = "fewer than 2 runs on a side: no interval can be given"
    else:
        result["uncertainty"] = (f"{len(first)} and {len(second)} runs; {int(CONFIDENCE * 100)}% bootstrap interval of "
                                 f"the difference of the medians ({rounds} rounds, seed {seed})")
    for name in BUCKETS:
        a, b = [run[name] for run in first], [run[name] for run in second]
        row: dict = {"baseline_s": round(statistics.median(a), 3) if a else None,
                     "candidate_s": round(statistics.median(b), 3) if b else None}
        if row["baseline_s"]:
            row["ratio"] = round((row["candidate_s"] or 0.0) / row["baseline_s"], 3)
        if len(a) >= 2 and len(b) >= 2:
            low, high = _interval(a, b, rounds, seed)
            row["interval"] = [low, high]
            row["verdict"] = ("no clear difference" if low <= 0 <= high
                              else "candidate slower" if low > 0 else "candidate faster")
        result["phases"][name] = row
    return result


def read_runs(path: Path | str) -> list[dict]:
    """The phase dicts of a results.jsonl, a trace .jsonl or a JSON list (module docstring)."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        data = json.loads(text)
        return [item for item in (data if isinstance(data, list) else [data]) if isinstance(item, dict)]
    runs, last_trace = [], None
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("type") == "phases":
            last_trace = {k: v for k, v in record.items() if k not in ("type", "time")}
        elif isinstance(record.get("phases"), dict):
            runs.append(record["phases"])
    return runs or ([last_trace] if last_trace else [])
