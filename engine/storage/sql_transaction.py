"""
The one way a block of SQLite statements becomes a transaction (CRIT-4, owner's finding 2026-12-19).

`atomic(connection)` commits when the block ends normally and rolls back on ANY interruption: an exception, but also
asyncio.CancelledError, KeyboardInterrupt, SystemExit and GeneratorExit (BaseException). Catching only Exception left
the first statements of a cancelled block open on a long-lived connection, and the next unrelated commit wrote them:
half a transaction. A failed COMMIT (a deferred constraint, a busy or full disk) is rolled back too, so the
connection never stays inside a transaction. The original exception is always the one raised: a rollback that fails
as well is logged, never put in its place.

Every helper of the engine that keeps a connection open and commits a series of writes uses it (Database.transaction,
the coding repo index, the data builder's block cache); a connection closed right after its writes needs nothing
(closing discards an open transaction).
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from typing import Iterator, TypeVar

logger = logging.getLogger(__name__)

Connection = TypeVar("Connection")


@contextmanager
def atomic(connection: Connection, begin: str | None = None) -> Iterator[Connection]:
    """The block's statements committed together, or none of them (rollback on any BaseException, re-raised).
    `begin`: an explicit opening statement ("BEGIN", "BEGIN IMMEDIATE") for a connection in autocommit mode."""
    if begin:
        connection.execute(begin)
    try:
        yield connection
        connection.commit()
    except BaseException:
        try:
            connection.rollback()
        except (sqlite3.Error, AttributeError) as exc:   # never hides the interruption that brought us here
            logger.warning("SQLite rollback failed after an interrupted transaction: %s", exc)
        raise
