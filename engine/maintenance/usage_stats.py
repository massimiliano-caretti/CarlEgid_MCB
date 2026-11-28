"""
Usage statistics.

Every answered turn leaves one row in turn_stats (duration, steps, tool calls,
tokens). summary() aggregates them - together with the audit log of the tools
and the history of the coding benchmark - for the Statistics panel: where the
time goes, which tools are used and fail, whether CarlEgid is getting better.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.core.ids import new_id
from engine.storage.database import Database

MAX_BENCH_RUNS = 12


class UsageStats:
    def __init__(self, database: Database, bench_results: Path):
        self._db = database
        self._bench_results = bench_results

    def record_turn(self, conversation_id: str, user_id: str | None, model: str, started_at: str, seconds: float, steps: int,
                    tool_calls: int, tool_errors: int, prompt_tokens: int, output_tokens: int, coding: bool, effort: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO turn_stats (id, conversation_id, user_id, model, started_at, seconds, steps, tool_calls, tool_errors,
                                           prompt_tokens, output_tokens, coding, effort) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_id(), conversation_id, user_id, model, started_at, round(seconds, 1), steps, tool_calls, tool_errors,
                 prompt_tokens, output_tokens, int(coding), effort))

    def summary(self, user_id: str | None, days: int = 30, all_users: bool = False) -> dict[str, Any]:
        days = max(1, min(days, 365))
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        who, params = ("", (since,)) if all_users else (" AND user_id IS ?", (since, user_id))
        totals = self._db.query(
            f"""SELECT COUNT(*) AS turns, COALESCE(SUM(seconds), 0) AS seconds, COALESCE(SUM(steps), 0) AS steps,
                       COALESCE(SUM(tool_calls), 0) AS tool_calls, COALESCE(SUM(tool_errors), 0) AS tool_errors,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens, COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(coding), 0) AS coding_turns
                FROM turn_stats WHERE started_at >= ?{who}""", params)[0]
        per_day = self._db.query(
            f"""SELECT date(started_at, 'localtime') AS day, COUNT(*) AS turns, ROUND(SUM(seconds)) AS seconds
                FROM turn_stats WHERE started_at >= ?{who} GROUP BY day ORDER BY day""", params)
        per_model = self._db.query(
            f"""SELECT model, COUNT(*) AS turns, ROUND(AVG(seconds), 1) AS avg_seconds, SUM(output_tokens) AS output_tokens,
                       ROUND(SUM(output_tokens) * 1.0 / NULLIF(SUM(seconds), 0), 1) AS tokens_per_second
                FROM turn_stats WHERE started_at >= ?{who} GROUP BY model ORDER BY turns DESC""", params)
        # 'eseguito' is the legacy name of the 'ok' outcome: rows written by earlier versions may still carry it
        tools = self._db.query(
            f"""SELECT tool, COUNT(*) AS calls, SUM(CASE WHEN outcome != 'eseguito' AND outcome != 'ok' THEN 1 ELSE 0 END) AS failures
                FROM audit_log WHERE created_at >= ?{who} GROUP BY tool ORDER BY calls DESC LIMIT 15""", params)
        return {"days": days, "totals": dict(totals), "per_day": [dict(r) for r in per_day], "per_model": [dict(r) for r in per_model],
                "tools": [dict(r) for r in tools], "benchmark": self.benchmark_history() if all_users else []}

    def benchmark_history(self) -> list[dict[str, Any]]:
        """Last runs of the coding benchmark (scripts/bench/run_coding_bench.py): passed tasks and total time per run."""
        runs: dict[str, dict[str, Any]] = {}
        try:
            lines = self._bench_results.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in lines:
            try:
                result = json.loads(line)
            except ValueError:
                continue
            run = runs.setdefault(result.get("run", "?"), {"run": result.get("run", "?"), "label": result.get("label", ""),
                                                           "passed": 0, "tasks": 0, "seconds": 0})
            run["tasks"] += 1
            run["passed"] += int(bool(result.get("passed")))
            run["seconds"] += result.get("seconds", 0)
        return list(runs.values())[-MAX_BENCH_RUNS:]
