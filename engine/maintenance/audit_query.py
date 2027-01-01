"""
PC-4.4: the audit log of every account, for the admin panel's Audit log tab (engine/api/routes/system/admin.py; the
owner / administrator only). The log itself is engine/maintenance/audit_log.py; each account still sees its own
actions in its Activity panel (GET /api/audit).

    Filters   person ("" every one, "owner" this computer with nobody signed in, else an account id), action (a tool
              or an "admin:..." / "invite:..." / "quota:..." entry, exact), outcome (ok | error | denied, the legacy
              names included), text (in the action, summary or arguments), from / to (local dates, YYYY-MM-DD)
    page      newest first, `limit` rows from `offset`, with the total of the filter
    CSV       the same filter, at most MAX_CSV rows; a cell that a spreadsheet would read as a formula (= + - @ and
              the tab / carriage return) starts with a quote
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from engine.maintenance.audit_log import LEGACY_OUTCOMES, normalize_outcome
from engine.storage.database import Database

OWNER = "owner"
MAX_PAGE = 500
MAX_CSV = 50_000
MAX_ACTIONS = 200
CSV_FIELDS = ("created_at", "person", "agent", "action", "outcome", "decided_by", "conversation_id", "summary",
              "arguments")
FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _bound(day: str, end: bool) -> str | None:
    """A local date's first instant (end: the next day's) as the UTC text of created_at; None if not a date."""
    try:
        parsed = date.fromisoformat(str(day or "").strip()[:10])
    except ValueError:
        return None
    local = datetime.combine(parsed + timedelta(days=1 if end else 0), time()).astimezone()
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


def _where(person: str = "", action: str = "", outcome: str = "", text: str = "", since: str = "",
           until: str = "") -> tuple[str, list[Any]]:
    clauses, params = [], []
    if person == OWNER:
        clauses.append("a.user_id IS NULL")
    elif person:
        clauses.append("a.user_id = ?")
        params.append(person)
    if action:
        clauses.append("a.tool = ?")
        params.append(action[:200])
    if outcome:
        names = [outcome] + [old for old, new in LEGACY_OUTCOMES.items() if new == outcome]
        clauses.append(f"a.outcome IN ({','.join('?' * len(names))})")
        params += names
    if text.strip():
        pattern = "%" + text.strip()[:200].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        clauses.append("(a.tool LIKE ? ESCAPE '\\' OR a.summary LIKE ? ESCAPE '\\' OR a.arguments LIKE ? ESCAPE '\\')")
        params += [pattern] * 3
    for value, end in ((since, False), (until, True)):
        bound = _bound(value, end) if value else None
        if bound:
            clauses.append("a.created_at < ?" if end else "a.created_at >= ?")
            params.append(bound)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


SELECT = """SELECT a.id, a.created_at, a.user_id, a.conversation_id, a.agent, a.tool, a.arguments, a.outcome,
                   a.summary, a.decided_by, COALESCE(u.display_name, u.username) AS person
            FROM audit_log a LEFT JOIN users u ON u.id = a.user_id"""


def _row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["outcome"] = normalize_outcome(item["outcome"])
    item["action"] = item.pop("tool")
    if item["person"] is None:
        item["person"] = "" if item["user_id"] else OWNER        # a deleted account keeps its id, no name
    return item


def page(database: Database, limit: int = 100, offset: int = 0, **filters: str) -> dict[str, Any]:
    """{"rows", "total"} of the filter, newest first."""
    where, params = _where(**filters)
    total = database.query(f"SELECT COUNT(*) AS n FROM audit_log a{where}", tuple(params))[0]["n"]
    rows = database.query(f"{SELECT}{where} ORDER BY a.created_at DESC, a.rowid DESC LIMIT ? OFFSET ?",
                          (*params, max(1, min(int(limit), MAX_PAGE)), max(0, int(offset))))
    return {"rows": [_row(row) for row in rows], "total": total}


def choices(database: Database) -> dict[str, Any]:
    """The filters' choices: the actions found (most frequent first) and the people with a row."""
    actions = database.query("SELECT tool, COUNT(*) AS n FROM audit_log GROUP BY tool ORDER BY n DESC, tool LIMIT ?",
                             (MAX_ACTIONS,))
    people = database.query("""SELECT u.id, COALESCE(u.display_name, u.username) AS name FROM users u
                               ORDER BY name COLLATE NOCASE""")
    return {"actions": [{"action": row["tool"], "count": row["n"]} for row in actions],
            "people": [{"id": OWNER, "name": ""}] + [dict(row) for row in people]}


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(FORMULA) else text


def csv_text(database: Database, **filters: str) -> str:
    """The filter's rows (at most MAX_CSV, newest first) as CSV with a header line."""
    where, params = _where(**filters)
    rows = database.query(f"{SELECT}{where} ORDER BY a.created_at DESC, a.rowid DESC LIMIT ?", (*params, MAX_CSV))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_FIELDS)
    for row in rows:
        item = _row(row)
        writer.writerow([_cell(item.get(field)) for field in CSV_FIELDS])
    return out.getvalue()


__all__ = ["CSV_FIELDS", "MAX_CSV", "MAX_PAGE", "OWNER", "choices", "csv_text", "page"]
