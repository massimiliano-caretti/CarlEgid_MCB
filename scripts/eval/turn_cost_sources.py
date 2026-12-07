"""
The records turn_cost_report.py reads, from a CarlEgid data folder, never written: every SQLite file is first copied
with the backup API from a read-only connection (URI mode=ro) into a work folder, and only the copy is opened.

  runs     every chat space's conversations.sqlite3 (and the old chat_history.sqlite3): task_runs, their events
           (model calls, final rewrites, context growth) replayed through engine/agents/runs/turn_cost.TurnCost, or
           the run's own "turn_cost" part when it has one (recorded from the deploy of that module on); the answer's
           messages give the later outcome signals (an answer regenerated = hidden, a thumbs down)
  traces   data/traces/<chat>/<turn>.jsonl (read only): the same replay, over the last trace_keep_days; most of them
           are turns with a problem (every withdrawn answer is one), the rest a 1-in-N sample
  talks    every talks_with_*.sqlite3 / *_talks.sqlite3: the lines, the checks' kinds per line and, from the deploy of
           talk_cost.py on, the model calls and seconds of each line (retries apart)
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Iterator

from engine.agents.runs.turn_cost import PART, TurnCost
from engine.core import accounts_folder

PROJECT_DIR = Path(__file__).resolve().parents[2]
LOOP_DIR = PROJECT_DIR / "engine" / "agents" / "loop"
RUN_DBS = ("conversations.sqlite3", "chat_history.sqlite3")
TALK_DBS = ("talks_with_*.sqlite3", "*_talks.sqlite3")
SKIPPED_PARTS = ("backups", "trash", "worktrees", "test_runs")
# Final-rewrite events with no flag in final_rewrites.py: CarlEgid makes the step itself, or the code's own fix
HARNESS = {"Final answer claims a search that never ran": "search_claim",
           "Final answer announces a tool step it never made: CarlEgid makes it": "announced",
           "Final answer writes a file instead of showing it: CarlEgid shows it": "shown",
           "Results asked and no tool read them: CarlEgid starts the football agent": "results_asked"}
FALLBACKS = {"rewrite was a fragment: the withdrawn answer kept": "",
             "invented current data replaced by the error": "live", "unsupported values marked as not verified": "values",
             "unread numbers about itself removed": "numbers", "uncertain city replaced by the country": "uncertain",
             "claim about his state removed": "state", "a trip that is over removed": "trip",
             "invented citation labels removed": "citations", "translated into the person's language": "language",
             "the failed tool named by the code": "failure"}


# --------------------------------------------------------------------------- copies
def copy_read_only(source: Path, target: Path) -> Path:
    """`source` copied to `target` through the backup API of a mode=ro connection (the live file never written)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    live = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    copy = sqlite3.connect(target)
    try:
        live.backup(copy)
    finally:
        copy.close()
        live.close()
    return target


def databases(data_dir: Path, patterns: tuple[str, ...]) -> list[Path]:
    found = {path for pattern in patterns for path in Path(data_dir).rglob(pattern)}
    return sorted(path for path in found if not set(path.relative_to(data_dir).parts) & set(SKIPPED_PARTS))


def copies(data_dir: Path, work: Path, patterns: tuple[str, ...]) -> list[tuple[Path, Path]]:
    """(live path, copy) of every database matching `patterns`; a file that cannot be read is skipped."""
    pairs = []
    for index, path in enumerate(databases(data_dir, patterns)):
        try:
            pairs.append((path, copy_read_only(path, Path(work) / f"{index:03d}_{path.name}")))
        except sqlite3.Error:
            continue
    return pairs


# --------------------------------------------------------------------------- check names of old events
def reason_map() -> dict[str, str]:
    """The log reason of every withdrawn-answer check -> its check name (as turn_cost.check_name / the gate module)."""
    from engine.agents.runs.turn_cost import check_name

    names: dict[str, str] = dict(HARNESS)
    rewrites = (LOOP_DIR / "final_rewrites.py").read_text(encoding="utf-8")
    for flag, reason in re.findall(r'"(_\w+)",\s*"([^"]+)"', rewrites):
        names.setdefault(reason, check_name(flag))
    gates = (LOOP_DIR / "answer_gates.py").read_text(encoding="utf-8")
    for module, reason in re.findall(r'\((\w+)\.note, "([^"]+)"\)', gates):
        names[reason] = module
    for reason in re.findall(r'\(denial_note, "([^"]+)"\)', gates):
        names[reason] = "gender_denial"
    return names


