"""
The final rewrites of real use, per reason (TODO item 232, Q4): how often each check withdrew or corrected an answer.

    python scripts/bench/profile_runs.py --rewrites [--data-dir COPY_OF_DATA] [--json counts.json]

Run it on a COPY of a data folder after real use. Every withdrawal or correction of a final answer is logged as a turn
event ("final_rewrite" with its reason, "edit_claim", "agent_claim"); two places keep it, both read-only here:

  task store   every chat space's task_events (kind "decision", its "type" the event kind): every turn, whatever the
               trace mode, of the runs it keeps (the last MAX_RUNS_PER_CHAT of each chat: older runs leave with their
               events, so the rate stays per kept run; read a copy before a long chat rolls over)
  traces       data/traces/<chat>/*.jsonl ("type": "event"): only the turns whose trace was written (agent.trace)

A traced turn is in both, so the two columns are shown side by side, never summed. The rate is per recorded run (the
task store's task_runs). The four checks measured offline by scripts/eval/claims_false_positive.py are named in the
"check" column; a count here says how often a check fired, not whether the claim was true (that needs the chats read).
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path

from engine.storage.space_files import every_space_file, read_only

KINDS = ("final_rewrite", "edit_claim", "agent_claim")
# (kind, reason) -> the check of item 232 (the reasons as the engine logs them; tests/tooling checks they still exist)
CHECK_OF = {
    ("final_rewrite", "Final report makes a claim the evidence contradicts"): "claim_rewrite",
    ("final_rewrite", "Final answer refuses a capability the turn has a tool for"): "capability_check",
    ("final_rewrite", "Closing answer names a file that was never made: correction added"): "claimed_files",
}
CHECK_OF_KIND = {"edit_claim": "edit_claims", "agent_claim": "capability_check"}


def check_of(kind: str, reason: str) -> str:
    return CHECK_OF.get((kind, reason)) or CHECK_OF_KIND.get(kind, "")


def store_counts(data_dir: Path) -> tuple[Counter, dict]:
    """(kind, reason) -> events in every chat space's task store, and {"runs", "coding_runs"} recorded."""
    counts: Counter = Counter()
    totals = {"runs": 0, "coding_runs": 0}
    for database in every_space_file(Path(data_dir)):
        connection = read_only(database)
        try:
            runs, coding = connection.execute("SELECT COUNT(*), COALESCE(SUM(coding), 0) FROM task_runs").fetchone()
            rows = connection.execute("SELECT data FROM task_events WHERE kind = 'decision'").fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                continue                                 # a space whose chats never ran a task
            raise SystemExit(f"cannot read the task store of {database}: {exc}")
        finally:
            connection.close()
        totals["runs"] += int(runs or 0)
        totals["coding_runs"] += int(coding or 0)
        for (data,) in rows:
            try:
                event = json.loads(data)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") in KINDS:
                counts[(str(event["type"]), str(event.get("text") or ""))] += 1
    return counts, totals


def trace_counts(data_dir: Path) -> Counter:
    """(kind, reason) -> events in the turn trace files (data/traces/<chat>/*.jsonl)."""
    counts: Counter = Counter()
    for path in sorted((Path(data_dir) / "traces").glob("*/*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("type") == "event" and record.get("kind") in KINDS:
                counts[(str(record["kind"]), str(record.get("text") or ""))] += 1
    return counts


def rewrite_counts(data_dir: Path) -> dict:
    store, totals = store_counts(data_dir)
    traces = trace_counts(data_dir)
    rows = [{"kind": kind, "reason": reason, "check": check_of(kind, reason), "task_store": store.get((kind, reason), 0),
             "traces": traces.get((kind, reason), 0)} for kind, reason in sorted(set(store) | set(traces))]
    rows.sort(key=lambda row: (-row["task_store"], -row["traces"], row["kind"], row["reason"]))
    per_check: Counter = Counter()
    for row in rows:
        if row["check"]:
            per_check[row["check"]] += row["task_store"]
    return {**totals, "rows": rows, "per_check": dict(per_check)}


def format_rewrites_report(counts: dict) -> str:
    runs = counts["runs"]
    lines = ["# Final rewrites of real use", "",
             f"{runs} recorded runs ({counts['coding_runs']} coding). One row per reason; the task store holds every "
             "turn, the traces only the traced ones (the same event can be in both: never add them up).", ""]
    if not counts["rows"]:
        return "\n".join(lines + ["No rewrite recorded yet."]) + "\n"
    lines += ["| Kind | Reason | Check (item 232) | Task store | Per run | Traces |", "|---|---|---|---:|---:|---:|"]
    for row in counts["rows"]:
        rate = f"{row['task_store'] / runs:.1%}" if runs else "-"
        lines.append(f"| {row['kind']} | {row['reason'][:90].replace('|', '/')} | {row['check'] or '-'} | "
                     f"{row['task_store']} | {rate} | {row['traces']} |")
    if counts["per_check"]:
        lines += ["", "Per check (task store): " + ", ".join(f"{check} {n}" for check, n in
                                                            sorted(counts["per_check"].items()))]
    return "\n".join(lines) + "\n"


__all__ = ["CHECK_OF", "KINDS", "check_of", "format_rewrites_report", "rewrite_counts", "store_counts",
           "trace_counts"]
