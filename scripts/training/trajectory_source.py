"""
Where the trajectory export (export_trajectories.py) reads a turn, and its success filter: the conversation
database opened READ-ONLY (task_runs / task_state / task_events of engine/agents/runs/task_store/, the messages
table) and the restore points undone by the user (data/checkpoints/<chat>/reverts.json,
engine/coding/workspace/checkpoints.py). rejection() says why a turn is not a successful owner trajectory.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- #
# Reading (read-only)
# --------------------------------------------------------------------------- #

def open_readonly(database: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)    # path %-encoded (#, ?)
    conn.row_factory = sqlite3.Row
    return conn


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def owner_accounts(conn: sqlite3.Connection) -> set[str]:
    """Accounts with the owner's powers (admin role); the person at the computer has no account (NULL)."""
    if "role" not in table_columns(conn, "users"):
        return set()
    return {row["id"] for row in conn.execute("SELECT id FROM users WHERE role = 'admin'")}


def json_or(text: Any, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def run_state(conn: sqlite3.Connection, run_id: str) -> dict:
    return {row["part"]: json_or(row["data"], None)
            for row in conn.execute("SELECT part, data FROM task_state WHERE run_id = ?", (run_id,))}


def run_events(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    return [{"kind": row["kind"], **(json_or(row["data"], {}) or {})}
            for row in conn.execute("SELECT kind, data FROM task_events WHERE run_id = ? ORDER BY seq", (run_id,))]


def turn_rows(conn: sqlite3.Connection, conversation_id: str, request_seq: int) -> list[sqlite3.Row]:
    """The request and every visible message after it, up to the next user message."""
    rows = conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq >= ? ORDER BY seq",
                        (conversation_id, request_seq)).fetchall()
    if not rows or rows[0]["role"] != "user":
        return []
    turn = [rows[0]]
    for row in rows[1:]:
        if row["role"] == "user":
            break
        turn.append(row)
    return turn


def reverts_of(data_dir: Path, conversation_id: str) -> list[dict]:
    from engine.coding.workspace.checkpoints import CheckpointStore
    return CheckpointStore(Path(data_dir) / "checkpoints").reverts(conversation_id)


# --------------------------------------------------------------------------- #
# Success filter
# --------------------------------------------------------------------------- #

def _local_naive(iso: str | None) -> datetime | None:
    """Task-store times are UTC; restore-point times are local and naive."""
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return None
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


def was_reverted(run: dict, state: dict, reverts: list[dict]) -> bool:
    """The restore point of the turn was undone (restore / reject in the editor / replay with restore)."""
    number = (state.get("checkpoint") or {}).get("id")
    if number is None or not reverts:
        return False
    start = _local_naive(run.get("started_at"))
    end = _local_naive(run.get("ended_at") or run.get("updated_at"))
    for item in reverts:
        if item.get("number") != number:
            continue
        created = _local_naive(item.get("created_at"))
        if created is None or start is None:
            return True                                      # cannot tell which turn: be conservative
        if start - timedelta(seconds=5) <= created <= (end or created) + timedelta(seconds=5):
            return True
    return False


def verified(state: dict, events: list[dict]) -> bool:
    summary = ((state.get("verification") or {}).get("summary") or {})
    if summary.get("tests_status"):
        return summary["tests_status"] == "passed"
    last_patch = max((i for i, e in enumerate(events) if e["kind"] == "patch"), default=-1)
    tests = [(i, e) for i, e in enumerate(events) if e["kind"] == "test"]
    if not tests:
        return False
    index, last = tests[-1]
    return index > last_patch and bool(last.get("ok"))


def rejection(run: dict, chat: dict, state: dict, events: list[dict], reverts: list[dict], owners: set[str],
              final_feedback: str | None) -> str | None:
    """Why the turn is not a successful owner trajectory (None = export it)."""
    if run.get("status") != "finished":
        return "not_finished"
    if chat.get("temporary"):
        return "temporary_chat"
    for user in (run.get("user_id"), chat.get("user_id")):
        if user is not None and user not in owners:
            return "not_owner"
    if not verified(state, events):
        return "not_verified"
    findings = (state.get("verification") or {}).get("findings") or []
    if any(f.get("blocking") for f in findings if isinstance(f, dict)):
        return "blocking_findings"
    if (state.get("claims") or {}).get("contradicted"):
        return "contradicted_claims"
    if any(e["kind"] == "tool" and e.get("denied") for e in events):
        return "permission_denied"
    if was_reverted(run, state, reverts):
        return "reverted"
    if final_feedback == "down":
        return "negative_feedback"
    return None
