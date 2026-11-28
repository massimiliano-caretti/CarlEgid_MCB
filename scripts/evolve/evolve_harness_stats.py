"""
Statistics, report and proposal of the offline harness evolution (scripts/evolve/evolve_harness.py): per-task summaries,
the paired bootstrap comparison with the baseline, the verdicts, the report and the settings proposal.
"""

from __future__ import annotations

import difflib
import json
import math
import random
import shutil
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
from engine.core.settings import merge_config   # noqa: E402
from evolve_harness_variants import ALLOWED_SETTINGS, BASE, Knob, Store, describe, overlay_of  # noqa: E402


def _by_task(rows: list[dict]) -> dict[str, list[dict]]:
    table: dict[str, list[dict]] = {}
    for row in rows:
        table.setdefault(row["task"], []).append(row)
    return table


def summarize(rows: list[dict]) -> dict:
    """Pass rate, its spread across repeats (variance), median time and mean tokens of a variant's runs."""
    if not rows:
        return {"runs": 0, "tasks": 0, "repeats": 0, "pass_rate": None, "pass_std": None, "median_s": None,
                "mean_tokens": None, "false_done": 0}
    per_repeat: dict[int, list[bool]] = {}
    for row in rows:
        per_repeat.setdefault(row["repeat"], []).append(row["passed"])
    rates = [sum(v) / len(v) for v in per_repeat.values()]
    timed = [r["seconds"] for r in rows if r.get("seconds") and not r.get("gpu_busy")]
    tokens = [r["tokens"] for r in rows if r.get("tokens") is not None]
    return {"runs": len(rows), "tasks": len({r["task"] for r in rows}), "repeats": len(per_repeat),
            "pass_rate": sum(r["passed"] for r in rows) / len(rows),
            "pass_std": statistics.pstdev(rates) if len(rates) > 1 else None,
            "median_s": statistics.median(timed) if timed else None,
            "mean_tokens": statistics.mean(tokens) if tokens else None,
            "false_done": sum(1 for r in rows if r.get("false_done"))}


def score(rows: list[dict]) -> tuple:
    """Ranking key (higher is better): pass rate, then less time, then fewer tokens."""
    summary = summarize(rows)
    return (summary["pass_rate"] if summary["pass_rate"] is not None else -1.0,
            -(summary["median_s"] or 0.0), -(summary["mean_tokens"] or 0.0))


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return float("nan")
    position = q * (len(sorted_values) - 1)
    low, high = math.floor(position), math.ceil(position)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def bootstrap_compare(base_rows: list[dict], variant_rows: list[dict], samples: int = 2000, confidence: float = 0.95,
                      seed: int = 0) -> dict:
    """
    Paired two-level bootstrap over the tasks both sides ran: tasks resampled with replacement, then the repeats of
    each side within a task. pass_*: difference of pass rates (variant - base); time_*: ratio of mean seconds
    (variant / base, geometric mean over tasks; runs during other GPU jobs excluded).
    """
    base, variant = _by_task(base_rows), _by_task(variant_rows)
    tasks = sorted(set(base) & set(variant))
    result = {"tasks": len(tasks), "base_repeats": 0, "variant_repeats": 0, "pass_diff": None, "pass_lo": None,
              "pass_hi": None, "time_ratio": None, "time_lo": None, "time_hi": None}
    if not tasks:
        return result
    result["base_repeats"] = min(len(base[t]) for t in tasks)
    result["variant_repeats"] = min(len(variant[t]) for t in tasks)

    def pass_diff(chosen: list[str], draw: Callable[[list], list]) -> float:
        diffs = []
        for task in chosen:
            b, v = draw(base[task]), draw(variant[task])
            diffs.append(sum(r["passed"] for r in v) / len(v) - sum(r["passed"] for r in b) / len(b))
        return sum(diffs) / len(diffs)

    def timed(rows: list[dict]) -> list[float]:
        return [r["seconds"] for r in rows if r.get("seconds") and not r.get("gpu_busy")]

    time_tasks = [t for t in tasks if timed(base[t]) and timed(variant[t])]

    def log_ratio(chosen: list[str], draw: Callable[[list], list]) -> float | None:
        logs = []
        for task in chosen:
            b, v = draw(timed(base[task])), draw(timed(variant[task]))
            logs.append(math.log(statistics.mean(v) / statistics.mean(b)))
        return sum(logs) / len(logs) if logs else None

    identity = lambda values: values                             # noqa: E731
    result["pass_diff"] = pass_diff(tasks, identity)
    point = log_ratio(time_tasks, identity)
    result["time_ratio"] = math.exp(point) if point is not None else None
    rng = random.Random(seed)
    resample = lambda values: [rng.choice(values) for _ in values]   # noqa: E731
    diffs, ratios = [], []
    for _ in range(max(100, samples)):
        diffs.append(pass_diff([rng.choice(tasks) for _ in tasks], resample))
        if time_tasks:
            ratios.append(log_ratio([rng.choice(time_tasks) for _ in time_tasks], resample))
    alpha = (1 - confidence) / 2
    diffs.sort()
    result["pass_lo"], result["pass_hi"] = _percentile(diffs, alpha), _percentile(diffs, 1 - alpha)
    if ratios:
        ratios.sort()
        result["time_lo"], result["time_hi"] = math.exp(_percentile(ratios, alpha)), math.exp(_percentile(ratios, 1 - alpha))
    return result