def replay(cost: TurnCost, now: list[float], at: float, kind: str, text: str, names: dict[str, str]) -> None:
    """One recorded event fed to the observer at its own time."""
    now[0] = at
    if kind == "final_rewrite":
        if text in FALLBACKS:
            cost.fallback(FALLBACKS[text])
        elif text in names:
            cost.mark(names[text])
        return
    cost.on_trace_event(kind, text, True, {})


def call_summary(kind: str, wall: float, prompt: int, produced: int, num_ctx: int | None, tps: float | None,
                 eval_ns: float | None = None) -> dict:
    if eval_ns is None and tps and produced:
        eval_ns = produced / tps * 1e9
    return {"kind": kind, "wall_s": wall, "prompt_eval_count": prompt, "eval_count": produced, "num_ctx": num_ctx,
            "durations_ns": {"eval_duration": eval_ns} if eval_ns else {}}


def epoch(text: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(text)).timestamp() if text else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- runs
def _answers(db: sqlite3.Connection) -> dict[str, list[tuple[float, int, str]]]:
    """conversation -> [(created, hidden, feedback)] of its assistant messages."""
    found: dict[str, list] = {}
    try:
        rows = db.execute("SELECT conversation_id, created_at, hidden, COALESCE(feedback, '') FROM messages "
                          "WHERE role = 'assistant' AND content != ''").fetchall()
    except sqlite3.Error:
        return found
    for conversation, created, hidden, feedback in rows:
        moment = epoch(created)
        if moment is not None:
            found.setdefault(conversation, []).append((moment, int(hidden or 0), str(feedback)))
    return found


def answers_index(copies: list[Path]) -> dict[str, list[tuple[float, int, str]]]:
    """conversation -> its answers, over every copied run database."""
    found: dict[str, list] = {}
    for copy in copies:
        db = sqlite3.connect(copy)
        try:
            for conversation, items in _answers(db).items():
                found.setdefault(conversation, []).extend(items)
        finally:
            db.close()
    return found


def judged(answers: list, start: float, end: float) -> dict:
    """The answer of a turn ended at `end`: regenerated later (hidden) or rated down."""
    inside = [item for item in answers if start - 1 <= item[0] <= end + 30]
    if not inside:
        return {"answer": False, "regenerated": False, "down": False}
    return {"answer": True, "regenerated": any(item[1] for item in inside), "down": any(item[2] == "down" for item in inside)}


def runs(path: Path, copy: Path, names: dict[str, str]) -> Iterator[dict]:
    """The turns of one run database (task_runs), each with its cost summary."""
    db = sqlite3.connect(copy)
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"task_runs", "task_events"} <= tables:
            return
        answers = _answers(db)
        person = bool({accounts_folder.NAME, accounts_folder.LEGACY_NAME} & set(path.parts))
        parts = dict(db.execute("SELECT run_id, data FROM task_state WHERE part = ?", (PART,)).fetchall()) \
            if "task_state" in tables else {}
        for run_id, conversation, request, status, started, ended, coding in db.execute(
                "SELECT id, conversation_id, request_message_id, status, started_at, ended_at, coding FROM task_runs"):
            start, end = epoch(started), epoch(ended)
            if start is None or end is None:
                continue
            if run_id in parts:
                summary, source = json.loads(parts[run_id]), "turn_cost"
            else:
                summary, source = _replayed_run(db, run_id, start, names), "events"
            yield {"source": source, "db": str(path), "person": person, "conversation": conversation,
                   "request": request or run_id, "run": run_id, "start": start, "seconds": max(0.0, end - start),
                   "coding": bool(coding), "status": status, "cost": summary,
                   **judged(answers.get(conversation, []), start, end)}
    finally:
        db.close()


