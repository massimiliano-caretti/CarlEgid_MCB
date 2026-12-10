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


def account_quotas(connection: sqlite3.Connection) -> None:
    """Version 36 (PC-4.4): account_quotas, the administrator's daily limits of an account or a group (scope "user" |
    "group", NULL = no limit of that kind; engine/security/auth/quotas.py). A new table only: a previous version reads
    everything as before and limits nobody."""
    connection.execute("CREATE TABLE IF NOT EXISTS account_quotas (scope TEXT NOT NULL, target_id TEXT NOT NULL, "
                       "messages_per_day INTEGER, tokens_per_day INTEGER, updated_at TEXT NOT NULL, "
                       "PRIMARY KEY (scope, target_id))")


MORE_STEPS = (
    Step(35, "projects.never_leaves: the \"never leaves this computer\" switch (PC-2.1)", project_never_leaves),
    Step(36, "account_quotas: the administrator's daily limits of an account or a group (PC-4.4)", account_quotas),
)

__all__ = ["MORE_STEPS", "account_quotas", "project_never_leaves"]
