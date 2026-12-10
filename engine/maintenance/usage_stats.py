"""
Usage statistics.

Every answered turn leaves one row in turn_stats (duration, steps, tool calls,
tokens). summary() aggregates them - together with the audit log of the tools
and the history of the coding benchmark - for the Statistics panel: where the
time goes, which tools are used and fail, whether CarlEgid is getting better.

FEAT-21, the usage dashboard: input and output tokens per model and (owner, all users) per account, and an estimated
cost where the owner set a price (integrations.usage_prices.models: {"model pattern": [USD per million input tokens,
USD per million output tokens]}, fnmatch patterns, the first match wins). No price is built in: the providers change
them, a wrong number is worse than none, and a local model costs no provider money (cost null = no price set).
Every figure is one aggregate SQL query over the period (no row is read into Python). The owner edits the prices in
More > Statistics (GET / PUT /api/stats/prices: checked_prices refuses a wrong entry, the text editor of
engine/core/settings/local_edit.py writes them into settings.local.yaml, applied at once).

FEAT-21 by group (the owner's groups, engine/security/auth/user_groups.py): per_group gives each group its members,
active accounts, chats, answers, tokens and cost. It costs no further pass over turn_stats: the per-account rows of
the all-accounts query (already one aggregate per account and model, priced per model) are summed over each group's
members, read from the two small group tables. An account in several groups is counted in each of them:
`shared_members` says how many of a group's members are also in another group and each account row lists its
`groups`, so the sum of the groups can exceed the total. The chats of a group are the sum of its members' chats (a
chat belongs to the account that wrote it). summary(..., group_id=...) restricts every figure of the owner's
all-accounts view to the members of one group (per_group then holds that group only); `groups` always lists every
group (id, name) for the filter.

MCP plan block D, the sub-agents' telemetry: every delegated run (a specialist, a domain or custom agent, the
explorer) leaves one row in agent_run_stats (main migration step 33): its status, whether it completed and passed
the acceptance check, steps, seconds, tool calls and failures, tokens. summary() adds one row per agent: runs, the
share completed, average seconds and steps, failed tool calls, tokens.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from fnmatch import fnmatchcase
from typing import Any

from engine.core.ids import new_id
from engine.storage.database import Database

MAX_BENCH_RUNS = 12
MAX_USERS = 200
MAX_GROUPS = 200


def price_of(model: str, prices: dict[str, Any] | None) -> tuple[float, float] | None:
    """(USD per million input tokens, per million output tokens) of the first pattern matching `model`, else None."""
    for pattern, pair in (prices or {}).items():
        if fnmatchcase(str(model or "").lower(), str(pattern).lower()) and isinstance(pair, (list, tuple)) \
                and len(pair) == 2 and all(isinstance(v, (int, float)) and v >= 0 for v in pair):
            return float(pair[0]), float(pair[1])
    return None


def priced(rows: list[dict[str, Any]], prices: dict[str, Any] | None) -> float | None:
    """Adds `cost` (USD, rounded to the cent's tenth) to each per-model row; the sum of the priced ones, None if none."""
    total, any_price = 0.0, False
    for row in rows:
        price = price_of(row.get("model") or "", prices)
        if price is None:
            row["cost"] = None
            continue
        row["cost"] = round((row.get("prompt_tokens") or 0) * price[0] / 1e6 + (row.get("output_tokens") or 0)
                            * price[1] / 1e6, 4)
        total += row["cost"]
        any_price = True
    return round(total, 4) if any_price else None


MAX_PRICES = 100
MAX_PRICE = 100_000.0                             # USD per million tokens: far above any provider's price


def _price_pair(pair: Any) -> list[float] | None:
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= MAX_PRICE for v in pair):
        return None
    return [float(pair[0]), float(pair[1])]


def valid_prices(prices: Any) -> dict[str, list[float]]:
    """The entries of integrations.usage_prices.models that price_of uses, in their order (a wrong one left out)."""
    if not isinstance(prices, dict):
        return {}
    return {str(pattern): pair for pattern, raw in prices.items() if (pair := _price_pair(raw)) is not None}


