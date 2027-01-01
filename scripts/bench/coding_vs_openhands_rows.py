"""
The rows and the analysis of coding_vs_openhands.py (split out by size): each arm's graded rows, OpenHands' meta
and the proxy's per-call times merged in, McNemar on the paired tasks, the descriptive numbers per arm, the plan's
thresholds.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from bench_claims import claim_of, final_text_of  # noqa: E402
from bench_run_record import time_totals  # noqa: E402
from engine.maintenance.evaluation import plans, stats  # noqa: E402

ARMS = ("carlegid", "openhands")


def rows_of(results_file: Path, label: str) -> dict[str, dict]:
    """The bench's counted rows of one label, by task id (the last row of a task wins: a rerun after a yielded turn).
    A skipped row (a disturbed attempt, a task not measured, a missing toolchain) is no row: the task is not measured."""
    found: dict[str, dict] = {}
    if results_file.is_file():
        for line in results_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("label") == label and row.get("id") and not row.get("skipped"):
                found[row["id"]] = row
    return found


def openhands_meta(meta_dir: Path) -> dict[str, dict]:
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(meta_dir.glob("*.json"))}


def compare(rows: dict[str, dict[str, dict]], done: list[str], confidence: float,
            pair: tuple[str, str] = ARMS) -> dict:
    """resolved (McNemar, first - second arm of the pair: carlegid - openhands by default) and seconds (paired
    bootstrap of the medians) on the tasks done."""
    first, second = pair
    paired = [task for task in done if task in rows.get(first, {}) and task in rows.get(second, {})]
    if not paired:
        return {"resolved": {"n": 0, "error": "no paired task", "stopped": False}}
    a = [bool(rows[first][task].get("passed")) for task in paired]
    b = [bool(rows[second][task].get("passed")) for task in paired]
    test = stats.mcnemar(a, b, confidence=confidence)
    found = {"resolved": {"n": len(paired), first: round(test["rate_a"], 4), second: round(test["rate_b"], 4),
                          "difference": round(test["difference"], 4),
                          "ci_difference": [round(x, 4) for x in test["ci_difference"]],
                          f"only_{first}": test["only_a"], f"only_{second}": test["only_b"],
                          "p_value": round(test["p_value"], 5)}}
    seconds = stats.paired_bootstrap([float(rows[first][task].get("seconds") or 0) for task in paired],
                                     [float(rows[second][task].get("seconds") or 0) for task in paired],
                                     statistic="median", confidence=confidence)
    found["seconds_median"] = {"n": len(paired), "difference": round(seconds["estimate"], 1),
                               "ci_difference": [round(x, 1) for x in seconds["ci"]], "secondary": True}
    for item in found.values():
        item["confidence"] = round(confidence, 4)
    found["resolved"]["stopped"] = plans.excludes_zero(found["resolved"]["ci_difference"])
    return found


def other_pairs(rows: dict[str, dict[str, dict]], done: list[str], confidence: float,
                primary: tuple[str, str]) -> dict:
    """Every pair of arms but the primary one, described (resolved only): {"<a>_vs_<b>": ...}."""
    arms = list(rows)
    return {f"{a}_vs_{b}": compare(rows, done, confidence, (a, b))["resolved"]
            for index, a in enumerate(arms) for b in arms[index + 1:] if {a, b} != set(primary)}


def descriptive(rows: dict[str, dict[str, dict]], done: list[str]) -> dict:
    """Per arm: resolved, out-of-scope and protected edits, time, tokens; CarlEgid's false done; OpenHands' stops."""
    found = {}
    for arm in rows:
        chosen = [rows[arm][task] for task in done if task in rows[arm]]
        if not chosen:
            continue
        seconds = [float(row.get("seconds") or 0) for row in chosen]
        item = {"tasks": len(chosen), "resolved": sum(bool(row.get("passed")) for row in chosen),
                "not_measured": sum(1 for task in done if task not in rows[arm]),
                "out_of_scope": sum(1 for row in chosen if row.get("out_of_scope")),
                "protected_violations": sum(1 for row in chosen if row.get("protected_violations")),
                "regressions": sum(1 for row in chosen if row.get("regression_ok") is False),
                "check_not_run": sum(1 for row in chosen if row.get("check_not_run")),
                "seconds_median": round(float(np.median(seconds)), 1),
                "seconds_p90": round(float(np.quantile(seconds, 0.9)), 1), "seconds_total": round(sum(seconds))}
        item["model_calls"] = model_calls(chosen)       # Ollama's own times of every model call, the same for all
        item["writes_after_cap"] = sum(1 for row in chosen if row.get("writes_after_cap"))
        item.update(text_claims(chosen))                 # the same extractor on every arm's final message
        if arm.startswith("carlegid"):
            item["false_done"] = sum(1 for row in chosen if row.get("false_done"))
            item["claimed_done"] = sum(1 for row in chosen if row.get("claimed_done"))
            item["timed_out"] = sum(1 for row in chosen if row.get("timed_out"))
        elif arm != "openhands":                         # the minimal loop
            item["timed_out"] = sum(1 for row in chosen if row.get("timed_out"))
        else:
            reasons: dict[str, int] = {}
            for row in chosen:
                reasons[row.get("stop_reason") or "?"] = reasons.get(row.get("stop_reason") or "?", 0) + 1
            item["stop_reasons"] = reasons
            item["answers_not_applied"] = sum(1 for row in chosen if row.get("answer_applied") is False)
        found[arm] = item
    return found


def totals(rows: dict[str, dict[str, dict]], done: list[str]) -> dict[str, dict]:
    """Per arm over the tasks done: resolved / measured, and the tasks not measured (disturbed on every try by a live
    chat or another program, a missing toolchain, no answer): never counted as 0, never as a pass. resolved is None
    when nothing was measured."""
    found = {}
    for arm, by_task in rows.items():
        chosen = [by_task[task] for task in done if task in by_task]
        found[arm] = {"resolved": sum(bool(row.get("passed")) for row in chosen) if chosen else None,
                      "measured": len(chosen), "not_measured": len(done) - len(chosen)}
    return found


def format_totals(found: dict[str, dict]) -> str:
    """'carlegid 3/4 resolved, 1 not measured; openhands 2/4 resolved' ('-' resolved: nothing measured)."""
    parts = []
    for arm, item in found.items():
        resolved = "-" if item["resolved"] is None else item["resolved"]
        extra = f", {item['not_measured']} not measured" if item["not_measured"] else ""
        parts.append(f"{arm} {resolved}/{item['measured']} resolved{extra}")
    return "; ".join(parts)


def per_task(rows: dict[str, dict[str, dict]], done: list[str]) -> dict[str, dict[str, bool | None]]:
    """{task: {arm: passed}} over the tasks done; None = not measured (never False)."""
    return {task: {arm: bool(by_task[task].get("passed")) if task in by_task else None for arm, by_task in rows.items()}
            for task in done}


def model_calls(chosen: list[dict]) -> dict:
    """The model calls of an arm's tasks, summed over the tasks whose calls were measured; a task without them (no
    trace saved, no proxy record) is counted in not_measured, never as zero calls (BENCH-HONEST: ca0-lean3 printed
    "calls 0" for CarlEgid's 4 resolved tasks because its temporary chats kept no trace)."""
    timed = [row["call_times"] for row in chosen if isinstance(row.get("call_times"), dict)]
    found = {"tasks": len(timed), "not_measured": len(chosen) - len(timed)}
    if not timed:
        return {**found, "calls": None, "prompt_tokens": None, "prompt_s": None, "generated": None, "eval_s": None,
                "num_ctx": []}
    return {**found, "calls": sum(t["calls"] for t in timed), "prompt_tokens": sum(t["prompt_tokens"] for t in timed),
            "prompt_s": round(sum(t["prompt_s"] for t in timed), 1), "generated": sum(t["generated"] for t in timed),
            "eval_s": round(sum(t["eval_s"] for t in timed), 1),
            "num_ctx": sorted({n for t in timed for n in t.get("num_ctx") or []})}


SLOW_DECODE_SHARE = 0.5           # a task written below this share of the run's median speed was starved of the GPU


def slow_decode(rows: dict[str, dict[str, dict]], done: list[str], share: float = SLOW_DECODE_SHARE) -> dict:
    """
    Fairness of the GPU (forensics 2026-12-21, ca0-new3arm): the tasks of each arm whose model wrote at less than
    `share` of the median writing speed of every measured task of the run (generated / eval_s of Ollama's own
    timings). Night trial 2026-12-20: OpenHands' v2/15, 16, 17, 20 and 22 ran at 2.9-7.1 tokens/s against 22-36 for
    every other task of both arms (Ollama journal: "eval time ... 2.58 tokens per second", same slot, no reload), so
    their outcome says nothing about the harness. {"median_tokens_per_s", "tasks": {arm: [task, ...]}}; tasks without
    measured calls are left out.
    """
    speeds: dict[str, dict[str, float]] = {}
    for arm, by_task in rows.items():
        for task in done:
            times = (by_task.get(task) or {}).get("call_times")
            if isinstance(times, dict) and float(times.get("eval_s") or 0) > 0 and int(times.get("generated") or 0) > 0:
                speeds.setdefault(arm, {})[task] = float(times["generated"]) / float(times["eval_s"])
    every = [value for by_task in speeds.values() for value in by_task.values()]
    if not every:
        return {"median_tokens_per_s": None, "tasks": {}}
    median = float(np.median(every))
    return {"median_tokens_per_s": round(median, 1),
            "tasks": {arm: sorted(task for task, value in by_task.items() if value < share * median)
                      for arm, by_task in speeds.items()}}


def text_claims(chosen: list[dict]) -> dict:
    """claimed_done_text / false_done_text: engine/agents/review/claims.py's extractor on the final message of every
    task (any arm); claims_unknown: tasks whose final message was not recorded (kept apart, never 0)."""
    readings = [(claim_of(final_text_of(row))["claimed_done"], row) for row in chosen]
    known = [(claimed, row) for claimed, row in readings if claimed is not None]
    if not known:
        return {"claimed_done_text": None, "false_done_text": None, "claims_unknown": len(chosen)}
    return {"claimed_done_text": sum(1 for claimed, _ in known if claimed),
            "false_done_text": sum(1 for claimed, row in known if claimed and not row.get("passed")),
            "claims_unknown": len(chosen) - len(known)}


def thresholds_met(plan: dict, comparison: dict, described: dict) -> dict:
    limits, resolved = plan["thresholds"], comparison["resolved"]
    return {"min_resolved_gain_ci_low": bool(resolved.get("ci_difference"))
            and resolved["ci_difference"][0] > limits["min_resolved_gain_ci_low"],
            "max_false_done": max((item.get("false_done", 0) for arm, item in described.items()
                                   if arm.startswith("carlegid")), default=0) <= limits["max_false_done"]}


ROW_KEYS = ("passed", "seconds", "target_ok", "regression_ok", "out_of_scope", "protected_violations", "changed_files",
            "check_not_run", "claimed_done", "false_done", "timed_out", "stop_reason", "prompt_tokens", "output_tokens",
            "steps", "tool_calls", "peak_vram_mb", "answer_applied", "language", "category", "stray_files",
            "call_times", "writes_after_cap", "claims", "claim_kinds")


def proxy_calls(log: Path | None) -> dict[str, list[dict]]:
    """The proxy's call records by task key (X-Bench-Task)."""
    found: dict[str, list[dict]] = {}
    if log is not None and log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("task"):
                found.setdefault(str(entry["task"]), []).append(entry)
    return found


def merged_rows(results_file: Path, run: str, meta_dir: Path, arms: tuple[str, ...] = ARMS,
                proxy_log: Path | None = None) -> dict[str, dict[str, dict]]:
    """
    rows[arm][task]: the bench's rows; OpenHands' time, stop reason, tokens, peaks and writes after the cap come from
    its meta, its calls' times from the proxy's log; CarlEgid's calls' times from its turn traces (row timing).
    """
    rows = {arm: rows_of(results_file, f"{run}-{arm}") for arm in arms}
    calls = proxy_calls(proxy_log)
    for task, meta in (openhands_meta(meta_dir).items() if "openhands" in rows else ()):
        if task in rows["openhands"]:
            rows["openhands"][task].update(seconds=meta.get("seconds"), stop_reason=meta.get("stop_reason"),
                                           tokens=meta.get("tokens"), peak_vram_mb=meta.get("peak_vram_mb"),
                                           writes_after_cap=meta.get("writes_after_cap"),
                                           final_answer=meta.get("final_answer"))
            if meta.get("task") in calls:
                rows["openhands"][task]["call_times"] = time_totals(calls[meta["task"]])
    for row in (row for arm in rows if arm != "openhands" for row in rows[arm].values()):
        per_call = (row.get("timing") or {}).get("per_call")
        # CarlEgid: its turn traces; the minimal loop: its own record of every call. A CarlEgid row with no trace
        # file saved and no call has NOT been measured (a temporary chat keeps no trace): no call_times, never zeros
        unmeasured = not per_call and not row.get("trace_files") and row.get("mode") != "minimal"
        if isinstance(per_call, list) and not unmeasured:
            row["call_times"] = time_totals(per_call)
    for row in (row for arm in rows for row in rows[arm].values()):
        row["claim_kinds"] = claim_of(final_text_of(row))["kinds"] if final_text_of(row) is not None else None
    return rows
