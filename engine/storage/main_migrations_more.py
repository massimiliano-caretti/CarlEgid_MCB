"""
The main database's numbered migration steps from version 35 on (MORE_STEPS; main_migrations.py holds 1-34 and
MAIN_STEPS, which ends with these). The same rules: idempotent, its own transaction, never edited once released.
"""

from __future__ import annotations

import sqlite3

from engine.storage.migrations import Step, add_columns


def project_never_leaves(connection: sqlite3.Connection) -> None:
    """Version 35 (PC-2.1): projects.never_leaves, the project dialog's "never leaves this computer" switch
    (engine/security/privacy/never_leaves.py); off for the projects of before. A previous version reads its projects
    as before and ignores the column."""
    add_columns(connection, {"projects": [("never_leaves", "INTEGER NOT NULL DEFAULT 0")]})


MORE_STEPS = (
    Step(35, "projects.never_leaves: the \"never leaves this computer\" switch (PC-2.1)", project_never_leaves),
)

__all__ = ["MORE_STEPS", "project_never_leaves"]
