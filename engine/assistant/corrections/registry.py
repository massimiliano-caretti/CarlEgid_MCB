"""
The one registry of CarlEgid of the errors its checks catch in the synthetic persons' lines (TODO_LIST R28.7; the
owner, 2026-11-10: "non un registro locale per utente ma uno unico di carlegid ... così un unico registro gestisce
tutti gli errori"). One file for the whole install, every user and every person: <data>/corrections/registry.sqlite3.

  record(kind, source, language, line)   a check fired: its kind ("misquote", "wrong_hour", "Final answer leaves out
                                         a part of the question"...), where ("talk", "chat"), the line's language
  counts(since)                          how often each kind fired, by source and language
  anonymous()                            what may leave the machine: kinds, sources, languages, counts and the first
                                         and last DAY only, never a line nor a person (casebook.json, exported)
  lines(kind, limit)                     the lines a kind caught, for the one who fixes it on THIS machine

A line is kept on this machine only (LINE_CHARS, the last KEEP per kind), so a Claude asked to correct can read what
went wrong; it never leaves it (the export guard, scripts/dev/private_text.py, would stop it). Never raises: a
registry that cannot be written loses the case, never the answer.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

LINE_CHARS = 400
KEEP = 50                                   # lines kept per kind (the counts are kept for ever)
_STATE = {"path": None}
_LOCK = threading.Lock()


def configure(data_dir: Path | str) -> None:
    """The install's data folder (CarlEgid's, never a person's own): the registry lives under it."""
    _STATE["path"] = Path(data_dir) / "corrections" / "registry.sqlite3"


def path() -> Path | None:
    return _STATE["path"]


def _connect(file: Path) -> sqlite3.Connection:
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=2.0)
    db.execute("CREATE TABLE IF NOT EXISTS cases (kind TEXT, source TEXT, language TEXT, at REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS lines (kind TEXT, at REAL, line TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS cases_kind ON cases (kind)")
    return db


def record(kind: str, source: str, language: str = "", line: str = "") -> None:
    record_many([kind], source, language, line)


def record_many(kinds: list[str], source: str, language: str = "", line: str = "") -> None:
    """The checks that fired on one line: a case each, the line kept here (the last KEEP of its kind)."""
    file = _STATE["path"]
    kinds = [str(kind) for kind in dict.fromkeys(kinds or []) if kind]
    if file is None or not kinds:
        return
    now = time.time()
    try:
        with _LOCK, _connect(file) as db:
            db.executemany("INSERT INTO cases VALUES (?, ?, ?, ?)",
                           [(kind, source, str(language or "")[:2], now) for kind in kinds])
            if line:
                db.executemany("INSERT INTO lines VALUES (?, ?, ?)",
                               [(kind, now, str(line)[:LINE_CHARS]) for kind in kinds])
                for kind in kinds:
                    db.execute("DELETE FROM lines WHERE kind = ? AND at NOT IN (SELECT at FROM lines WHERE kind = ? "
                               "ORDER BY at DESC LIMIT ?)", (kind, kind, KEEP))
    except (sqlite3.Error, OSError) as exc:            # a case lost, never the answer
        logger.warning("Corrections registry not written: %s", exc)


def counts(since: float = 0.0) -> list[dict]:
    """[{kind, source, language, count}] since `since`, the most frequent first."""
    file = _STATE["path"]
    if file is None or not file.exists():
        return []
    with _connect(file) as db:
        rows = db.execute("SELECT kind, source, language, COUNT(*) FROM cases WHERE at >= ? "
                          "GROUP BY kind, source, language ORDER BY COUNT(*) DESC, kind", (since,)).fetchall()
    return [{"kind": kind, "source": source, "language": language, "count": count}
            for kind, source, language, count in rows]


def anonymous() -> list[dict]:
    """What may leave the machine: no line, no person, only kinds, counts and days."""
    file = _STATE["path"]
    if file is None or not file.exists():
        return []
    with _connect(file) as db:
        rows = db.execute("SELECT kind, source, language, COUNT(*), MIN(at), MAX(at) FROM cases "
                          "GROUP BY kind, source, language ORDER BY kind, source, language").fetchall()
    day = lambda at: datetime.fromtimestamp(at).strftime("%Y-%m-%d")   # noqa: E731
    return [{"kind": kind, "source": source, "language": language, "count": count, "first": day(first),
             "last": day(last)} for kind, source, language, count, first, last in rows]


def lines(kind: str, limit: int = 20) -> list[str]:
    """The latest lines of a kind, newest first (this machine only)."""
    file = _STATE["path"]
    if file is None or not file.exists():
        return []
    with _connect(file) as db:
        return [row[0] for row in db.execute("SELECT line FROM lines WHERE kind = ? ORDER BY at DESC LIMIT ?",
                                            (kind, limit))]


__all__ = ["anonymous", "configure", "counts", "lines", "path", "record", "record_many"]
