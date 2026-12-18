"""
SEC-2: the audit log made tamper-evident. Every row written to audit_log (audit_log.py) is also linked into an
append-only chain beside the database, <database folder>/audit/chain.jsonl, one line per row:

    {"n": 41, "id": "<the row's id>", "h": HMAC-SHA256(key, <h of line 40> + <the row's fields, canonical JSON>)}

The key is derived from CarlEgid's secrets key, which lives OUTSIDE the data folder (engine/core/platform/
secret_seal.py: ~/.config/carlegid/secrets.key, mode 600): rewriting a row AND its chain line needs that file too.
The audit log is never pruned (an account's deletion keeps it), so every gap is a finding.

    link(database, row)       appends the row's line (the last hash kept in memory: one short write per tool call)
    head(database)            (n, h, row id) of the last line (SR26-37's checkpoint: audit_checkpoint.py)
    verify(database)          every chained row read back and checked: rows changed, rows deleted, chain lines
                              removed or reordered, rows written into the database without going through the log
                              (after the chain began); {"ok", "lines", "since", "problems"}
Rows from before the chain began are not judged ("since" says from when the log is covered), nor the rows of a temporary
chat that still exists: they are never chained and go with the chat (audit_log.py, docs/TEMPORARY_CHAT.md).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from pathlib import Path
from typing import Any

FIELDS = ("id", "created_at", "user_id", "conversation_id", "agent", "tool", "arguments", "outcome", "summary",
          "decided_by")
FOLDER, FILE_NAME = "audit", "chain.jsonl"
GENESIS = "0" * 64
MAX_PROBLEMS = 20
BATCH = 500

_lock = threading.Lock()
_last: dict[str, tuple[int, str]] = {}                  # chain file -> (last n, last h)


def chain_path(database: Any) -> Path:
    return Path(database._file).resolve().parent / FOLDER / FILE_NAME


def _key() -> bytes:
    from engine.core.platform import secret_seal

    return secret_seal.derived_key("audit-chain")


def _digest(key: bytes, previous: str, row: dict[str, Any]) -> str:
    canonical = json.dumps([row.get(name) for name in FIELDS], ensure_ascii=False, separators=(",", ":"))
    return hmac.new(key, (previous + canonical).encode("utf-8"), hashlib.sha256).hexdigest()


def _tail(path: Path) -> tuple[int, str]:
    """(n, h) of the chain's last line, (0, GENESIS) for an empty or new chain."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 4096))
            lines = [line for line in handle.read().splitlines() if line.strip()]
    except FileNotFoundError:
        return 0, GENESIS
    if not lines:
        return 0, GENESIS
    last = json.loads(lines[-1])
    return int(last["n"]), str(last["h"])


def link(database: Any, row: dict[str, Any]) -> None:
    path = chain_path(database)
    key = _key()
    with _lock:
        if str(path) not in _last:
            path.parent.mkdir(parents=True, exist_ok=True)
            _last[str(path)] = _tail(path)
        number, previous = _last[str(path)]
        digest = _digest(key, previous, row)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"n": number + 1, "id": row["id"], "h": digest}, separators=(",", ":")) + "\n")
        _last[str(path)] = (number + 1, digest)


def _complete_lines(text: str) -> list[str]:
    """The lines of a chain text without a last line still being appended (link() writes a line and its newline at
    once: a text not ending with a newline was read in the middle of that write)."""
    lines = text.split("\n")
    return lines[:-1]


def head(database: Any) -> tuple[int, str, str]:
    """(n, h, row id) of the chain's last line now ((0, GENESIS, "") for an empty or missing chain): SR26-37's
    checkpoint (engine/maintenance/audit_checkpoint.py)."""
    try:
        with open(chain_path(database), "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 4096))
            lines = [line for line in _complete_lines(handle.read().decode("utf-8", "replace")) if line.strip()]
    except FileNotFoundError:
        return 0, GENESIS, ""
    if not lines:
        return 0, GENESIS, ""
    last = json.loads(lines[-1])
    return int(last["n"]), str(last["h"]), str(last["id"])


def forget(database: Any) -> None:
    """The chain re-read from its file at the next link (a restored backup, a test's fresh database)."""
    with _lock:
        _last.pop(str(chain_path(database)), None)


def verify(database: Any) -> dict[str, Any]:
    path = chain_path(database)
    problems: list[str] = []
    try:
        raw = _complete_lines(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"ok": True, "lines": 0, "since": None, "problems": []}
    key = _key()
    entries: list[dict[str, Any]] = []
    for index, line in enumerate(raw, 1):
        try:
            entry = json.loads(line)
            entries.append({"n": int(entry["n"]), "id": str(entry["id"]), "h": str(entry["h"])})
        except (ValueError, KeyError, TypeError):
            problems.append(f"chain line {index} is damaged")
    rows: dict[str, dict[str, Any]] = {}
    for start in range(0, len(entries), BATCH):
        ids = [entry["id"] for entry in entries[start:start + BATCH]]
        found = database.query(f"SELECT {', '.join(FIELDS)} FROM audit_log WHERE id IN ({','.join('?' * len(ids))})",
                               tuple(ids))
        rows.update({row["id"]: dict(row) for row in found})
    previous, expected_n = GENESIS, None
    for entry in entries:
        if expected_n is not None and entry["n"] != expected_n:
            problems.append(f"chain lines {expected_n}..{entry['n'] - 1} are missing (removed from the chain)")
        expected_n = entry["n"] + 1
        row = rows.get(entry["id"])
        if row is None:
            problems.append(f"audit row {entry['id']} (line {entry['n']}) was deleted from the database")
        elif _digest(key, previous, row) != entry["h"]:
            problems.append(f"audit row {entry['id']} (line {entry['n']}, {row.get('tool')}) was changed, or the "
                            "chain line before it was")
        previous = entry["h"]
    since = None
    if entries and entries[0]["id"] in rows:
        since = rows[entries[0]["id"]]["created_at"]
        chained = {entry["id"] for entry in entries}
        later = database.query("SELECT id FROM audit_log WHERE created_at >= ? AND (conversation_id IS NULL OR "
                               "conversation_id NOT IN (SELECT id FROM conversations WHERE temporary = 1))", (since,))
        extra = [row["id"] for row in later if row["id"] not in chained]
        if extra:
            problems.append(f"{len(extra)} audit rows were written into the database without the log "
                            f"(e.g. {extra[0]})")
    return {"ok": not problems, "lines": len(entries), "since": since, "problems": problems[:MAX_PROBLEMS]}


__all__ = ["chain_path", "forget", "head", "link", "verify"]
