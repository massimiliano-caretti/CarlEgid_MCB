"""
The check blocks: each gives {ok, reason}; a failed check drops the row unless the block says drop_failed: false.

  check_schema  the value (or the text, read as JSON) against the block's JSON schema: jsonschema, in this process (a
                validation reads data, it runs nothing)
  check_sql     the value run as SQL in a fresh IN-MEMORY SQLite after the block's set-up statements, in a worker
                thread: ATTACH (the only way out to a file), extension loading and PRAGMAs are refused by an
                authoriser, a statement is stopped after SQL_LIMIT_S, a value is at most SQL_MAX_LENGTH bytes
  check_python  the block's check(value, row) in CarlEgid's code sandbox (sandbox_checks.py: the plan and runner the
  check_js      agents' scripts run under, network off), never in this process; many rows in one sandboxed process
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time

SQL_LIMIT_S = 2.0
SQL_MAX_LENGTH = 1_000_000
SQL_STEPS = 10_000                       # progress handler: called every this many virtual machine steps
DENIED = {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA}


def verdict(ok: bool, reason: str = "") -> dict:
    return {"ok": bool(ok), "reason": str(reason)[:500]}


# --------------------------------------------------------------------------- #
# JSON schema
# --------------------------------------------------------------------------- #

def schema_check(value: object, schema: dict) -> dict:
    from engine.agents.chat.structured_output import validation_errors

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            return verdict(False, f"not JSON: {exc}")
    errors = validation_errors(value, schema)
    return verdict(not errors, "; ".join(errors))


# --------------------------------------------------------------------------- #
# SQL in an in-memory SQLite
# --------------------------------------------------------------------------- #

def _authorizer(action, *_):
    if action in DENIED:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and str(_[1] or "").lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _connection() -> tuple[sqlite3.Connection, list[float]]:
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, SQL_MAX_LENGTH)
    connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    connection.set_authorizer(_authorizer)
    deadline = [0.0]
    connection.set_progress_handler(lambda: 1 if time.monotonic() > deadline[0] else 0, SQL_STEPS)
    return connection, deadline


def _run(connection: sqlite3.Connection, deadline: list[float], script: str) -> list:
    """Every statement of `script`; the rows of the last one."""
    rows: list = []
    deadline[0] = time.monotonic() + SQL_LIMIT_S
    remaining = script
    while remaining.strip():
        cursor = connection.cursor()
        statement, remaining = _first_statement(remaining)
        cursor.execute(statement)
        rows = cursor.fetchmany(1000)
    return rows


def _first_statement(script: str) -> tuple[str, str]:
    """The first complete statement and the rest (sqlite3.complete_statement finds where it ends)."""
    for index, character in enumerate(script):
        if character == ";" and sqlite3.complete_statement(script[:index + 1]):
            return script[:index + 1], script[index + 1:]
    return script, ""


def sql_setup_problem(setup: str) -> str:
    connection, deadline = _connection()
    try:
        _run(connection, deadline, setup)
        return ""
    except sqlite3.Error as exc:
        return f"the set-up does not run: {exc}"
    finally:
        connection.close()


def _sql(value: object, setup: str, expect_rows: bool) -> dict:
    connection, deadline = _connection()
    try:
        if setup.strip():
            _run(connection, deadline, setup)
        rows = _run(connection, deadline, str(value))
    except sqlite3.Error as exc:
        reason = "stopped: longer than {:g} s".format(SQL_LIMIT_S) if "interrupted" in str(exc) else str(exc)
        return verdict(False, reason)
    finally:
        connection.close()
    if expect_rows and not rows:
        return verdict(False, "the query returned no row")
    return verdict(True, f"{len(rows)} row(s)")


async def sql_check(value: object, setup: str, expect_rows: bool) -> dict:
    return await asyncio.to_thread(_sql, value, setup, expect_rows)
