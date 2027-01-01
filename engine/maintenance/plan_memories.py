"""
Stored memories that tell a dated plan as the present, marked superseded (engine/memory/plan_dates.py; owner's rule: old
wrong facts are corrected or marked, never raised again). A memory may tell a plan as already done while every other
memory of it dates it in the future.

  findings(memories, messages)  the memories to mark, oldest first, each {id, name, kind, detail}:
      plan_as_present  a memory of what the person does (works, studies, lives...) that writes no date and no future,
                       naming a place of a plan (a project memory whose
                       dates come after the day it was written: plan_dates.plan_span) already known and not begun
                       when the memory was written (a fact older than the plan was true then)
      lost_dates       a memory that writes no date while a message of the user in its chat, in the WINDOW_S before it
                       was written, dates the same thing in the future (plan_dates.dropped)
  apply(conn, found, today)  each memory marked: plan_dates.SUPERSEDED before its description, a line saying why after
               its content, unconfirmed and due for review today (the memory panel asks Keep or Delete), and a version
               of the change in its history (actor "engine"). Nothing is deleted; a superseded memory is left out of
               the memory index and of a turn's memories (memory.plan_dates)
  run(path, write)  refused while the engine runs (its pid in <data>/run/engine.pid); a dry run by default (the store
               opened read-only); with `write`, a copy of the store first (<store>.bak_plans_<time>, SQLite's own
               backup), then the marks in one transaction

    python -m engine.maintenance.plan_memories <space>/conversations/conversations.sqlite3 [--user <id>] [--write]

The memory mirror (the .md files) is rewritten by the engine at its next memory write.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from engine.memory.plan_dates import SUPERSEDED, dates_of, dropped, names, plan_span, superseded

# what a person does somewhere: works, studies, researches, lives, stays (Italian and English)
DOING = re.compile(r"(?<!\w)(?:lavor\w*|ricerc\w*|studi\w*|viv\w*|soggiorn\w*|si\s+trova|works?|working|research\w*|"
                   r"stud(?:y|ies|ying)|lives?|living|stays?|conducts?)(?!\w)", re.IGNORECASE)
# a word of the future: a future verb, "quando", "prossimo", "will", "next"
FUTURE = re.compile(r"(?<!\w)(?:quando|prossim[oaie]|tra\s+(?:qualche|un|una|pochi)|will|going\s+to|when|next|soon|"
                    r"presto|[a-zà-ÿ]{3,}(?:rai|remo|rete|ranno|rò|rà))(?!\w)", re.IGNORECASE)
WINDOW_S = 3 * 3600.0                # a consolidation runs after its turn, sometimes deferred until CarlEgid is idle
ACTOR, ACTION = "engine", "edited"
FIELDS = ("name", "type", "description", "content", "why", "scope", "review_at", "confirmed")


def _day(value: Any) -> date:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return date.today()


def _moment(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value or "")).timestamp()
    except ValueError:
        return 0.0


def _future(text: str) -> bool:
    return bool(FUTURE.search(text or ""))


def findings(memories: list[dict], messages: dict[str, list[dict]]) -> list[dict]:
    """The memories to mark (see the module docstring)."""
    plans = [(memory, span) for memory in memories if (span := plan_span(memory)) and not superseded(memory)]
    found = []
    for memory in sorted(memories, key=lambda item: str(item.get("created_at") or "")):
        text = f"{memory.get('description') or ''}\n{memory.get('content') or ''}"
        if memory.get("type") not in ("user", "project") or superseded(memory) or plan_span(memory) \
                or dates_of(text, _day(memory.get("created_at"))):
            continue
        written, named = _day(memory.get("created_at")), names(text)
        plan = next((other for other, span in plans if other["id"] != memory["id"] and span[0] > written
                     and str(other.get("created_at") or "") <= str(memory.get("created_at") or "")
                     and named & names(f"{other.get('description') or ''}\n{other.get('content') or ''}")), None)
        if plan is not None and DOING.search(text) and not _future(text):
            found.append({"id": memory["id"], "name": memory["name"], "kind": "plan_as_present",
                          "detail": f"a plan not begun when it was written, dated in '{plan['name']}'"})
            continue
        at = _moment(memory.get("created_at"))
        for message in messages.get(str(memory.get("source_conversation_id") or ""), []):
            moment = _moment(message.get("created_at"))
            lost = dropped(memory, str(message.get("content") or ""), _day(message.get("created_at"))) \
                if at - WINDOW_S <= moment <= at else []
            if lost:
                found.append({"id": memory["id"], "name": memory["name"], "kind": "lost_dates",
                              "detail": "its message dated it " + ", ".join(day.isoformat() for day in lost)})
                break
    return found


def apply(conn: sqlite3.Connection, found: list[dict], today: date) -> int:
    """Mark the memories `found` (one transaction of the caller); how many were marked."""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    marked = 0
    for item in found:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (item["id"],)).fetchone()
        if row is None or superseded(dict(row)):
            continue
        if not conn.execute("SELECT 1 FROM memory_versions WHERE memory_id = ? LIMIT 1", (item["id"],)).fetchone():
            _version(conn, row, "earlier", "earlier", None, row["updated_at"])     # its state before the history
        why = f"{item['kind'].replace('_', ' ')}: {item['detail']}"
        conn.execute("UPDATE memories SET description = ?, content = ?, confirmed = 0, review_at = ?, updated_at = ? "
                     "WHERE id = ?", (f"{SUPERSEDED} {row['description']}",
                                      f"{row['content']}\n(Superseded on {today.isoformat()}: {why}.)",
                                      today.isoformat(), now, item["id"]))
        _version(conn, conn.execute("SELECT * FROM memories WHERE id = ?", (item["id"],)).fetchone(), ACTION, ACTOR,
                 f"marked superseded (plan_memories): {why}"[:200], now)
        marked += 1
    return marked


def _version(conn: sqlite3.Connection, row: sqlite3.Row, action: str, actor: str, detail: str | None, at: str) -> None:
    last = conn.execute("SELECT MAX(version) FROM memory_versions WHERE memory_id = ?", (row["id"],)).fetchone()[0]
    conn.execute(f"INSERT INTO memory_versions (memory_id, version, user_id, action, actor, detail, {', '.join(FIELDS)}, "
                 f"source_conversation_id, created_at) VALUES (?, ?, ?, ?, ?, ?, {', '.join('?' for _ in FIELDS)}, ?, ?)",
                 (row["id"], (last or 0) + 1, row["user_id"], action, actor, detail, *(row[field] for field in FIELDS),
                  row["source_conversation_id"], at))


def engine_running(path: Path) -> bool:
    """A live engine process holds the data folder the store is in (its <data>/run/engine.pid)."""
    from engine.app.launch import is_carlegid_process

    for folder in Path(path).resolve().parents:
        pid_path = folder / "run" / "engine.pid"
        if pid_path.is_file():
            text = pid_path.read_text(encoding="utf-8").strip()
            return text.isdigit() and is_carlegid_process("engine", int(text))
    return False


def backup(path: Path, now: float | None = None) -> Path:
    """A copy of the store beside it (SQLite's own backup: the WAL included), never over an older one."""
    copy = path.with_name(f"{path.name}.bak_plans_{time.strftime('%Y%m%d%H%M%S', time.localtime(now))}")
    if copy.exists():
        raise FileExistsError(copy)
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as source, sqlite3.connect(copy) as target:
        source.backup(target)
    return copy


def _read(conn: sqlite3.Connection, user_id: str | None) -> tuple[list[dict], dict[str, list[dict]]]:
    memories = [dict(row) for row in conn.execute(
        "SELECT id, name, type, description, content, created_at, updated_at, source_conversation_id, user_id "
        "FROM memories WHERE type IN ('user', 'project') AND (? IS NULL OR user_id = ?)", (user_id, user_id))]
    chats = {str(memory["source_conversation_id"]) for memory in memories if memory.get("source_conversation_id")}
    messages: dict[str, list[dict]] = {}
    for chat in chats:
        messages[chat] = [dict(row) for row in conn.execute(
            "SELECT content, created_at FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY seq", (chat,))]
    return memories, messages


def run(path: Path, write: bool = False, user_id: str | None = None, today: date | None = None) -> dict[str, Any]:
    """The migration of one chat space's store (see the module docstring); a report of what was (or would be) marked."""
    path = Path(path)
    if engine_running(path):
        return {"refused": "the engine is running: stop CarlEgid first"}
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memories'").fetchone():
            return {"memories": [], "marked": 0, "written": False, "note": "no memories in this store"}
        found = findings(*_read(conn, user_id))
    report: dict[str, Any] = {"memories": found, "marked": 0, "written": False}
    if write and found:
        report["backup"] = str(backup(path))
        conn = sqlite3.connect(path)
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                report["marked"] = apply(conn, found, today or date.today())
        finally:
            conn.close()
        report["written"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mark the memories that tell a dated plan as the present.")
    parser.add_argument("store", type=Path, help="<chat space>/conversations/conversations.sqlite3")
    parser.add_argument("--user", default=None, help="only the memories of this user id")
    parser.add_argument("--write", action="store_true", help="back up the store, then mark the memories")
    args = parser.parse_args(argv)
    print(json.dumps(run(args.store, args.write, args.user), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
