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


def agent_projects(connection: sqlite3.Connection) -> None:
    """Version 37 (PC-7.1): the projects run by several agents (engine/agents/projects/store.py): agent_projects (goal,
    account, permissions ceiling, shared budget and what it spent, the integrated patch), agent_project_tasks (one
    row per task: role, dependencies, files, tools, budget, criteria, status, assignee, the hand-off brief and result
    as JSON) and agent_project_decisions (the log of what changed the plan, who and why). New tables only: a
    previous version reads everything as before and never sees them."""
    connection.execute("CREATE TABLE IF NOT EXISTS agent_projects (id TEXT PRIMARY KEY, user_id TEXT, "
                       "title TEXT NOT NULL, goal TEXT NOT NULL, folder TEXT NOT NULL DEFAULT '', "
                       "conversation_id TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '', "
                       "status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', snapshot TEXT NOT NULL DEFAULT '', "
                       "permissions_json TEXT NOT NULL DEFAULT '{}', budget_json TEXT NOT NULL DEFAULT '{}', "
                       "spent_json TEXT NOT NULL DEFAULT '{}', integration_json TEXT NOT NULL DEFAULT '{}', "
                       "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_agent_projects_user ON agent_projects (user_id, updated_at)")
    connection.execute("CREATE TABLE IF NOT EXISTS agent_project_tasks (project_id TEXT NOT NULL, id TEXT NOT NULL, "
                       "seq INTEGER NOT NULL, title TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', "
                       "role TEXT NOT NULL, depends_json TEXT NOT NULL DEFAULT '[]', "
                       "files_json TEXT NOT NULL DEFAULT '[]', tools_json TEXT NOT NULL DEFAULT '[]', "
                       "budget_json TEXT NOT NULL DEFAULT '{}', success_json TEXT NOT NULL DEFAULT '[]', "
                       "side_effects INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, "
                       "assignee TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', "
                       "replans INTEGER NOT NULL DEFAULT 0, brief_json TEXT NOT NULL DEFAULT '{}', "
                       "result_json TEXT NOT NULL DEFAULT '{}', spent_json TEXT NOT NULL DEFAULT '{}', "
                       "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, ended_at TEXT, "
                       "PRIMARY KEY (project_id, id))")
    connection.execute("CREATE TABLE IF NOT EXISTS agent_project_decisions (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "project_id TEXT NOT NULL, at TEXT NOT NULL, who TEXT NOT NULL, kind TEXT NOT NULL, "
                       "text TEXT NOT NULL, why TEXT NOT NULL DEFAULT '', task_id TEXT NOT NULL DEFAULT '')")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_agent_project_decisions ON agent_project_decisions "
                       "(project_id, seq)")


def artifact_bridges(connection: sqlite3.Connection) -> None:
    """Version 38 (docs/ARTIFACTS.md §9): canvas_artifacts, which document artifact each old canvas document was copied
    into and up to which of its versions (engine/assistant/artifacts/canvas_migration.py), and
    artifact_comment_answers, the version CarlEgid made when it answered a comment (or why it made none;
    engine/assistant/artifacts/comment_answer.py). New tables only: a previous version reads everything as before,
    its canvas documents untouched."""
    connection.execute("CREATE TABLE IF NOT EXISTS canvas_artifacts (document_id TEXT PRIMARY KEY, "
                       "artifact_id TEXT NOT NULL, canvas_version INTEGER NOT NULL, migrated_at TEXT NOT NULL, "
                       "updated_at TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS artifact_comment_answers (comment_id TEXT PRIMARY KEY, "
                       "artifact_id TEXT NOT NULL, thread_id TEXT NOT NULL, version INTEGER, "
                       "problem TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_artifact_comment_answers ON artifact_comment_answers "
                       "(artifact_id, thread_id)")


def session_verified_at(connection: sqlite3.Connection) -> None:
    """Version 39 (SR26-06): sessions.verified_at, when the password was last entered again in the session (sensitive
    administration needs a sign-in or a check of the last 10 minutes; NULL = counted from the sign-in, created_at). A
    previous version ignores the column and writes its sessions without it."""
    add_columns(connection, {"sessions": [("verified_at", "TEXT")]})


def memory_origin(connection: sqlite3.Connection) -> None:
    """Version 40 (SR26-31): memories.origin, where a memory came from (user | model | document | imported | unknown;
    engine/memory/long_term_memory/helpers.py ORIGINS), and the same column in memory_versions (NULL in the versions
    of before). Person tables, touched by name (beside the memories). The memories of before are "unknown", never
    guessed. A previous version reads the memories as before and ignores the column; the memories it writes are
    "unknown"."""
    add_columns(connection, {"memories": [("origin", "TEXT NOT NULL DEFAULT 'unknown'")],
                             "memory_versions": [("origin", "TEXT")]})


def memory_dates(connection: sqlite3.Connection) -> None:
    """Version 41 (EV-4, EV26-08): memories.as_of, the day the fact was last stated or confirmed, and
    memories.valid_until, the day the user said it holds until (engine/memory/memory_dating.py); the same two columns
    in memory_versions. NULL = unknown: the memories and versions of before are never dated by a guess. A previous
    version reads the memories as before and ignores the columns; the memories it writes have no date (unknown)."""
    add_columns(connection, {"memories": [("as_of", "TEXT"), ("valid_until", "TEXT")],
                             "memory_versions": [("as_of", "TEXT"), ("valid_until", "TEXT")]})


def schedule_revision(connection: sqlite3.Connection) -> None:
    """Version 42 (CRIT-7): scheduled_tasks.revision, raised by every change of the user (edit, pause, resume): a run
    that ends writes the schedule's next run and enabled flag only when the revision is still the one it started with
    (engine/assistant/scheduler/task_store.py). 0 for the tasks of before. A previous version ignores the column (its
    own runs and changes do not raise it, as before)."""
    add_columns(connection, {"scheduled_tasks": [("revision", "INTEGER NOT NULL DEFAULT 0")]})


MORE_STEPS = (
    Step(35, "projects.never_leaves: the \"never leaves this computer\" switch (PC-2.1)", project_never_leaves),
    Step(36, "account_quotas: the administrator's daily limits of an account or a group (PC-4.4)", account_quotas),
    Step(37, "agent_projects, agent_project_tasks, agent_project_decisions: projects run by agents (PC-7.1)",
         agent_projects),
    Step(38, "canvas_artifacts + artifact_comment_answers: canvas documents copied into artifacts, comment answers",
         artifact_bridges),
    Step(39, "sessions.verified_at: the last time the password was entered again in a session (SR26-06)",
         session_verified_at),
    Step(40, "memories.origin + memory_versions.origin: where each memory came from (SR26-31)", memory_origin),
    Step(41, "memories / memory_versions .as_of + .valid_until: when a fact was stated and until when it holds (EV-4)",
         memory_dates),
    Step(42, "scheduled_tasks.revision: the user's last change of a schedule wins over a run ending (CRIT-7)",
         schedule_revision),
)

__all__ = ["MORE_STEPS", "account_quotas", "agent_projects", "artifact_bridges", "memory_dates", "memory_origin",
           "project_never_leaves", "schedule_revision", "session_verified_at"]