def verdict(comparison: dict, min_repeats: int = 2, pass_tolerance: float = 0.05, min_speedup: float = 0.10) -> str:
    """better | faster | no_gain | worse | insufficient (see the module docstring)."""
    if (not comparison["tasks"] or comparison["pass_diff"] is None
            or min(comparison["base_repeats"], comparison["variant_repeats"]) < min_repeats):
        return "insufficient"
    if comparison["pass_lo"] > 0:
        return "better"
    if comparison["pass_hi"] < 0:
        return "worse"
    if (comparison["pass_diff"] >= 0 and comparison["pass_lo"] > -pass_tolerance
            and comparison["time_hi"] is not None and comparison["time_hi"] < 1 - min_speedup):
        return "faster"
    return "no_gain"


ADOPTABLE = ("better", "faster")


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def _num(value: float | None, digits: int = 0) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def evaluate_variants(store: Store, variants: dict[str, dict], guard: dict) -> list[dict]:
    """One line per evaluated variant: summary, comparison with the baseline and verdict."""
    base_rows = store.rows(BASE)
    lines = []
    for vid, changes in variants.items():
        rows = store.rows(vid)
        if not rows:
            continue
        line = {"id": vid, "changes": changes, **summarize(rows)}
        if vid != BASE:
            comparison = bootstrap_compare(base_rows, rows, guard["samples"], guard["confidence"], guard["seed"])
            line["comparison"] = comparison
            line["verdict"] = verdict(comparison, guard["min_repeats"], guard["pass_tolerance"], guard["min_speedup"])
        lines.append(line)
    return lines


def pick_winner(lines: list[dict]) -> dict | None:
    """The adoptable variant with the best evidence: "better" before "faster", then pass rate, then time."""
    candidates = [line for line in lines if line.get("verdict") in ADOPTABLE]
    if not candidates:
        return None
    return max(candidates, key=lambda l: (l["verdict"] == "better", l["comparison"]["pass_diff"],
                                         -(l["comparison"]["time_ratio"] or 1.0)))


def proposal_diff(local_file: Path, overlay: dict) -> tuple[str, str]:
    """(new content of settings.local.yaml, unified diff against the current one)."""
    current_text = local_file.read_text(encoding="utf-8") if local_file.is_file() else ""
    current = yaml.safe_load(current_text) or {} if current_text else {}
    new_text = yaml.safe_dump(merge_config(current, overlay), sort_keys=False, allow_unicode=True)
    diff = "".join(difflib.unified_diff(current_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                        f"a/{local_file.name}", f"b/{local_file.name}"))
    return new_text, diff


