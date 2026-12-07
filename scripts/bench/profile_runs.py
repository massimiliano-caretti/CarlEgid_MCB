"""
Per-phase performance profile of CarlEgid turns: where the time and the tokens go.

Sources (any combination, all read-only):
  --label L [--run R]   a coding-benchmark run (scripts/bench/run_coding_bench.py): for every task the files saved in
                        data/bench/runs/<run>/v2/<task>/ — events.jsonl (the stream as the client saw it, with
                        times), run.json (Run page data: task store timeline) and traces/*.jsonl (turn traces with
                        the Ollama durations)
  --dir PATH            one such task folder, or a run folder (every task folder below it)
  --chat ID             a chat: her task store (read-only) and its traces (data/traces/<chat>/); --data-dir: another

What it computes, per turn and in total:
  - wall-clock time per phase (client view, from the activity/status events): queue / waiting for the GPU,
    model load, prompt processing (prefill), generation, every tool by name, verification by step
    (baseline / impact / full / flaky re-run / red-green / static / security / mutation / app / re-read),
    review, compaction, waiting for permissions, other
  - model time from Ollama's own durations: load_duration, prompt_eval_duration (prefill), eval_duration
    (generation) and the time before Ollama started the request (queue + transfer = wall - total_duration)
  - tokens per phase (prompt / generated tokens of the model calls that ended in that phase)
  - prefix-cache effectiveness: per step, the share of the prompt that did not have to be evaluated again
    (from prompt_eval_count against the estimated prompt size, or from the prefill speed against the cold speed
    when the backend reports the whole prompt; see cache_stats) and the share of messages kept identical from the
    previous request (prefix stability on CarlEgid's side)
  - the slowest model calls and tool calls
Without traces (trace mode off) the model split falls back to the task store numbers (first token time as
prefill, generated tokens / speed as generation); without events.jsonl the phases come from the task store.

Usage:
    python scripts/bench/profile_runs.py --label v2-a                 # latest run with that label
    python scripts/bench/profile_runs.py --label v2-a --run 20261006_101500 --out profile.md
    python scripts/bench/profile_runs.py --dir data/bench/runs/20261006_101500
    python scripts/bench/profile_runs.py --chat 5f1c... [--data-dir data]
    python scripts/bench/profile_runs.py --routing [--data-dir data]  # misroute rate per router reason, every chat
    python scripts/bench/profile_runs.py --delegation [--data-dir data]   # offers chosen / ignored, delegation outcomes
    python scripts/bench/profile_runs.py --rewrites [--data-dir copy]  # final rewrites per reason (rewrite_counts.py)
Output: a Markdown report (stdout, or --out FILE); --json also writes the numbers.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

PROJECT_DIR = Path(__file__).resolve().parents[2]
if str(PROJECT_DIR) not in sys.path:               # the engine's modules (tool-call telemetry rates)
    sys.path.insert(0, str(PROJECT_DIR))
from engine.storage.space_files import every_space_file, read_only, task_parts  # noqa: E402 - once on the path
RESULTS_DIR = PROJECT_DIR / "data" / "bench"
CHARS_PER_TOKEN = 4.0             # rough prompt size estimate from the characters of the request

# activity phase (engine/agents/runs/activity.py) -> profile phase
ACTIVITY_PHASES = {
    "queued": "queue", "waiting_gpu": "queue", "loading_model": "model_load", "reading_prompt": "prefill",
    "thinking": "generation", "writing": "generation", "waiting_permission": "permission",
    "compacting": "compaction", "verifying": "verification", "reviewing": "review", "working": "other",
}
# status templates (English keys) -> profile phase; checked in order, first match wins
STATUS_PHASES = (
    ("Analysing the problem", "analysis"),
    ("before the first change (baseline)", "verification:baseline"),
    ("tests related to the changes", "verification:impact"),
    ("to check if they are flaky", "verification:flaky"),
    ("running the full test suite", "verification:full"),
    ("running the project's tests", "verification:full"),
    ("fail without the code change", "verification:red-green"),
    ("static checks", "verification:static"),
    ("security checks", "verification:security"),
    ("mutation testing", "verification:mutation"),
    ("headless browser", "verification:app"),
    ("reading the changes again", "verification:re-read"),
    ("Checking the code changes", "verification"),
    ("Independent review", "review"),
    ("Checking the review findings", "review"),
    ("Checking the result", "review"),
    ("Compacting the context", "compaction"),
    ("In the queue", "queue"),
    ("Waiting for the GPU", "queue"),
    ("still loading", "model_load"),
)
# task store "test" sources -> verification step
TEST_SOURCES = {"baseline": "baseline", "impact": "impact", "final": "impact", "full": "full", "redgreen": "red-green",
                "flaky_rerun": "flaky", "static": "static", "verification": "full", "run_tests": "agent run_tests",
                "shell": "agent shell", "agent": "agent run_tests"}


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #

@dataclass
class Turn:
    name: str
    events: list[dict] = field(default_factory=list)      # events.jsonl (client view), may be empty
    timeline: list[dict] = field(default_factory=list)    # task store timeline (run.json / database)
    traces: list[dict] = field(default_factory=list)      # turn trace records, in order
    meta: dict = field(default_factory=dict)              # result row of the benchmark (passed, seconds...)


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def load_task_dir(folder: Path, meta: dict | None = None) -> Turn:
    folder = Path(folder)
    turn = Turn(name=(meta or {}).get("task") or folder.name, meta=dict(meta or {}))
    turn.events = read_jsonl(folder / "events.jsonl")
    try:
        view = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        turn.timeline = list(view.get("timeline") or [])
    except (OSError, ValueError):
        pass
    for trace in sorted((folder / "traces").glob("*.jsonl")) if (folder / "traces").is_dir() else []:
        turn.traces.extend(read_jsonl(trace))
    turn.traces.sort(key=lambda r: r.get("time") or 0)
    return turn


def _is_task_dir(folder: Path) -> bool:
    return any((folder / name).exists() for name in ("events.jsonl", "run.json", "traces"))


def load_dir(folder: Path) -> list[Turn]:
    folder = Path(folder)
    if _is_task_dir(folder):
        return [load_task_dir(folder)]
    return [load_task_dir(p) for p in sorted(folder.rglob("*")) if p.is_dir() and _is_task_dir(p)]


def load_label(label: str | None, run: str | None = None, results_dir: Path = RESULTS_DIR) -> list[Turn]:
    rows = read_jsonl(Path(results_dir) / "results.jsonl")
    rows = [r for r in rows if (label is None or r.get("label") == label) and r.get("artifacts")]
    if run is None and rows:
        run = max(r.get("run") or "" for r in rows)
    turns = []
    for row in rows:
        if row.get("run") != run:
            continue
        artifacts = Path(row["artifacts"])
        folder = artifacts if artifacts.is_absolute() else Path(results_dir) / artifacts
        turn = load_task_dir(folder, row)
        if row.get("repeat"):
            turn.name = f"{turn.name}#{row['repeat']}"
        turns.append(turn)
    return turns


def _safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text or "chat")[:80] or "chat"


def load_chat(chat_id: str, data_dir: Path) -> list[Turn]:
    """Runs of a chat from the task store (read-only) and their trace files."""
    turns = []
    for database in every_space_file(Path(data_dir)):             # the task store lives with the chat, in its space
        turns += _chat_turns(database, chat_id, data_dir)
    return turns


def _chat_turns(database: Path, chat_id: str, data_dir: Path) -> list[Turn]:
    turns, connection = [], read_only(database)
    try:
        connection.row_factory = sqlite3.Row
        runs = connection.execute("SELECT * FROM task_runs WHERE conversation_id = ? ORDER BY started_at",
                                  (chat_id,)).fetchall()
        for run in runs:
            timeline = []
            for row in connection.execute("SELECT seq, kind, at, step, data FROM task_events WHERE run_id = ? ORDER BY seq",
                                          (run["id"],)):
                try:
                    data = json.loads(row["data"])
                except ValueError:
                    data = {}
                timeline.append({"seq": row["seq"], "kind": row["kind"], "at": row["at"], "step": row["step"], **data})
            turn = Turn(name=f"{run['id'][:12]} {str(run['request_text'] or '')[:40]!r}", timeline=timeline,
                        meta={"status": run["status"], "model": run["model"]})
            try:
                names = json.loads(run["trace_files"] or "[]")
            except ValueError:
                names = []
            folder = Path(data_dir) / "traces" / _safe_name(chat_id)
            for name in names:
                turn.traces.extend(read_jsonl(folder / name))
            turn.traces.sort(key=lambda r: r.get("time") or 0)
            turns.append(turn)
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc):                      # a space whose chats never ran a task: nothing
            raise SystemExit(f"cannot read the task store of {database}: {exc}")
    except sqlite3.Error as exc:
        raise SystemExit(f"cannot read the task store of {database}: {exc}")
    finally:
        connection.close()
    return turns


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def status_phase(event: dict) -> str | None:
    text = str(event.get("key") or event.get("text") or "")
    for marker, phase in STATUS_PHASES:
        if marker in text:
            return phase
    return None


def activity_phase(event: dict) -> str | None:
    phase = str(event.get("phase") or "")
    if not phase or phase == "done":
        return None
    if phase.startswith("tool:"):
        return phase
    return ACTIVITY_PHASES.get(phase, "other")


GENERIC_ACTIVITY = {"prefill", "generation", "other", "verification", "review"}


def phase_segments(events: list[dict]) -> list[tuple[float, float, str]]:
    """
    (start, end, phase) intervals of the client timeline. Activity events set the phase; a status event of a
    known step (initial analysis, verification step, review, compaction) sets a "sticky" phase that generic
    activity changes (reading the prompt, thinking, writing, verifying...) do not override: only a new agent step
    (message_start), a tool call, a permission request or the end of the turn do. A permission request lasts
    until it is resolved.
    """
    ordered = sorted((e for e in events if isinstance(e.get("t"), (int, float))), key=lambda e: e["t"])
    if not ordered:
        return []
    segments: list[tuple[float, float, str]] = []
    current, since = "queue", ordered[0]["t"]
    sticky = False
    permission_from: str | None = None
    end_time = ordered[-1]["t"]

    def switch(phase: str, moment: float, from_status: bool = False) -> None:
        nonlocal current, since, sticky
        sticky = from_status
        if phase == current:
            return
        if moment > since:
            segments.append((since, moment, current))
        current, since = phase, moment

    for event in ordered:
        kind, moment = event.get("type"), event["t"]
        if kind == "bench_end":
            end_time = moment
            break
        if kind == "activity":
            if event.get("phase") == "done":
                end_time = moment
                switch("done", moment)
                continue
            phase = activity_phase(event)
            if phase is None or (sticky and phase in GENERIC_ACTIVITY) or current == "permission":
                continue
            switch(phase, moment)
        elif kind == "status":
            phase = status_phase(event)
            if phase is not None:
                switch(phase, moment, from_status=True)
        elif kind == "permission_request":
            if current != "permission":
                permission_from = current
            switch("permission", moment)
        elif kind == "permission_resolved":
            switch(permission_from or "other", moment)
            permission_from = None
        elif kind == "tool_call" and event.get("name"):
            switch(f"tool:{event['name']}", moment)
        elif kind == "message_start":
            switch("prefill", moment)
    if current != "done" and end_time > since:
        segments.append((since, end_time, current))
    return [s for s in segments if s[2] != "done"]


def phase_seconds(segments: Iterable[tuple[float, float, str]]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for start, end, phase in segments:
        totals[phase] = totals.get(phase, 0.0) + max(0.0, end - start)
    return totals


def _ns(value: Any) -> float:
    return (value or 0) / 1e9


def model_calls(turn: Turn) -> list[dict]:
    """
    One dict per model call: kind, end time, wall/load/prefill/generation/queue seconds, prompt_eval_count,
    eval_count, estimated prompt tokens, messages shared with the previous request. Traces first (Ollama
    durations); otherwise the task store model_call events (approximate split).
    """
    calls = []
    trace_calls = [r for r in turn.traces if r.get("type") == "call"]
    if trace_calls:
        previous: list = []
        tools: list = []
        previous_count = 0
        for record in trace_calls:
            messages = previous[:record.get("shared_prefix") or 0] + list(record.get("messages") or [])
            previous = messages
            if "tools" in record:
                tools = record.get("tools") or []
            durations = record.get("durations_ns") or {}
            total = _ns(durations.get("total_duration"))
            wall = record.get("wall_s")
            size_chars = len(json.dumps(messages, ensure_ascii=False, default=str)) + \
                len(json.dumps(tools, ensure_ascii=False, default=str))
            calls.append({
                "source": "trace", "kind": record.get("kind") or "step", "t": record.get("time"),
                "wall_s": wall, "load_s": _ns(durations.get("load_duration")),
                "prefill_s": _ns(durations.get("prompt_eval_duration")), "gen_s": _ns(durations.get("eval_duration")),
                "queue_s": max(0.0, (wall or 0) - total) if total and wall is not None else None,
                "prompt_eval_count": record.get("prompt_eval_count"), "eval_count": record.get("eval_count"),
                "prompt_tokens_est": round(size_chars / CHARS_PER_TOKEN),
                "message_count": record.get("message_count") or len(messages),
                "shared_prefix": record.get("shared_prefix") or 0, "previous_count": previous_count,
                "first_token_s": record.get("first_token_s"),
                "tool_calls": [c.get("name") for c in record.get("tool_calls") or [] if isinstance(c, dict)],
                "num_ctx": (record.get("options") or {}).get("num_ctx"),
            })
            previous_count = record.get("message_count") or len(messages)
            if record.get("kind") == "analysis":
                previous_count -= 1          # its own request is a branch: step 1 extends the rest of it
        return calls
    for event in turn.timeline:
        if event.get("kind") != "model_call":
            continue
        eval_tokens = event.get("eval_tokens") or 0
        speed = event.get("tokens_per_s")
        first = event.get("first_token_s")
        calls.append({
            "source": "store", "kind": event.get("call_kind") or "step", "t": event.get("at"),
            "wall_s": event.get("duration_s"), "load_s": None, "prefill_s": first,
            "gen_s": eval_tokens / speed if speed else None, "queue_s": None,
            "prompt_eval_count": event.get("prompt_tokens"), "eval_count": eval_tokens,
            "prompt_tokens_est": None, "message_count": None, "shared_prefix": None, "first_token_s": first,
            "tool_calls": list(event.get("tool_calls") or []), "num_ctx": event.get("num_ctx"),
        })
    return calls


def tool_stats(turn: Turn) -> dict[str, dict]:
    """name -> {count, seconds, errors, max_s}: task store first, then traces, then the client events."""
    records = [(e.get("name"), e.get("duration_s"), e.get("ok")) for e in turn.timeline if e.get("kind") == "tool"]
    if not records:
        records = [(r.get("name"), r.get("duration_s"), r.get("ok")) for r in turn.traces if r.get("type") == "tool"]
    if not records:
        started: dict[str, tuple[str, float]] = {}
        for event in sorted(turn.events, key=lambda e: e.get("t") or 0):
            if event.get("type") == "tool_call":
                started[str(event.get("id"))] = (event.get("name"), event.get("t") or 0)
            elif event.get("type") == "tool_result":
                name, moment = started.pop(str(event.get("id")), (event.get("name"), None))
                records.append((name, (event.get("t") or 0) - moment if moment is not None else None, event.get("ok")))
    stats: dict[str, dict] = {}
    for name, seconds, ok in records:
        item = stats.setdefault(str(name or "?"), {"count": 0, "seconds": 0.0, "errors": 0, "max_s": 0.0})
        item["count"] += 1
        item["seconds"] += seconds or 0.0
        item["max_s"] = max(item["max_s"], seconds or 0.0)
        if ok is False:
            item["errors"] += 1
    return stats


def verification_runs(turn: Turn) -> dict[str, dict]:
    """Verification step -> {count, seconds, failed}: the "test" events of the task store (exact durations)."""
    steps: dict[str, dict] = {}
    for event in turn.timeline:
        if event.get("kind") != "test":
            continue
        source = str(event.get("source") or "?")
        step = TEST_SOURCES.get(source, source)
        if event.get("in_copy") and step == "impact":
            step = "red-green"
        item = steps.setdefault(step, {"count": 0, "seconds": 0.0, "failed": 0})
        item["count"] += 1
        item["seconds"] += event.get("duration_s") or 0.0
        if event.get("ok") is False:
            item["failed"] += 1
    return steps


def phase_of_time(segments: list[tuple[float, float, str]], moment: float | None) -> str | None:
    if moment is None:
        return None
    for start, end, phase in segments:
        if start <= moment <= end:
            return phase
    return None


def _token_bucket(call: dict, phase: str | None) -> str:
    if call.get("kind") == "compaction":
        return "compaction"
    if phase is None or phase in ("prefill", "generation", "queue", "model_load", "other") or phase.startswith("tool:"):
        return "agent steps"
    if phase.startswith("verification"):
        return "verification / fix rounds"
    return phase


def tokens_per_phase(calls: list[dict], segments: list[tuple[float, float, str]]) -> dict[str, dict]:
    totals: dict[str, dict] = {}
    for call in calls:
        bucket = _token_bucket(call, phase_of_time(segments, call.get("t")))
        item = totals.setdefault(bucket, {"calls": 0, "prompt_tokens": 0, "eval_tokens": 0})
        item["calls"] += 1
        item["prompt_tokens"] += call.get("prompt_eval_count") or 0
        item["eval_tokens"] += call.get("eval_count") or 0
    return totals


def cache_stats(calls: list[dict]) -> dict:
    """
    Prefix-cache effectiveness over the agent steps of the traces (compaction calls excluded).

    Two estimates of the share of the prompt that did NOT have to be evaluated again, per step after the first:
      - by count: 1 - prompt_eval_count / estimated prompt size, for backends that count only the new tokens;
      - by time: 1 - prefill_s x cold speed / prompt_eval_count, where the cold speed is the prefill speed of the
        steps that shared nothing with the previous request (the first step of a turn), for backends that report
        the whole prompt in prompt_eval_count (recent Ollama versions) but evaluate only the new part.
    The count estimate is used when it shows reuse (> 20%), the time estimate otherwise.
    """
    rows = [c for c in calls if c.get("source") == "trace" and c.get("kind", "step") == "step" and c.get("prompt_eval_count")]
    if not rows:
        return {"steps": 0}
    speeds = [c["prompt_eval_count"] / c["prefill_s"] for c in rows if c.get("prefill_s")]
    # Cold speed: any call of the turn that shared nothing with the previous request (the first step, or the
    # initial analysis that precedes it); compaction calls excluded
    cold = [c["prompt_eval_count"] / c["prefill_s"] for c in calls
            if c.get("source") == "trace" and c.get("kind") != "compaction" and c.get("prompt_eval_count")
            and c.get("prefill_s") and not c.get("shared_prefix")]
    cold_speed = statistics.median(cold) if cold else (min(speeds) if speeds else None)
    reuse, methods = [], {"count": 0, "time": 0}
    for call in rows:
        if not call.get("shared_prefix"):
            continue
        by_count = 1 - call["prompt_eval_count"] / call["prompt_tokens_est"] if call.get("prompt_tokens_est") else None
        by_time = 1 - call["prefill_s"] * cold_speed / call["prompt_eval_count"] \
            if cold_speed and call.get("prefill_s") is not None else None
        if by_count is not None and by_count > 0.2:
            value, methods["count"] = by_count, methods["count"] + 1
        elif by_time is not None:
            value, methods["time"] = by_time, methods["time"] + 1
        else:
            continue
        call["cache_reuse"] = round(max(0.0, min(1.0, value)), 3)
        reuse.append(call["cache_reuse"])
    # 1.0 = the whole previous request is the prefix of this one (only new messages appended)
    stable = [min(1.0, c["shared_prefix"] / c["previous_count"]) for c in rows if c.get("previous_count")]
    broken = sum(1 for c in rows if c.get("previous_count") and c["shared_prefix"] < c["previous_count"])
    return {
        "steps": len(rows), "evaluated_tokens": sum(c["prompt_eval_count"] for c in rows),
        "estimated_prompt_tokens": sum(c.get("prompt_tokens_est") or 0 for c in rows),
        "cold_prefill_tokens_per_s": round(cold_speed, 1) if cold_speed else None,
        "median_prefill_tokens_per_s": round(statistics.median(speeds), 1) if speeds else None,
        "median_reuse_after_first": round(statistics.median(reuse), 3) if reuse else None,
        "reuse_method": max(methods, key=methods.get) if reuse else None,
        "full_reprocess_steps": sum(1 for r in reuse if r < 0.2), "estimated_steps": len(reuse),
        "median_messages_kept": round(statistics.median(stable), 3) if stable else None,
        "prefix_changed_steps": broken,
    }


def strategy_decisions(turn: Turn) -> list[dict]:
    """Decisions of the adaptive strategy budget (engine/agents/strategy/strategy_budget/): task store first, then traces."""
    found = [e for e in turn.timeline if e.get("kind") == "decision" and e.get("type") == "strategy_budget"]
    if not found:
        found = [r for r in turn.traces if r.get("type") == "event" and r.get("kind") == "strategy_budget"]
    return [{"strategy": e.get("strategy"), "action": e.get("action"), "est_s": e.get("est_s"),
             "left_s": e.get("left_s"), "text": e.get("text")} for e in found]


def tool_call_telemetry(turn: Turn) -> dict[str, dict[str, int]]:
    """
    How the model's tool calls arrived (engine/agents/tool_choice/tool_telemetry.py): {model: {outcome: count}}, from the
    "tool_call_telemetry" decisions of the task store, else from the trace events.
    """
    found = [e for e in turn.timeline if e.get("kind") == "decision" and e.get("type") == "tool_call_telemetry"]
    if not found:
        found = [r for r in turn.traces if r.get("type") == "event" and r.get("kind") == "tool_call_telemetry"]
    per_model: dict[str, dict[str, int]] = {}
    for event in found:
        counts = per_model.setdefault(str(event.get("model") or turn.meta.get("model") or "?"), {})
        for item in event.get("outcomes") or []:
            outcome, _, count = str(item).partition(":")
            counts[outcome] = counts.get(outcome, 0) + int(count or 0)
    return per_model


@dataclass
class Profile:
    name: str
    meta: dict
    wall_s: float
    phases: dict[str, float]
    model: dict[str, float]
    tools: dict[str, dict]
    verification: dict[str, dict]
    tokens: dict[str, dict]
    cache: dict
    calls: list[dict]
    sources: list[str]
    strategies: list[dict] = field(default_factory=list)   # adaptive strategy budget decisions (strategy_budget.py)
    telemetry: dict[str, dict[str, int]] = field(default_factory=dict)   # tool-call outcomes per model


def profile_turn(turn: Turn) -> Profile:
    segments = phase_segments(turn.events)
    calls = model_calls(turn)
    phases = phase_seconds(segments)
    if not phases:                                     # no client events: phases from the task store
        tools = tool_stats(turn)
        for name, item in tools.items():
            phases[f"tool:{name}"] = item["seconds"]
        for step, item in verification_runs(turn).items():
            phases[f"verification:{step}"] = phases.get(f"verification:{step}", 0.0) + item["seconds"]
        for call in calls:
            bucket = "compaction" if call["kind"] == "compaction" else None
            if bucket:
                phases[bucket] = phases.get(bucket, 0.0) + (call.get("wall_s") or 0)
            else:
                phases["prefill"] = phases.get("prefill", 0.0) + (call.get("prefill_s") or 0)
                phases["generation"] = phases.get("generation", 0.0) + (call.get("gen_s") or 0)
                phases["model_load"] = phases.get("model_load", 0.0) + (call.get("load_s") or 0)
    wall = (segments[-1][1] - segments[0][0]) if segments else float(turn.meta.get("seconds") or sum(phases.values()))
    model = {"calls": len(calls), "wall_s": sum(c.get("wall_s") or 0 for c in calls),
             "load_s": sum(c.get("load_s") or 0 for c in calls), "prefill_s": sum(c.get("prefill_s") or 0 for c in calls),
             "gen_s": sum(c.get("gen_s") or 0 for c in calls), "queue_s": sum(c.get("queue_s") or 0 for c in calls),
             "prompt_tokens": sum(c.get("prompt_eval_count") or 0 for c in calls),
             "eval_tokens": sum(c.get("eval_count") or 0 for c in calls)}
    sources = [name for name, present in (("events", bool(turn.events)), ("store", bool(turn.timeline)),
                                          ("traces", bool(turn.traces))) if present]
    return Profile(turn.name, turn.meta, wall, phases, model, tool_stats(turn), verification_runs(turn),
                   tokens_per_phase(calls, segments), cache_stats(calls), calls, sources, strategy_decisions(turn),
                   tool_call_telemetry(turn))


def merge_profiles(profiles: list[Profile]) -> Profile:
    phases: dict[str, float] = {}
    model: dict[str, float] = {}
    tools: dict[str, dict] = {}
    verification: dict[str, dict] = {}
    tokens: dict[str, dict] = {}
    calls: list[dict] = []
    for p in profiles:
        for key, value in p.phases.items():
            phases[key] = phases.get(key, 0.0) + value
        for key, value in p.model.items():
            model[key] = model.get(key, 0) + value
        for group, target in ((p.tools, tools), (p.verification, verification), (p.tokens, tokens)):
            for key, item in group.items():
                merged = target.setdefault(key, {})
                for field_name, value in item.items():
                    merged[field_name] = (max(merged.get(field_name, 0), value) if field_name == "max_s"
                                          else merged.get(field_name, 0) + value)
        calls.extend({**c, "task": p.name} for c in p.calls)
    telemetry: dict[str, dict[str, int]] = {}
    for p in profiles:
        for model_name, counts in p.telemetry.items():
            merged = telemetry.setdefault(model_name, {})
            for outcome, count in counts.items():
                merged[outcome] = merged.get(outcome, 0) + count
    return Profile("ALL", {}, sum(p.wall_s for p in profiles), phases, model, tools, verification, tokens,
                   cache_stats(calls), calls, sorted({s for p in profiles for s in p.sources}),
                   [{**d, "task": p.name} for p in profiles for d in p.strategies], telemetry)


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

PHASE_ORDER = ("queue", "model_load", "analysis", "prefill", "generation", "permission", "compaction", "review",
               "verification")


def _phase_key(name: str) -> tuple:
    head = name.split(":", 1)[0]
    rank = PHASE_ORDER.index(head) if head in PHASE_ORDER else (len(PHASE_ORDER) if head == "tool" else len(PHASE_ORDER) + 1)
    return (rank, name)


def _fmt(value: Any, digits: int = 1) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _pct(part: float, whole: float) -> str:
    return f"{part * 100 / whole:.0f}%" if whole else "-"


def format_report(profiles: list[Profile], title: str = "Performance profile", top: int = 10) -> str:
    total = merge_profiles(profiles)
    lines = [f"# {title}", "", f"{len(profiles)} turn(s); data: {', '.join(total.sources) or 'none'}; "
             f"wall clock {total.wall_s:.0f} s; model calls {int(total.model.get('calls', 0))}.", ""]

    lines += ["## Wall-clock time per phase", "", "| phase | seconds | share |", "|---|---:|---:|"]
    whole = sum(total.phases.values())
    for name in sorted(total.phases, key=_phase_key):
        lines.append(f"| {name} | {total.phases[name]:.1f} | {_pct(total.phases[name], whole)} |")

    m = total.model
    lines += ["", "## Model time (Ollama durations)", "",
              "| calls | wall s | queue/transfer s | load s | prefill s | generation s | prompt tokens | generated tokens |",
              "|---:|---:|---:|---:|---:|---:|---:|---:|",
              f"| {int(m.get('calls', 0))} | {m.get('wall_s', 0):.1f} | {m.get('queue_s', 0):.1f} | {m.get('load_s', 0):.1f} | "
              f"{m.get('prefill_s', 0):.1f} | {m.get('gen_s', 0):.1f} | {int(m.get('prompt_tokens', 0))} | "
              f"{int(m.get('eval_tokens', 0))} |"]
    if m.get("gen_s"):
        lines.append(f"\nGeneration speed {m['eval_tokens'] / m['gen_s']:.1f} tokens/s"
                     + (f", prefill speed {m['prompt_tokens'] / m['prefill_s']:.0f} tokens/s" if m.get("prefill_s") else ""))

    lines += ["", "## Tokens per phase", "", "| phase | model calls | prompt tokens | generated tokens |", "|---|---:|---:|---:|"]
    for name, item in sorted(total.tokens.items()):
        lines.append(f"| {name} | {item['calls']} | {item['prompt_tokens']} | {item['eval_tokens']} |")

    lines += ["", "## Tools", "", "| tool | calls | seconds | max s | errors |", "|---|---:|---:|---:|---:|"]
    for name, item in sorted(total.tools.items(), key=lambda kv: -kv[1]["seconds"]):
        lines.append(f"| {name} | {item['count']} | {item['seconds']:.1f} | {item.get('max_s', 0):.1f} | {item['errors']} |")

    lines += ["", "## Verification runs (task store)", "", "| step | runs | seconds | failed |", "|---|---:|---:|---:|"]
    for name, item in sorted(total.verification.items()):
        lines.append(f"| {name} | {item['count']} | {item['seconds']:.1f} | {item['failed']} |")

    c = total.cache
    lines += ["", "## Prefix cache", ""]
    if c.get("steps"):
        lines += [f"- agent steps with traces: {c['steps']}; prompt tokens reported {c['evaluated_tokens']}, "
                  f"estimated prompt size ~{c['estimated_prompt_tokens']} tokens",
                  f"- prefill speed: cold {_fmt(c['cold_prefill_tokens_per_s'])} tokens/s, median "
                  f"{_fmt(c['median_prefill_tokens_per_s'])} tokens/s",
                  f"- median share of the prompt reused after the first step: {_fmt(c['median_reuse_after_first'], 3)} "
                  f"(estimated by {c['reuse_method'] or '-'}); steps that re-processed most of the prompt (reuse < 20%): "
                  f"{c['full_reprocess_steps']} of {c['estimated_steps']}",
                  f"- median share of the previous request's messages kept unchanged as prefix: "
                  f"{_fmt(c['median_messages_kept'], 3)}; steps that changed or dropped earlier messages: "
                  f"{c['prefix_changed_steps']}"]
    else:
        lines.append("No trace files: run with the chat trace mode 'always' (the benchmark sets it) to measure the cache.")

    if len(profiles) > 1 or profiles and profiles[0].meta:
        lines += ["", "## Per turn", "",
                  "| turn | result | wall s | prefill s | generation s | load s | tools s | verification s | review s | "
                  "compaction s | permission s | prompt tok | gen tok |", "|---|---|" + "---:|" * 11]
        for p in profiles:
            tools_s = sum(v for k, v in p.phases.items() if k.startswith("tool:"))
            verification_s = sum(v for k, v in p.phases.items() if k.startswith("verification"))
            result = "-" if "passed" not in p.meta else ("PASS" if p.meta.get("passed") else "FAIL")
            lines.append(f"| {p.name} | {result} | {p.wall_s:.0f} | {p.phases.get('prefill', 0):.1f} | "
                         f"{p.phases.get('generation', 0):.1f} | {p.phases.get('model_load', 0):.1f} | {tools_s:.1f} | "
                         f"{verification_s:.1f} | {p.phases.get('review', 0):.1f} | {p.phases.get('compaction', 0):.1f} | "
                         f"{p.phases.get('permission', 0):.1f} | {int(p.model.get('prompt_tokens', 0))} | "
                         f"{int(p.model.get('eval_tokens', 0))} |")

    if total.strategies:
        lines += ["", "## Extra coding strategies (adaptive budget)", "",
                  "| turn | strategy | decision | est. s | s left | reason |", "|---|---|---|---:|---:|---|"]
        for item in total.strategies:
            lines.append(f"| {item.get('task', '-')} | {item.get('strategy') or '-'} | {item.get('action') or '-'} | "
                         f"{_fmt(item.get('est_s'), 0)} | {_fmt(item.get('left_s'), 0)} | {item.get('text') or ''} |")

    if total.telemetry:
        from engine.agents.tool_choice.tool_telemetry import OUTCOMES, rates

        lines += ["", "## Tool calls per model (how they arrived)", "",
                  "| model | calls | native | repaired | invalid | " + " | ".join(OUTCOMES) + " |",
                  "|---|---:|---:|---:|---:|" + "---:|" * len(OUTCOMES)]
        for model_name, counts in sorted(total.telemetry.items()):
            share = rates(counts)
            lines.append(f"| {model_name} | {share['calls']} | {share['native']:.0%} | {share['repaired']:.0%} | "
                         f"{share['invalid']:.0%} | " + " | ".join(str(counts.get(o, 0)) for o in OUTCOMES) + " |")

    slow = sorted(total.calls, key=lambda call: -(call.get("wall_s") or 0))[:top]
    if slow:
        lines += ["", f"## Slowest model calls (top {len(slow)})", "",
                  "| turn | kind | wall s | prefill s | gen s | load s | prompt eval | prompt est | cache reuse | generated "
                  "| tools |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for call in slow:
            lines.append(f"| {call.get('task', total.name if len(profiles) > 1 else profiles[0].name)} | {call['kind']} | "
                         f"{_fmt(call.get('wall_s'))} | {_fmt(call.get('prefill_s'))} | {_fmt(call.get('gen_s'))} | "
                         f"{_fmt(call.get('load_s'))} | {_fmt(call.get('prompt_eval_count'))} | "
                         f"{_fmt(call.get('prompt_tokens_est'))} | {_fmt(call.get('cache_reuse'), 2)} | "
                         f"{_fmt(call.get('eval_count'))} | "
                         f"{', '.join(call.get('tool_calls') or []) or '-'} |")
    return "\n".join(lines) + "\n"


def profile_json(profiles: list[Profile]) -> dict:
    def as_dict(p: Profile) -> dict:
        return {"name": p.name, "wall_s": p.wall_s, "phases": p.phases, "model": p.model, "tools": p.tools,
                "verification": p.verification, "tokens": p.tokens, "cache": p.cache, "sources": p.sources,
                "strategies": p.strategies, "telemetry": p.telemetry, "passed": p.meta.get("passed")}
    return {"turns": [as_dict(p) for p in profiles], "total": as_dict(merge_profiles(profiles))}


# --------------------------------------------------------------------------- #
# Routing outcomes (engine/agents/strategy/route_outcomes.py, To-do list 3 X2)
# --------------------------------------------------------------------------- #

def load_routing_parts(data_dir: Path, part: str = "routing") -> list[dict]:
    """The "routing" part (or another part) of every run in the task store of every chat space (read-only)."""
    return task_parts(Path(data_dir), part)


def format_routing_report(parts: list[dict]) -> str:
    """Misroute rate per router reason: an "auto" turn followed by a regenerate, a correction, a manual switch or an
    escalation."""
    from engine.agents.strategy.route_outcomes import SIGNALS, misroute_rates

    table = misroute_rates(parts)
    lines = ["# Router outcomes", "",
             f"{sum(1 for p in parts if p.get('auto'))} automatic routing decisions out of {len(parts)} recorded turns.",
             "A misroute: the next turn regenerated or corrected the answer, the user switched model by hand, or CarlEgid "
             "escalated.",
             ""]
    if not table:
        return "\n".join(lines + ["No routing decision recorded yet."]) + "\n"
    lines += ["| Router reason | Routed | Misrouted | Rate | " + " | ".join(SIGNALS) + " |",
              "|---|---:|---:|---:|" + "---:|" * len(SIGNALS)]
    for reason, row in table.items():
        rate = "-" if row["rate"] is None else f"{row['rate']:.0%}"
        lines.append(f"| {reason} | {row['routed']} | {row['misrouted']} | {rate} | "
                     + " | ".join(str(row[s]) for s in SIGNALS) + " |")
    return "\n".join(lines) + "\n"


def _emit(report: str, out: str | None, numbers: Any = None, json_path: str | None = None) -> int:
    """The report to --out (else stdout) and, with --json, the numbers."""
    if out:
        Path(out).write_text(report, encoding="utf-8")
    else:
        print(report)
    if json_path:
        Path(json_path).write_text(json.dumps(numbers, indent=2, default=str), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Per-phase performance profile of CarlEgid turns")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--label", help="benchmark label (latest run with it; '' = runs without a label)")
    source.add_argument("--dir", help="a benchmark task folder or run folder")
    source.add_argument("--chat", help="conversation id (task store + traces)")
    source.add_argument("--routing", action="store_true", help="misroute rate per router reason (every chat)")
    source.add_argument("--delegation", action="store_true",
                        help="offered agents chosen / ignored and delegation outcomes per agent (every chat)")
    source.add_argument("--rewrites", action="store_true", help="final rewrites per reason and check (every chat)")
    parser.add_argument("--run", help="with --label: this run instead of the latest")
    parser.add_argument("--data-dir", default=str(PROJECT_DIR / "data"),
                        help="with --chat / --routing / --delegation / --rewrites: data folder of the engine")
    parser.add_argument("--results-dir", default=str(RESULTS_DIR), help="with --label: folder of results.jsonl")
    parser.add_argument("--top", type=int, default=10, help="slowest model calls listed")
    parser.add_argument("--out", help="write the Markdown report here (default: stdout)")
    parser.add_argument("--json", metavar="FILE", help="also write the numbers as JSON")
    args = parser.parse_args(argv)
    if args.rewrites:
        from scripts.bench.rewrite_counts import format_rewrites_report, rewrite_counts
        counts = rewrite_counts(Path(args.data_dir))
        return _emit(format_rewrites_report(counts), args.out, counts, args.json)
    if args.delegation:
        from engine.agents.delegation.offers import PART, delegation_rates
        from engine.agents.delegation.offers import format_report as format_delegation_report
        parts = load_routing_parts(Path(args.data_dir), PART)
        return _emit(format_delegation_report(parts), args.out, delegation_rates(parts) if args.json else None,
                     args.json)
    if args.routing:
        from engine.agents.strategy.route_outcomes import misroute_rates
        parts = load_routing_parts(Path(args.data_dir))
        return _emit(format_routing_report(parts), args.out, misroute_rates(parts) if args.json else None, args.json)
    if args.label is not None:
        turns = load_label(args.label, args.run, Path(args.results_dir))
        title = f"Performance profile: benchmark '{args.label}'" + (f" run {args.run}" if args.run else "")
    elif args.dir:
        turns = load_dir(Path(args.dir))
        title = f"Performance profile: {args.dir}"
    else:
        turns = load_chat(args.chat, Path(args.data_dir))
        title = f"Performance profile: chat {args.chat}"
    if not turns:
        print("No turn found for this source", file=sys.stderr)
        return 2
    profiles = [profile_turn(t) for t in turns]
    _emit(format_report(profiles, title, args.top), args.out, profile_json(profiles) if args.json else None, args.json)
    if args.out:
        print(f"Report written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
