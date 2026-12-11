"""
The trials' results (scripts/trials/run_all.py): one data/trials/<date>/<trial>.json plus a short <trial>.txt written
as each trial ends, which trials --resume finds done, and SUMMARY.md at the end of a run.

Status: passed | failed | skipped | stopped (its cap, the run's 5 hours, a pause too long, Ctrl+C). A shortened trial
also carries "reduced" (how it was shortened): its numbers are indications, never full measurements.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

DONE = ("passed", "failed")          # --resume skips these; skipped / stopped trials run again
NOT_CLAIMS = "Reduced runs are indications, not claims for docs/CLAIMS.md."


def write_result(out: Path, result: dict) -> Path:
    """<trial>.json and <trial>.txt, as the trial ends (an interrupted run keeps every trial already written)."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{result['trial']}.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (out / f"{result['trial']}.txt").write_text(short_text(result) + "\n", encoding="utf-8")
    return path


def short_text(result: dict) -> str:
    status = result["status"] + (" (reduced)" if result.get("reduced") else "")
    lines = [f"{result['item']} {result['title']}: {status}"]
    if result.get("reason"):
        lines.append(f"why: {result['reason']}")
    if result.get("text"):
        lines.append(result["text"])
    if result.get("reduced"):
        lines.append(f"reduced: {result['reduced']}")
    if result.get("active_s") is not None and result["status"] != "skipped":
        lines.append(f"trial time {_minutes(result.get('active_s'))}, paused {_minutes(result.get('paused_s'))}"
                     f" ({len(result.get('pauses') or [])} pause(s)), cap {result.get('cap_min')} min")
    if result.get("contended"):
        lines.append(f"contended: {result['contended']}")
    return "\n".join(lines)


def load_results(out: Path) -> dict[str, dict]:
    found = {}
    for path in sorted(out.glob("*.json")) if out.is_dir() else []:
        if path.name.endswith((".facts.json", ".bench.json")):
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("trial"):
            found[row["trial"]] = row
    return found


def done(results: dict[str, dict], trial: str) -> bool:
    return (results.get(trial) or {}).get("status") in DONE


def spent_s(results: dict[str, dict]) -> float:
    """Trial time already spent in this folder (a --resume continues the same 5 hours)."""
    return sum(float(row.get("active_s") or 0) for row in results.values() if row.get("lane") == "gpu")


def _minutes(seconds) -> str:
    return "-" if seconds is None else f"{float(seconds) / 60:.1f} min"


def _numbers(row: dict) -> str:
    numbers = row.get("numbers") or {}
    parts = []
    for key, value in numbers.items():
        if isinstance(value, dict):
            value = ", ".join(f"{k} {v}" for k, v in value.items())
        parts.append(f"{key}: {value}")
    text = "; ".join(parts) or row.get("text") or row.get("reason") or ""
    return text.replace("|", "/").replace("\n", " ")[:240]


def plain_words(rows: list[dict], stopped_by_budget: bool) -> list[str]:
    counts = {status: sum(1 for row in rows if row["status"] == status)
              for status in ("passed", "failed", "skipped", "stopped")}
    reduced = [row["item"] for row in rows if row.get("reduced") and row["status"] != "skipped"]
    lines = [f"{counts['passed']} trial(s) passed, {counts['failed']} failed, {counts['skipped']} skipped and "
             f"{counts['stopped']} stopped before their end."]
    if reduced:
        lines.append(f"Shortened on purpose: {', '.join(reduced)}. Their numbers show a direction only.")
    for row in rows:
        if row["status"] == "skipped":
            lines.append(f"{row['item']} did not run: {row.get('reason') or 'no reason recorded'}.")
        elif row["status"] in ("failed", "stopped"):
            lines.append(f"{row['item']} {row['status']}: {row.get('reason') or row.get('text') or 'see its log'}.")
        if row.get("contended"):
            lines.append(f"{row['item']}: {row['contended']}")
    if stopped_by_budget:
        lines.append("The run stopped at its 5 hours of trial time; the trials left are marked skipped.")
    lines.append("What did not run can run later with the same command and --resume (the trials already done are "
                 "skipped).")
    return lines


def write_summary(out: Path, rows: list[dict], skipped_by_plan, pending_later, total_s: float, paused_s: float,
                  stopped_by_budget: bool, now: datetime | None = None) -> Path:
    now = now or datetime.now()
    lines = [f"# Trials of {out.name}", "",
             f"Written {now.isoformat(timespec='minutes')}. Trial time {_minutes(total_s)} of the 5-hour budget "
             f"(the time the GPU was busy with your chats, {_minutes(paused_s)}, is not counted).", "",
             "| # | Item | Trial | Status | Reduced | Trial time | Key numbers |", "|---|---|---|---|---|---|---|"]
    for number, row in enumerate(rows, 1):
        status = row["status"] + (", reduced" if row.get("reduced") and row["status"] != "skipped" else "")
        lines.append(f"| {number} | {row['item']} | {row['title']} | {status} | {row.get('reduced') or '-'} | "
                     f"{_minutes(row.get('active_s'))} | {_numbers(row)} |")
    lines += ["", "## In plain words", ""] + [f"- {line}" for line in plain_words(rows, stopped_by_budget)]
    lines += ["", "## Not in this plan", ""] + [f"- {name}: {why}" for name, why in skipped_by_plan]
    lines += ["", "## Pending, later", ""] + ([f"- {name}: {why}" for name, why in pending_later] or ["- none"])
    lines += ["", NOT_CLAIMS, ""]
    path = out / "SUMMARY.md"
    out.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