def _replayed_run(db: sqlite3.Connection, run_id: str, start: float, names: dict[str, str]) -> dict:
    now = [start]
    cost = TurnCost(clock=lambda: now[0])
    calls = []
    for kind, at, data in db.execute("SELECT kind, at, data FROM task_events WHERE run_id = ? ORDER BY seq", (run_id,)):
        item = json.loads(data or "{}")
        if kind == "model_call":
            now[0] = at
            summary = call_summary(item.get("call_kind") or "step", float(item.get("duration_s") or 0),
                                   int(item.get("prompt_tokens") or 0), int(item.get("eval_tokens") or 0),
                                   item.get("num_ctx"), item.get("tokens_per_s"))
            cost.on_trace_call(summary)
            calls.append({**summary, "model": item.get("model"), "tokens_per_s": item.get("tokens_per_s"),
                          "first_token_s": item.get("first_token_s")})
        elif kind == "decision":
            replay(cost, now, at, str(item.get("type") or ""), str(item.get("text") or ""), names)
        elif kind == "stop":
            now[0] = at
    summary = cost.summary()
    summary["call_list"] = calls
    return summary


# --------------------------------------------------------------------------- traces
def traces(data_dir: Path, names: dict[str, str]) -> Iterator[dict]:
    """Every trace file, replayed: one turn each."""
    root = Path(data_dir) / "traces"
    for path in sorted(root.glob("*/*.jsonl")) if root.is_dir() else []:
        records = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    records.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            continue
        calls = [record for record in records if record.get("type") == "call"]
        if not calls:
            continue
        start = float(calls[0].get("time") or 0) - float(calls[0].get("wall_s") or 0)
        now = [start]
        cost = TurnCost(clock=lambda: now[0])
        reason, listed = "", []
        for record in records:
            kind, at = record.get("type"), float(record.get("time") or now[0])
            if kind == "sample":
                reason = str(record.get("reason") or "")
            elif kind == "call":
                now[0] = at
                durations = record.get("durations_ns") or {}
                summary = call_summary(str(record.get("kind") or "step"), float(record.get("wall_s") or 0),
                                       int(record.get("prompt_eval_count") or 0), int(record.get("eval_count") or 0),
                                       (record.get("options") or {}).get("num_ctx"), None, durations.get("eval_duration"))
                cost.on_trace_call(summary)
                produced, eval_ns = summary["eval_count"], durations.get("eval_duration")
                listed.append({**summary, "model": record.get("model"), "first_token_s": record.get("first_token_s"),
                               "tokens_per_s": round(produced / (eval_ns / 1e9), 2) if produced and eval_ns else None})
            elif kind == "event":
                replay(cost, now, at, str(record.get("kind") or ""), str(record.get("text") or ""), names)
        end = max(float(calls[-1].get("time") or start), now[0])
        summary = cost.summary()
        summary["call_list"] = listed
        yield {"source": "trace", "sample": reason, "conversation": path.parent.name, "request": path.stem,
               "start": start, "seconds": max(0.0, end - start), "cost": summary}


# --------------------------------------------------------------------------- talks
def talk_lines(path: Path, copy: Path, since: float) -> dict:
    """Lines per speaker, the checks' kinds per line and, when recorded, each line's model calls and seconds."""
    db = sqlite3.connect(copy)
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "lines" not in tables:
            return {}
        speakers = dict(db.execute("SELECT speaker, COUNT(*) FROM lines WHERE at >= ? GROUP BY speaker", (since,)))
        checks = db.execute("SELECT talk_id, speaker, kind, at FROM checks WHERE at >= ?", (since,)).fetchall() \
            if "checks" in tables else []
        costs = db.execute("SELECT speaker, calls, seconds, retry_calls, retry_s, left_after, kinds FROM costs "
                           "WHERE at >= ?", (since,)).fetchall() if "costs" in tables else []
    finally:
        db.close()
    hit_lines = {(talk, speaker, round(at, 3)) for talk, speaker, _, at in checks}
    kinds: dict[str, int] = {}
    for _, _, kind, _ in checks:
        kinds[kind] = kinds.get(kind, 0) + 1
    own = {speaker for _, speaker, _, _ in checks} | {row[0] for row in costs}
    return {"db": str(path), "lines": speakers, "own": own, "lines_with_hits": len(hit_lines), "kinds": kinds,
            "costs": [dict(zip(("speaker", "calls", "seconds", "retry_calls", "retry_s", "left", "kinds"), row))
                      for row in costs]}


__all__ = ["answers_index", "copies", "copy_read_only", "databases", "judged", "reason_map", "runs", "talk_lines", "traces"]
