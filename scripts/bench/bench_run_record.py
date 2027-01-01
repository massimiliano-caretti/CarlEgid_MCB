"""
The live record of a benchmark run (AR-33 b): latency, tokens and speeds measured from the turn traces, the cold /
warm start of the run and its measurement fingerprint, and the comparison of two records.

Per turn (one task row; trace_timing reads the trace files the bench saved next to it, engine/agents/runs/turn_trace.py):
  first_token_s     seconds from the request to the first streamed chunk of every model call (the engine measures it)
  prompt_tokens     sum of Ollama's prompt_eval_count (the whole prompt of each call)
  prefill_tokens    the prompt tokens Ollama really read (prefill_new_tokens, engine/llm/residency/prefill_cache.py);
  cached_tokens     the rest of the prompt, served by the prefix cache; calls whose split is unknown are counted
                    in prefill_unknown_calls and left out of both
  prefill_seconds   prompt_eval_duration of the calls with a known split (Ollama times only the uncached part)
  eval_tokens / eval_seconds   eval_count / eval_duration of every call
  num_ctx           the largest num_ctx of the calls (part of the fingerprint)

Per run (run_record over the rows of one run):
  pass_rate                    passed / graded tasks (a task whose check did not run is not graded); judged first
  task_wall_p50_s / _p95_s     the whole task's seconds (row "seconds"); calls_per_turn; peak_ram_mb / peak_vram_mb
                               the highest of the rows (P2-10)
  ttft_median_s / ttft_p95_s   over every model call of the run
  turn_p50_s / turn_p95_s      over the turns (the measured turn seconds, else the row's rounded seconds)
  prompt / prefill / cached tokens in all and per turn; prefill_tps and generation_tps (sum of tokens / sum of
  seconds); start: cold (the model was unloaded first, --cold) / warm (resident at the start) / unknown
  fingerprint: bench_fingerprint.py (model + digest + quantisation + num_ctx, Ollama version, GPU / driver, CPU / RAM, OS)

Percentiles interpolate linearly between the closest ranks (p of n sorted values: index p/100 x (n - 1)).
An older record without these fields loads as "unknown" everywhere and compares without failing.
record.json of a coding-bench run may also carry "waste" (T38: scripts/bench/waste_report.py waste_totals): printed by
format_record, compared with the baseline run's by run_coding_bench, never judged by the gate.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Callable

from bench_fingerprint import OllamaJson, describe_differences, fingerprint_differences
from bench_gate import (COUNT, LATENCY, NOT_COMPARABLE, QUALITY, RATE, RESOURCE, TIME, Limits, compare_metrics,
                        format_rows)

COLD, WARM, UNKNOWN = "cold", "warm", "unknown"
UNLOAD_WAIT_S = 30.0
# The run numbers judged between two records ({name: bench_gate kind})
# (P2-10: the pass rate first, then the whole task's time, then latency, tokens, speed and peak memory)
RECORD_KINDS = {"pass_rate": QUALITY, "task_wall_p95_s": TIME, "ttft_median_s": LATENCY, "ttft_p95_s": LATENCY, "turn_p50_s": TIME, "turn_p95_s": TIME,
                "prompt_tokens_per_turn": COUNT, "prefill_tokens_per_turn": COUNT,
                "prefill_tps": RATE, "generation_tps": RATE, "peak_ram_mb": RESOURCE, "peak_vram_mb": RESOURCE}


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #

def percentile(values: list[float], share: float) -> float | None:
    """The `share` (0..1) percentile, linear between the closest ranks; None for no values."""
    ordered = sorted(v for v in values if isinstance(v, (int, float)))
    if not ordered:
        return None
    position = share * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _round(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(value, digits)


def _rate(tokens: float, seconds: float) -> float | None:
    return round(tokens / seconds, 1) if tokens and seconds > 0 else None


# --------------------------------------------------------------------------- #
# One turn: the numbers of its traces
# --------------------------------------------------------------------------- #

def calls_of(trace_dir: Path) -> list[dict]:
    """The model-call records of every trace file of a turn (unreadable lines skipped)."""
    calls = []
    for path in sorted(Path(trace_dir).glob("*.jsonl")) if Path(trace_dir).is_dir() else []:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("type") == "call":
                calls.append(record)
    return calls


def call_timing(calls: list[dict], turn_s: float | None = None) -> dict:
    """The per-turn numbers of the module docstring from trace call records."""
    timing = {"calls": len(calls), "first_token_s": [], "prompt_tokens": 0, "prefill_tokens": 0, "cached_tokens": 0,
              "prefill_unknown_calls": 0, "prefill_seconds": 0.0, "prefill_timed_tokens": 0, "eval_tokens": 0,
              "eval_seconds": 0.0, "num_ctx": None, "turn_s": _round(turn_s)}
    for call in calls:
        durations = call.get("durations_ns") or {}
        if isinstance(call.get("first_token_s"), (int, float)):
            timing["first_token_s"].append(call["first_token_s"])
        prompt = int(call.get("prompt_eval_count") or 0)
        timing["prompt_tokens"] += prompt
        new = call.get("prefill_new_tokens")
        if isinstance(new, int) and prompt:
            timing["prefill_tokens"] += new
            timing["cached_tokens"] += max(0, prompt - new)
            if durations.get("prompt_eval_duration"):
                timing["prefill_timed_tokens"] += new
                timing["prefill_seconds"] += durations["prompt_eval_duration"] / 1e9
        elif prompt:
            timing["prefill_unknown_calls"] += 1
        if call.get("eval_count") and durations.get("eval_duration"):
            timing["eval_tokens"] += int(call["eval_count"])
            timing["eval_seconds"] += durations["eval_duration"] / 1e9
        num_ctx = (call.get("options") or {}).get("num_ctx")
        if isinstance(num_ctx, int):
            timing["num_ctx"] = max(num_ctx, timing["num_ctx"] or 0)
    timing["prefill_seconds"], timing["eval_seconds"] = round(timing["prefill_seconds"], 4), round(timing["eval_seconds"], 4)
    return timing


def trace_timing(trace_dir: Path, turn_s: float | None = None) -> dict:
    """call_timing of the traces saved in `trace_dir` (no traces: zero calls, the turn seconds only), with per_call."""
    calls = calls_of(trace_dir)
    return {**call_timing(calls, turn_s), "per_call": call_times(calls)}


def _seconds(value) -> float | None:
    return round(value / 1e9, 3) if isinstance(value, (int, float)) else None


def call_times(calls: list[dict]) -> list[dict]:
    """
    Every model call as Ollama timed it, in the fields the OpenAI proxy logs for the other arm of a comparison
    (scripts/bench/ollama_openai_proxy.py): prompt tokens read and prompt seconds, generated tokens and decoding
    seconds, load and total seconds, num_ctx. Ollama's own counts on both sides (its prompt_eval_count leaves out
    what its cache served), so the two arms' reading and decoding times compare call by call.
    """
    found = []
    for call in calls:
        durations = call.get("durations_ns") or {}
        found.append({"prompt_tokens": int(call.get("prompt_eval_count") or 0),
                      "prompt_s": _seconds(durations.get("prompt_eval_duration")),
                      "generated": int(call.get("eval_count") or 0), "eval_s": _seconds(durations.get("eval_duration")),
                      "load_s": _seconds(durations.get("load_duration")),
                      "total_s": _seconds(durations.get("total_duration")),
                      "num_ctx": (call.get("options") or {}).get("num_ctx", call.get("num_ctx"))})
    return found


def time_totals(per_call: list[dict]) -> dict:
    """Sums of call_times (or of the proxy's records): calls, tokens, prompt-reading and decoding seconds, num_ctx."""
    def total(name: str) -> float:
        return sum(float(call.get(name) or 0) for call in per_call)
    contexts = sorted({call["num_ctx"] for call in per_call if isinstance(call.get("num_ctx"), int)})
    return {"calls": len(per_call), "prompt_tokens": int(total("prompt_tokens")), "prompt_s": round(total("prompt_s"), 2),
            "generated": int(total("generated")), "eval_s": round(total("eval_s"), 2),
            "load_s": round(total("load_s"), 2), "total_s": round(total("total_s"), 2), "num_ctx": contexts}


# --------------------------------------------------------------------------- #
# One run: the record
# --------------------------------------------------------------------------- #

def _start_of(rows: list[dict]) -> str:
    starts = {row.get("start") or UNKNOWN for row in rows}
    return starts.pop() if len(starts) == 1 else UNKNOWN


def _fingerprint_of(rows: list[dict]) -> dict | None:
    """The fingerprint most rows carry (the run's model and num_ctx); None for an older run."""
    prints = [row["fingerprint"] for row in rows if isinstance(row.get("fingerprint"), dict) and row["fingerprint"].get("id")]
    if not prints:
        return None
    common = Counter(p["id"] for p in prints).most_common(1)[0][0]
    return next(p for p in prints if p["id"] == common)


def run_record(rows: list[dict]) -> dict:
    """The live record of one run (module docstring); None for a number no row measured."""
    ran = [row for row in rows if not row.get("skipped")]
    timings = [row["timing"] for row in ran if isinstance(row.get("timing"), dict)]
    turns = [t["turn_s"] for t in timings if isinstance(t.get("turn_s"), (int, float))] or \
        [row["seconds"] for row in ran if isinstance(row.get("seconds"), (int, float)) and row["seconds"] > 0]
    ttft = [value for t in timings for value in t.get("first_token_s") or []]

    def total(name: str) -> float:
        return sum(t.get(name) or 0 for t in timings)

    split = [t for t in timings if t.get("calls")]
    walls = [row["seconds"] for row in ran if isinstance(row.get("seconds"), (int, float)) and row["seconds"] > 0]
    graded = [row for row in ran if isinstance(row.get("passed"), bool) and not row.get("check_not_run")]

    def peak(name: str) -> float | None:
        values = [row[name] for row in ran if isinstance(row.get(name), (int, float))]
        return max(values) if values else None
    prompt, prefill, cached = total("prompt_tokens"), total("prefill_tokens"), total("cached_tokens")
    known_split = prefill + cached > 0                # some call told what came from the prefix cache
    return {
        "run": rows[0].get("run") if rows else None, "label": rows[0].get("label") if rows else None,
        "start": _start_of(ran), "turns": len(ran), "calls": int(total("calls")) if timings else None,
        "ttft_median_s": _round(percentile(ttft, 0.5)), "ttft_p95_s": _round(percentile(ttft, 0.95)),
        "turn_p50_s": _round(percentile(turns, 0.5)), "turn_p95_s": _round(percentile(turns, 0.95)),
        "prompt_tokens": int(prompt) if split else None,
        "prefill_tokens": int(prefill) if known_split else None,
        "cached_tokens": int(cached) if known_split else None,
        "prefill_unknown_calls": int(total("prefill_unknown_calls")) if split else None,
        "prompt_tokens_per_turn": _round(prompt / len(split), 1) if split else None,
        "prefill_tokens_per_turn": _round(prefill / len(split), 1) if known_split else None,
        "prefill_tps": _rate(total("prefill_timed_tokens"), total("prefill_seconds")),
        "generation_tps": _rate(total("eval_tokens"), total("eval_seconds")),
        "pass_rate": _round(sum(row["passed"] for row in graded) / len(graded), 4) if graded else None,
        "task_wall_p50_s": _round(percentile(walls, 0.5)), "task_wall_p95_s": _round(percentile(walls, 0.95)),
        "calls_per_turn": _round(total("calls") / len(split), 2) if split else None,
        "peak_ram_mb": peak("peak_ram_mb"), "peak_vram_mb": peak("peak_vram_mb"),
        "fingerprint": _fingerprint_of(ran),
    }


def format_record(record: dict) -> str:
    """The record as a few readable lines."""
    def cell(name: str) -> str:
        value = record.get(name)
        return "unknown" if value is None else str(value)

    return "\n".join([
        f"Live record {cell('label')} ({cell('run')}), {cell('start')} start, {cell('turns')} turn(s), {cell('calls')} call(s)",
        f"  passed               {cell('pass_rate')} of the graded tasks; task wall p50 {cell('task_wall_p50_s')} s, "
        f"p95 {cell('task_wall_p95_s')} s; {cell('calls_per_turn')} model calls per turn",
        f"  peak memory          RAM {cell('peak_ram_mb')} MB, VRAM {cell('peak_vram_mb')} MB",
        f"  time to first token  median {cell('ttft_median_s')} s, p95 {cell('ttft_p95_s')} s",
        f"  seconds per turn     p50 {cell('turn_p50_s')} s, p95 {cell('turn_p95_s')} s",
        f"  prompt tokens        {cell('prompt_tokens')} (read {cell('prefill_tokens')}, from the prefix cache "
        f"{cell('cached_tokens')}, split unknown in {cell('prefill_unknown_calls')} call(s))",
        f"  tokens/s             prefill {cell('prefill_tps')}, generation {cell('generation_tps')}",
        f"  fingerprint          {(record.get('fingerprint') or {}).get('id') or 'unknown'}",
        *_waste_lines(record.get("waste")),
    ])


def _waste_lines(waste: dict | None) -> list[str]:
    """The waste totals of a record (run_coding_bench writes them, scripts/bench/waste_report.py); none: no line."""
    if not isinstance(waste, dict):
        return []

    def pct(name: str) -> str:
        value = waste.get(name)
        return "unknown" if value is None else f"{100 * value:.0f}%"
    return [f"  waste                avoidable generation {pct('avoidable_share')} at most, harness overhead "
            f"{pct('harness_share')}, {waste.get('gen_s_per_turn')} s / {waste.get('tokens_per_turn')} tokens "
            f"generated per turn"]


# --------------------------------------------------------------------------- #
# Two runs: the comparison (cold and warm kept apart, other setups not comparable)
# --------------------------------------------------------------------------- #

def comparability(base: dict, current: dict) -> tuple[bool, list[str]]:
    """(comparable, notes): different known fingerprints or cold vs warm make two records not comparable."""
    notes = []
    differ, unknown = fingerprint_differences(base.get("fingerprint"), current.get("fingerprint"))
    old_start, new_start = base.get("start") or UNKNOWN, current.get("start") or UNKNOWN
    if differ:
        notes.append("NOT COMPARABLE: different setups (" +
                     describe_differences(base["fingerprint"], current["fingerprint"], differ) + ")")
    if UNKNOWN not in (old_start, new_start) and old_start != new_start:
        notes.append(f"NOT COMPARABLE: a {old_start} run against a {new_start} run (cold and warm are kept apart)")
    if unknown:
        notes.append("fingerprint unknown for: " + ", ".join(unknown))
    return not any(note.startswith("NOT COMPARABLE") for note in notes), notes


def compare_records(base: dict, current: dict, limits: Limits | None = None) -> tuple[list[dict], list[str]]:
    """bench_gate rows of RECORD_KINDS (every row "not comparable" when the setups differ) and the notes."""
    comparable, notes = comparability(base, current)
    rows = compare_metrics(base, current, RECORD_KINDS, limits, comparable=comparable)
    return rows, notes


def not_comparable(rows: list[dict]) -> bool:
    return any(row["verdict"] == NOT_COMPARABLE for row in rows)


def baseline_rows(rows: list[dict], label: str, start: str, exclude_run: str | None = None) -> list[dict]:
    """The latest run under `label` with the same start (cold with cold, warm with warm), else the latest one."""
    from coding_bench_results import latest_run_rows

    if start != UNKNOWN:
        same = latest_run_rows([r for r in rows if (r.get("start") or UNKNOWN) == start], label, exclude_run)
        if same:
            return same
    return latest_run_rows(rows, label, exclude_run)


def report_records(base_rows: list[dict], current_rows: list[dict], title: str,
                   limits: Limits | None = None) -> tuple[list[dict], str]:
    """(rows, text) of the live records of two runs: both records, the notes and the bench_gate table."""
    base, current = run_record(base_rows), run_record(current_rows)
    rows, notes = compare_records(base, current, limits)
    text = "\n".join([format_record(base), format_record(current), *notes, format_rows(rows, title)])
    return rows, text


# --------------------------------------------------------------------------- #
# Cold / warm start of a run
# --------------------------------------------------------------------------- #

def _loaded(ollama: OllamaJson) -> list[str] | None:
    answer = ollama("/api/ps", None)
    return None if answer is None else [m.get("name") for m in answer.get("models") or [] if m.get("name")]


def _matches(name: str, model: str | None) -> bool:
    """`model` None / "auto": every loaded model; otherwise the name with or without its :latest tag."""
    return not model or model == "auto" or name in (model, f"{model}:latest") or f"{name}:latest" == model


def start_state(ollama: OllamaJson, model: str | None, cold: bool, wait_s: float = UNLOAD_WAIT_S,
                sleep: Callable[[float], None] = time.sleep) -> str:
    """
    cold=True: unloads the model (Ollama keep_alive 0; with "auto" every loaded model) and waits until /api/ps no
    longer lists it -> "cold" ("unknown" when Ollama cannot be asked or the model stays). Otherwise the state found:
    "warm" when the model is resident, "cold" when it is not, "unknown" when Ollama cannot be asked.
    """
    loaded = _loaded(ollama)
    if loaded is None:
        return UNKNOWN
    resident = [name for name in loaded if _matches(name, model)]
    if not cold:
        return WARM if resident else COLD
    for name in resident:
        ollama("/api/generate", {"model": name, "keep_alive": 0})
    waited = 0.0
    while resident:
        loaded = _loaded(ollama)
        resident = [name for name in loaded or [] if _matches(name, model)]
        if loaded is None or (resident and waited >= wait_s):
            return UNKNOWN
        if resident:
            sleep(1.0)
            waited += 1.0
    return COLD