def checked_prices(prices: dict[str, Any]) -> dict[str, list[float]]:
    """The owner's prices as Settings saves them: ValueError (a msg()) for a wrong entry, nothing dropped silently."""
    from engine.core.i18n import msg

    if len(prices) > MAX_PRICES:
        raise ValueError(msg("At most {n} model prices", n=MAX_PRICES))
    checked: dict[str, list[float]] = {}
    for raw, pair in prices.items():
        pattern = str(raw).strip()
        if not pattern or len(pattern) > 120 or any(ord(c) < 32 for c in pattern):
            raise ValueError(msg("A model name or pattern is empty or too long"))
        price = _price_pair(pair)
        if price is None:
            raise ValueError(msg("The prices of {model} must be two numbers from 0 to {max} (USD per million tokens)",
                                 model=pattern, max=int(MAX_PRICE)))
        checked[pattern] = price
    return checked


def group_rows(groups: list[dict[str, Any]], members: list[tuple[str, Any]],
               users: dict[Any, dict[str, Any]]) -> list[dict[str, Any]]:
    """Per group (id, name): its accounts' figures summed; `members` = (group id, user id) pairs, `users` = the folded
    per-account rows of the period. A member of several groups counts in each (shared_members)."""
    memberships: dict[Any, int] = {}
    for _, user in members:
        memberships[user] = memberships.get(user, 0) + 1
    rows = {group["id"]: {"group_id": group["id"], "name": group["name"], "members": 0, "shared_members": 0,
                          "active_accounts": 0, "chats": 0, "turns": 0, "prompt_tokens": 0, "output_tokens": 0,
                          "seconds": 0, "cost": None} for group in groups}
    for group_id, user in members:
        row = rows.get(group_id)
        if row is None:
            continue
        row["members"] += 1
        row["shared_members"] += int(memberships[user] > 1)
        used = users.get(user)
        if not used:
            continue
        row["active_accounts"] += 1
        for key in ("chats", "turns", "prompt_tokens", "output_tokens"):
            row[key] += used[key] or 0
        row["seconds"] = round(row["seconds"] + (used.get("seconds") or 0), 1)
        if used["cost"] is not None:
            row["cost"] = round((row["cost"] or 0) + used["cost"], 4)
    return list(rows.values())[:MAX_GROUPS]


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

    def record_agent_run(self, user_id: str | None, outcome: Any, prompt_tokens: int = 0, output_tokens: int = 0) -> None:
        """One delegated run's row (the sub-agents' telemetry); never raises into the run."""
        accepted = getattr(outcome, "accepted", None)
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO agent_run_stats (started_at, user_id, agent, kind, model, status, complete, accepted,
                                                steps, seconds, tool_calls, failed_calls, prompt_tokens, output_tokens,
                                                files) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ((datetime.now(timezone.utc) - timedelta(seconds=float(outcome.seconds or 0))).isoformat(
                    timespec="seconds"), user_id, str(outcome.agent)[:80], str(outcome.kind)[:20],
                 str(outcome.model or "")[:120], str(outcome.status)[:20], int(bool(outcome.complete)),
                 None if accepted is None else int(bool(accepted)), int(outcome.steps or 0),
                 round(float(outcome.seconds or 0), 1), int(outcome.tool_calls or 0), int(outcome.failed_calls or 0),
                 int(prompt_tokens or 0), int(output_tokens or 0), len(outcome.files or [])))

    def per_agent(self, since: str, who: str, params: tuple) -> list[dict[str, Any]]:
        rows = self._db.query(
            f"""SELECT agent, kind, COUNT(*) AS runs, SUM(complete) AS complete,
                       ROUND(SUM(complete) * 100.0 / COUNT(*), 1) AS complete_percent,
                       SUM(CASE WHEN accepted = 0 THEN 1 ELSE 0 END) AS rejected,
                       ROUND(AVG(seconds), 1) AS avg_seconds, ROUND(AVG(steps), 1) AS avg_steps,
                       SUM(tool_calls) AS tool_calls, SUM(failed_calls) AS failed_calls,
                       SUM(prompt_tokens) AS prompt_tokens, SUM(output_tokens) AS output_tokens,
                       MAX(started_at) AS last_run
                FROM agent_run_stats WHERE started_at >= ?{who} GROUP BY agent, kind ORDER BY runs DESC LIMIT 100""",
            params)
        return [dict(row) for row in rows]

    def summary(self, user_id: str | None, days: int = 30, all_users: bool = False,
                prices: dict[str, Any] | None = None, group_id: str | None = None) -> dict[str, Any]:
        """The usage of one account, or (all_users, the owner) of every account; group_id (all_users only) keeps the
        members of that group."""
        days = max(1, min(days, 365))
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        group_id = str(group_id) if all_users and group_id else None
        if not all_users:
            who, params = " AND user_id IS ?", (since, user_id)
        elif group_id:
            who, params = " AND user_id IN (SELECT user_id FROM user_group_members WHERE group_id = ?)", (since, group_id)
        else:
            who, params = "", (since,)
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
            f"""SELECT model, COUNT(*) AS turns, ROUND(AVG(seconds), 1) AS avg_seconds, SUM(prompt_tokens) AS prompt_tokens,
                       SUM(output_tokens) AS output_tokens,
                       ROUND(SUM(output_tokens) * 1.0 / NULLIF(SUM(seconds), 0), 1) AS tokens_per_second
                FROM turn_stats WHERE started_at >= ?{who} GROUP BY model ORDER BY turns DESC""", params)
        # 'eseguito' is the legacy name of the 'ok' outcome: rows written by earlier versions may still carry it
        tools = self._db.query(
            f"""SELECT tool, COUNT(*) AS calls, SUM(CASE WHEN outcome != 'eseguito' AND outcome != 'ok' THEN 1 ELSE 0 END) AS failures
                FROM audit_log WHERE created_at >= ?{who} GROUP BY tool ORDER BY calls DESC LIMIT 15""", params)
        models = [dict(r) for r in per_model]
        users: list[dict[str, Any]] = []
        groups: list[dict[str, Any]] = []
        per_group: list[dict[str, Any]] = []
        if all_users:                                   # one row per account and model, folded into one per account
            rows = self._db.query(
                f"""SELECT t.user_id, COALESCE(u.display_name, u.username, '') AS name, t.model, COUNT(*) AS turns,
                          SUM(t.prompt_tokens) AS prompt_tokens, SUM(t.output_tokens) AS output_tokens,
                          ROUND(SUM(t.seconds), 1) AS seconds
                   FROM turn_stats t LEFT JOIN users u ON u.id = t.user_id
                   WHERE t.started_at >= ?{who.replace(" user_id ", " t.user_id ", 1)} GROUP BY t.user_id, t.model""",
                params)
            chats = {row["user_id"]: row["chats"] for row in self._db.query(
                f"""SELECT user_id, COUNT(DISTINCT conversation_id) AS chats FROM turn_stats WHERE started_at >= ?{who}
                   GROUP BY user_id""", params)}
            groups = [dict(row) for row in self._db.query(
                "SELECT id, name FROM user_groups ORDER BY name COLLATE NOCASE, id")]
            members = [(row["group_id"], row["user_id"]) for row in self._db.query(
                "SELECT group_id, user_id FROM user_group_members")]
            names = {group["id"]: group["name"] for group in groups}
            member_of: dict[Any, list[str]] = {}
            for group, user in members:
                if group in names:
                    member_of.setdefault(user, []).append(names[group])
            folded: dict[Any, dict[str, Any]] = {}
            for row in [dict(r) for r in rows]:
                priced([row], prices)
                user = folded.setdefault(row["user_id"], {"user_id": row["user_id"], "name": row["name"], "turns": 0,
                                                          "chats": chats.get(row["user_id"], 0),
                                                          "prompt_tokens": 0, "output_tokens": 0, "seconds": 0,
                                                          "cost": None, "top_model": None,
                                                          "groups": sorted(member_of.get(row["user_id"], []),
                                                                           key=str.lower)})
                top = (row["turns"] or 0, row["output_tokens"] or 0)           # PC-4.4: the model it used most
                if user.get("_top") is None or top > user["_top"]:
                    user["top_model"], user["_top"] = row["model"], top
                for key in ("turns", "prompt_tokens", "output_tokens", "seconds"):
                    user[key] += row[key] or 0
                if row["cost"] is not None:
                    user["cost"] = round((user["cost"] or 0) + row["cost"], 4)
            for user in folded.values():
                user.pop("_top", None)
                user["seconds"] = round(user["seconds"], 1)
            users = sorted(folded.values(), key=lambda item: -item["turns"])[:MAX_USERS]
            per_group = group_rows([group for group in groups if group_id is None or group["id"] == group_id],
                                   members, folded)
        totals = {**dict(totals), "cost": priced(models, prices)}
        return {"days": days, "group": group_id, "groups": groups, "totals": totals,
                "per_day": [dict(r) for r in per_day], "per_model": models, "per_user": users, "per_group": per_group,
                "tools": [dict(r) for r in tools], "per_agent": self.per_agent(since, who, params),
                "benchmark": self.benchmark_history() if all_users else []}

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