def write_report(store: Store, lines: list[dict], knobs: dict[str, Knob], base: dict[str, Any], guard: dict,
                 local_file: Path, stopped: str = "") -> dict:
    """report.md (+ proposal.yaml and settings.local.diff when a variant wins). Returns the winner line or {}."""
    search = store.state.get("search") or {}
    winner = pick_winner(lines)
    out = [f"# Harness evolution: session {store.folder.name}", "",
           f"- Bench: {' '.join(search.get('bench_args', [])) or '-'}",
           f"- Task runs recorded: {store.task_runs()} over {len(store.tasks())} task(s); "
           f"engine hashes: {', '.join(sorted({str(r.get('harness'))[:12] for r in store.records if r.get('harness')})) or '-'}",
           f"- Guard: {int(guard['confidence'] * 100)}% bootstrap CI ({guard['samples']} samples), at least "
           f"{guard['min_repeats']} repeats per side, pass tolerance {guard['pass_tolerance']}, "
           f"min speed-up {int(guard['min_speedup'] * 100)}%"]
    if stopped:
        out.append(f"- Search stopped early: {stopped} (run the same command again to continue)")
    busy = sum(1 for r in store.records if r.get("gpu_busy"))
    if busy:
        out.append(f"- {busy} run(s) recorded while other GPU jobs ran: their times are excluded from the comparison")
    out += ["", "## Baseline (current configuration)", "",
            ", ".join(f"{name}={json.dumps(base.get(name))}" for name in sorted(knobs)), "",
            "## Variants", "",
            "| variant | changes | repeats | runs | pass | pass sd | median s | tokens | pass diff [CI] | time ratio [CI] | verdict |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    ordered = sorted(lines, key=lambda l: (l["id"] != BASE, -(l["pass_rate"] or 0), l["median_s"] or 0))
    for line in ordered:
        comparison = line.get("comparison") or {}
        diff = "-" if comparison.get("pass_diff") is None else \
            f"{100 * comparison['pass_diff']:+.0f} [{100 * comparison['pass_lo']:+.0f}, {100 * comparison['pass_hi']:+.0f}]"
        ratio = "-" if comparison.get("time_ratio") is None else \
            f"{comparison['time_ratio']:.2f}" + (f" [{comparison['time_lo']:.2f}, {comparison['time_hi']:.2f}]"
                                                if comparison.get("time_lo") is not None else "")
        out.append(f"| {line['id']} | {describe(line['changes'])} | {line['repeats']} | {line['runs']} | "
                   f"{_pct(line['pass_rate'])} | {_pct(line['pass_std'])} | {_num(line['median_s'])} | "
                   f"{_num(line['mean_tokens'])} | {diff} | {ratio} | {line.get('verdict', 'baseline')} |")
    out += ["", "## Recommendation", ""]
    proposal_file, diff_file = store.folder / "proposal.yaml", store.folder / "settings.local.diff"
    if winner:
        overlay = overlay_of(winner["changes"], knobs)
        proposal_file.write_text(yaml.safe_dump(overlay, sort_keys=False, allow_unicode=True), encoding="utf-8")
        _, diff = proposal_diff(local_file, overlay)
        diff_file.write_text(diff, encoding="utf-8")
        out += [f"Variant **{winner['id']}** ({describe(winner['changes'])}) is **{winner['verdict']}** than the "
                "baseline beyond the noise. Nothing was changed: review the proposal and apply it yourself, or run",
                "", f"    python scripts/evolve/evolve_harness.py --session {store.folder.name} --apply", "",
                f"(backs up {local_file.name} first). Proposed overlay ({proposal_file.name}):", "", "```yaml",
                yaml.safe_dump(overlay, sort_keys=False).rstrip(), "```", "",
                f"Diff of {local_file.name}: {diff_file.name}. Measure again on other tasks before trusting it widely."]
    else:
        for stale in (proposal_file, diff_file):
            stale.unlink(missing_ok=True)
        out.append("No variant beats the baseline beyond the noise: keep the current configuration "
                   "(more repeats or tasks narrow the confidence intervals).")
    (store.folder / "report.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    return winner or {}


def apply_proposal(session_dir: Path, local_file: Path, log: Callable[[str], None] = print) -> Path | None:
    """Writes the session's proposal into settings.local.yaml after a timestamped backup; returns the backup."""
    proposal_file = Path(session_dir) / "proposal.yaml"
    if not proposal_file.is_file():
        raise FileNotFoundError(f"{proposal_file}: no proposal (no variant passed the statistical guard)")
    overlay = yaml.safe_load(proposal_file.read_text(encoding="utf-8")) or {}
    bad = [path for path in _leaf_paths(overlay) if path not in ALLOWED_SETTINGS]
    if bad:
        raise ValueError(f"the proposal touches settings outside the whitelist: {', '.join(bad)}")
    new_text, diff = proposal_diff(local_file, overlay)
    backup = None
    if local_file.is_file():
        backup = local_file.with_name(f"{local_file.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(local_file, backup)
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text(new_text, encoding="utf-8")
    log(diff or "(no change)")
    log(f"Written {local_file}" + (f" (backup: {backup})" if backup else "") +
        "; comments of the old file are only in the backup. Restart CarlEgid to use it.")
    return backup


def _leaf_paths(data: dict, prefix: str = "") -> list[str]:
    paths = []
    for key, value in data.items():
        dotted = f"{prefix}{key}"
        paths += _leaf_paths(value, dotted + ".") if isinstance(value, dict) else [dotted]
    return paths
