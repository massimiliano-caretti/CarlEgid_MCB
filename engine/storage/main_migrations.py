"""
The numbered migration steps of the main database (engine/storage/database.py; the mechanism: migrations.py).

  1 baseline   the open-time checks the database had before numbered steps (AR-16): the columns added after the
               first version, memory names unique per user (the old global UNIQUE dropped by a table rebuild), the
               indexes on the added columns, the legacy Italian values converted once (meta rows, kept so a database
               that an older engine had already converted is never converted twice)

A new schema change is a NEW step appended to MAIN_STEPS (idempotent, its own transaction), never an edit of step 1;
record the new fingerprint in tests/support/store_schema_versions.json. Every step runs again on a new person file
(Database._apply_migrations, its version in that file's own user_version), so a step must be idempotent for the
framework's tables and touch a person's tables by name only. The message full-text index is not a step: it depends on
the SQLite build (FTS5), so Database checks it at every open (_ensure_message_fts).
"""

from __future__ import annotations

import re
import sqlite3

from engine.storage.main_migrations_more import MORE_STEPS
from engine.storage.migrations import Step, add_columns

# Values that earlier versions stored in Italian and the English values that replaced them:
# {(table, column): {legacy value: current value}}. Step 1 converts the old rows once per column.
LEGACY_VALUES = {
    ("audit_log", "outcome"): {"eseguito": "ok", "errore": "error", "negato": "denied"},
    ("conversations", "profile"): {"bilanciato": "balanced", "preciso": "precise", "creativo": "creative",
                                   "conciso": "concise", "sviluppatore": "developer"},
}
LEGACY_VALUES_MIGRATED_KEY = "legacy_values_migrated:{table}.{column}"    # meta row written when a column is converted

# Indexes for the frequent lookups, created by step 1 (some use columns added by the migrations)
PERFORMANCE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_files_path ON files(path)",
    "CREATE INDEX IF NOT EXISTS idx_files_conversation ON files(conversation_id)",
    "CREATE INDEX IF NOT EXISTS idx_messages_variant_group ON messages(variant_group)",
    "CREATE INDEX IF NOT EXISTS idx_messages_role ON messages(role, hidden, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_audit_conversation ON audit_log(conversation_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read)",
    "CREATE INDEX IF NOT EXISTS idx_scheduled_due ON scheduled_tasks(enabled, next_run_at)",
    "CREATE INDEX IF NOT EXISTS idx_skills_user ON skills(user_id)",
)

# The columns introduced after the first version (version 1 of the schema)
ADDED_COLUMNS = {
    "conversations": [("profile", "TEXT"), ("user_id", "TEXT"), ("project_id", "TEXT"),
                      ("temporary", "INTEGER NOT NULL DEFAULT 0"),
                      ("code_folder", "TEXT"),                    # open code folder (open_project)
                      ("plan_mode", "INTEGER NOT NULL DEFAULT 0"),  # "Plan first" switch of the chat
                      ("persona", "TEXT"),                        # voice personality of the chat
                      ("hints_mode", "INTEGER NOT NULL DEFAULT 0"),  # "Explain my choices" switch (hints.py)
                      ("knowledge_collection", "TEXT"),           # document collection the chat searches (NULL = all)
                      ("documents_only", "INTEGER NOT NULL DEFAULT 0"),  # "Documents only" switch (documents_only.py)
                      ("extra_folders", "TEXT"),                  # /add-dir folders (JSON list, coding/added_folders.py)
                      ("speech_override", "TEXT")],               # "speak slower / shorter" (JSON, speech/speech_override.py)
    "messages": [("tool_ok", "INTEGER"), ("feedback", "TEXT"), ("feedback_comment", "TEXT"),
                 ("hidden", "INTEGER NOT NULL DEFAULT 0"), ("variant_group", "TEXT"), ("variant_index", "INTEGER"),
                 ("stats", "TEXT")],                       # JSON: thinking/answer statistics (agents/activity.py)
    # why / scope / review date / confirmed (P24): older memories stay confirmed (DEFAULT 1) with no review date
    "memories": [("user_id", "TEXT"), ("why", "TEXT"), ("scope", "TEXT NOT NULL DEFAULT 'user'"),
                 ("review_at", "TEXT"), ("confirmed", "INTEGER NOT NULL DEFAULT 1")],
    "users": [("role", "TEXT NOT NULL DEFAULT 'user'"),            # 'admin' = owner, 'user' = network user
              ("totp_secret", "TEXT"), ("totp_enabled", "INTEGER NOT NULL DEFAULT 0")],   # two-step sign-in
    "sessions": [("user_agent", "TEXT"), ("address", "TEXT")],     # shown in the list of signed-in devices
    "projects": [("folder", "TEXT"),                               # code folder of the project
                 ("shared_assistant", "INTEGER NOT NULL DEFAULT 0"),    # shared project memory on/off
                 ("hooks", "TEXT"),                                # project hooks (JSON, project_hooks.py)
                 ("verification_level", "TEXT"),                   # coding verification override (review/levels.py)
                 ("tool_preset", "TEXT"),                          # permission preset (agents/toolbox.py)
                 ("toolbox", "TEXT")],                             # allowed / forbidden tool groups (JSON)
    "project_members": [("role", "TEXT NOT NULL DEFAULT 'editor'")],      # editor | viewer (shared project memory)
    "scheduled_tasks": [("state", "TEXT"),                         # what an event trigger has already seen (JSON)
                        ("skill_id", "TEXT"),                      # automation: skill the task runs
                        ("automation", "TEXT")],                   # automation: parameters and delivery (JSON)
    # i18n source template and parameters (JSON) of a msg() title/body: translated when shown (NULL = plain text)
    "notifications": [("title_key", "TEXT"), ("title_params", "TEXT"), ("body_key", "TEXT"), ("body_params", "TEXT")],
    # 1 = subscribed by a user connected from the network: the endpoint is re-checked at every send (DNS rebinding)
    "push_subscriptions": [("restricted", "INTEGER NOT NULL DEFAULT 0")],
    # Shared-link options: NULL expiry = permanent (the links created before keep working as they were)
    "shared_links": [("expires_at", "TEXT"), ("exclude_attachments", "INTEGER NOT NULL DEFAULT 0"),
                     ("exclude_sources", "INTEGER NOT NULL DEFAULT 0"), ("views", "INTEGER NOT NULL DEFAULT 0"),
                     ("last_viewed_at", "TEXT")],
    # "/compact" (memory/short_term_memory.py): the window of the next turns starts at this message (NULL = never)
    "conversation_summaries": [("compacted_seq", "INTEGER")],
}


def memory_names_per_user(connection: sqlite3.Connection) -> None:
    """
    Memory names are unique PER USER (two users may both have "favourite-colour"). Databases created before had a
    global UNIQUE constraint on the column: the table is rebuilt once without it (same rowids, so the full-text index
    stays valid), then the per-user unique index is created. Runs inside the step's transaction.
    """
    from engine.storage.database import SCHEMA

    unique_constraint = any(row[3] == "u" for row in connection.execute("PRAGMA index_list(memories)"))
    if unique_constraint:
        from engine.storage.person_split import table_sql as sql_of
        table_sql = sql_of(connection, "memories")             # the framework's file or the person's
        rebuilt_sql, replaced = re.subn(r"(\bname\s+TEXT)\s+UNIQUE(\s+NOT\s+NULL)", r"\1\2", table_sql, count=1,
                                        flags=re.IGNORECASE)
        rebuilt_sql = re.sub(r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?[\"'`]?memories[\"'`]?",
                             "CREATE TABLE memories_rebuilt", rebuilt_sql, count=1, flags=re.IGNORECASE)
        if replaced and rebuilt_sql.startswith("CREATE TABLE memories_rebuilt"):
            columns = ", ".join(row[1] for row in connection.execute("PRAGMA table_info(memories)"))
            connection.execute(rebuilt_sql)
            connection.execute(f"INSERT INTO memories_rebuilt (rowid, {columns}) SELECT rowid, {columns} FROM memories")
            connection.execute("DROP TABLE memories")           # also drops its triggers
            connection.execute("ALTER TABLE memories_rebuilt RENAME TO memories")
            for trigger in re.findall(r"CREATE TRIGGER IF NOT EXISTS memories_\w+.*?\bEND;", SCHEMA, re.DOTALL):
                connection.execute(trigger)
            connection.execute("CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id)")
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_user_name ON memories(ifnull(user_id, ''), name)")


def convert_legacy_values(connection: sqlite3.Connection) -> None:
    """
    One-time data migration: rows written in Italian by earlier versions (audit outcomes, ids of the built-in
    behaviour profiles) get the current English values. The meta table remembers the converted columns.
    """
    for (table, column), values in LEGACY_VALUES.items():
        done_key = LEGACY_VALUES_MIGRATED_KEY.format(table=table, column=column)
        if connection.execute("SELECT 1 FROM meta WHERE key = ?", (done_key,)).fetchone():
            continue
        for legacy, current in values.items():
            connection.execute(f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (current, legacy))
        connection.execute("INSERT INTO meta (key, value) VALUES (?, '1')", (done_key,))


def baseline(connection: sqlite3.Connection) -> None:
    """Version 1: the checks every open ran before AR-16 (see the module docstring)."""
    add_columns(connection, ADDED_COLUMNS)
    # Indexes on the added columns (created after the migration, when the columns exist)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, updated_at)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id)")
    memory_names_per_user(connection)
    for index_sql in PERFORMANCE_INDEXES:
        connection.execute(index_sql)
    convert_legacy_values(connection)


def chat_toolbox(connection: sqlite3.Connection) -> None:
    """Version 2 (I217 M4): the chat's own toolbox, JSON {"allow": [groups], "deny": [groups]} (NULL = none)."""
    add_columns(connection, {"conversations": [("toolbox", "TEXT")]})


def investigations(connection: sqlite3.Connection) -> None:
    """Version 3: the investigation notebooks, one per chat (engine/memory/investigations.py)."""
    connection.execute("CREATE TABLE IF NOT EXISTS investigations (conversation_id TEXT PRIMARY KEY REFERENCES "
                       "conversations(id) ON DELETE CASCADE, notebook TEXT NOT NULL, suggested INTEGER NOT NULL "
                       "DEFAULT 0, updated_at TEXT NOT NULL)")


def user_gender(connection: sqlite3.Connection) -> None:
    """Version 4 (the owner, 2026-11-06): the user's gender, masculine / feminine / neutral chosen at sign-up ("" for
    the accounts of before): the colour of his circle."""
    add_columns(connection, {"users": [("gender", "TEXT NOT NULL DEFAULT ''")]})


def permission_mode(connection: sqlite3.Connection) -> None:
    """Version 5: the chat's permission mode under plan (engine/security/permissions/permission_modes.py): ask |
    accept_edits; the chats of before are ask."""
    add_columns(connection, {"conversations": [("permission_mode", "TEXT NOT NULL DEFAULT 'ask'")]})


def results_inbox(connection: sqlite3.Connection) -> None:
    """Version 6: the results inbox (engine/assistant/scheduler/inbox.py): one row per unattended run (scheduled,
    triggered, woken by a background task) and per forge draft, read / unread, with the link to its chat."""
    connection.execute("CREATE TABLE IF NOT EXISTS inbox_items (id TEXT PRIMARY KEY, user_id TEXT, title TEXT NOT NULL, "
                       "title_key TEXT, title_params TEXT, source TEXT NOT NULL, status TEXT NOT NULL, "
                       "conversation_id TEXT, task_id TEXT, detail TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT "
                       "'', payload TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, read INTEGER NOT NULL "
                       "DEFAULT 0)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_inbox_items_user ON inbox_items(user_id, read, created_at)")


def fast_mode(connection: sqlite3.Connection) -> None:
    """Version 7: the chat's fast mode on the same model (engine/agents/strategy/fast_mode.py); off for the chats of
    before."""
    add_columns(connection, {"conversations": [("fast_mode", "INTEGER NOT NULL DEFAULT 0")]})


def remote_workspace(connection: sqlite3.Connection) -> None:
    """Version 8: the chat's remote SSH workspace (engine/coding/remote/binding.py), JSON {url, bound_at} (NULL =
    the chat works on this computer)."""
    add_columns(connection, {"conversations": [("remote_workspace", "TEXT")]})


def participants(connection: sqlite3.Connection) -> None:
    """Version 9: the participants of a group chat (retired: the column stays, read by nothing), a JSON list of
    profile ids (NULL = an ordinary chat)."""
    add_columns(connection, {"conversations": [("participants", "TEXT")]})


def conversation_imports(connection: sqlite3.Connection) -> None:
    """Version 10: the chats imported from another assistant's history (engine/storage/conversation_import.py), one row
    per (source, original session id): a second import of the same session is skipped; the row goes with the chat."""
    connection.execute("CREATE TABLE IF NOT EXISTS conversation_imports (source TEXT NOT NULL, original_id TEXT NOT "
                       "NULL, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, "
                       "imported_at TEXT NOT NULL, PRIMARY KEY (source, original_id))")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_conversation_imports_conversation ON "
                       "conversation_imports(conversation_id)")


def audit_decided_by(connection: sqlite3.Connection) -> None:
    """Version 11: who settled each logged action (S2, engine/maintenance/audit_log.py): the rule with its source, a
    script's callback, the user's dialog or a grant (NULL = the rows written before, or a call nothing had to settle)."""
    add_columns(connection, {"audit_log": [("decided_by", "TEXT")]})


def hook_chat_decisions(connection: sqlite3.Connection) -> None:
    """Version 12: a project hook set allowed or denied for one chat, kept across restarts (engine/coding/workspace/
    project_hooks.py HookApprovals; they were in memory only)."""
    connection.execute("CREATE TABLE IF NOT EXISTS project_hook_chat_decisions (conversation_id TEXT NOT NULL, "
                       "signature TEXT NOT NULL, decision TEXT NOT NULL, decided_at REAL NOT NULL, "
                       "PRIMARY KEY (conversation_id, signature))")


def memory_versions(connection: sqlite3.Connection) -> None:
    """Version 13 (P32): the history of the long-term memories, one row per change with who / what made it
    (engine/memory/long_term_memory/history.py). A person table: with a person file attached it is made there,
    beside the memories (person_split.SplitConnection); older memories get their first row at their next change."""
    from engine.storage.schema import MEMORY_VERSIONS_SQL

    for statement in (part.strip() for part in MEMORY_VERSIONS_SQL.split(";")):
        if statement:
            connection.execute(statement)


ARTIFACTS_SQL = """
CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, user_id TEXT, title TEXT NOT NULL, description TEXT NOT NULL
    DEFAULT '', icon TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'page', visibility TEXT NOT NULL DEFAULT
    'private', share_token TEXT, current_version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT
    NOT NULL, conversation_id TEXT, capabilities TEXT);
CREATE INDEX IF NOT EXISTS idx_artifacts_user ON artifacts(user_id, updated_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_artifacts_share_token ON artifacts(share_token) WHERE share_token IS NOT NULL;
CREATE TABLE IF NOT EXISTS artifact_versions (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, created_at TEXT NOT NULL, author TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', manifest
    TEXT NOT NULL, PRIMARY KEY (artifact_id, version));
CREATE TABLE IF NOT EXISTS artifact_pins (user_id TEXT NOT NULL DEFAULT '', artifact_id TEXT NOT NULL REFERENCES
    artifacts(id) ON DELETE CASCADE, pinned_at TEXT NOT NULL, PRIMARY KEY (user_id, artifact_id));
CREATE TABLE IF NOT EXISTS artifact_assets (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON
    DELETE CASCADE, user_id TEXT, name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_artifact_assets_artifact ON artifact_assets(artifact_id)
"""


def artifacts(connection: sqlite3.Connection) -> None:
    """Version 14 (docs/ARTIFACTS.md §1): the artifacts of the accounts (framework tables, not a person's), their
    immutable versions (a manifest of content-addressed files under <data_dir>/artifacts/<id>/blobs), the per-user pins
    and the asset store (engine/assistant/artifacts/store.py)."""
    for statement in (part.strip() for part in ARTIFACTS_SQL.split(";")):
        if statement:
            connection.execute(statement)


# The runtime capabilities of an artifact (docs/ARTIFACTS.md §4, engine/assistant/artifacts/runtime): framework
# tables (an artifact belongs to an account, not to a person), keyed by the artifact's id
ARTIFACT_RUNTIME_SQL = (
    # storage: one value per viewer and key ("viewer" = the user's id, "local" for the owner at this computer)
    "CREATE TABLE IF NOT EXISTS artifact_kv (artifact_id TEXT NOT NULL, viewer TEXT NOT NULL, key TEXT NOT NULL, "
    "value TEXT NOT NULL, size INTEGER NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (artifact_id, viewer, key))",
    # db: the shared documents, a JSON object each, with a version for the conditional writes
    "CREATE TABLE IF NOT EXISTS artifact_db (artifact_id TEXT NOT NULL, collection TEXT NOT NULL, doc_id TEXT NOT "
    "NULL, data TEXT NOT NULL, size INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, "
    "updated_at TEXT NOT NULL, updated_by TEXT, PRIMARY KEY (artifact_id, collection, doc_id))",
    # comments: a thread is its first comment (thread_id = its own id) and the replies under it
    "CREATE TABLE IF NOT EXISTS artifact_comments (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, thread_id TEXT NOT "
    "NULL, author_id TEXT, author_name TEXT NOT NULL, author_kind TEXT NOT NULL, body TEXT NOT NULL, anchor TEXT, "
    "to_assistant INTEGER NOT NULL DEFAULT 0, resolved INTEGER NOT NULL DEFAULT 0, resolved_by TEXT, created_at TEXT "
    "NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_artifact_comments_artifact ON artifact_comments(artifact_id, thread_id, created_at)",
    # the owner's decision on a capability that needs it (ask): allowed 1 / 0, no row = not asked yet
    "CREATE TABLE IF NOT EXISTS artifact_permissions (artifact_id TEXT NOT NULL, capability TEXT NOT NULL, allowed "
    "INTEGER NOT NULL, decided_by TEXT, decided_at TEXT NOT NULL, PRIMARY KEY (artifact_id, capability))",
)


def artifact_runtime(connection: sqlite3.Connection) -> None:
    """Version 15: the runtime capabilities of the artifacts: per-viewer storage, the shared database, the comments
    and the owner's permissions."""
    for statement in ARTIFACT_RUNTIME_SQL:
        connection.execute(statement)


# The artifacts other accounts shared with a user, recorded when he opens one by its link (engine/assistant/artifacts/
# seen.py): the token he opened it with, so a rotated link or a private artifact drops out of "Shared with you"
ARTIFACT_SEEN_SQL = (
    "CREATE TABLE IF NOT EXISTS artifact_seen (user_id TEXT NOT NULL, artifact_id TEXT NOT NULL, share_token TEXT NOT "
    "NULL, seen_at TEXT NOT NULL, PRIMARY KEY (user_id, artifact_id))",
    "CREATE INDEX IF NOT EXISTS idx_artifact_seen_artifact ON artifact_seen(artifact_id)",
)


def artifact_seen(connection: sqlite3.Connection) -> None:
    """Version 16: the artifacts shared with a user that he opened by their link ("Shared with you")."""
    for statement in ARTIFACT_SEEN_SQL:
        connection.execute(statement)


# Sharing and collaboration (docs/ARTIFACTS.md §1, §7): accounts an artifact is shared with and their role, the version
# a share link shows (NULL = always the latest), embedding the share link in other sites (off by default), a folder
# per artifact, and who published each version
ARTIFACT_MEMBERS_SQL = (
    "CREATE TABLE IF NOT EXISTS artifact_members (artifact_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT "
    "NULL, added_by TEXT, added_at TEXT NOT NULL, PRIMARY KEY (artifact_id, user_id))",
    "CREATE INDEX IF NOT EXISTS idx_artifact_members_user ON artifact_members(user_id)",
)


def artifact_collaboration(connection: sqlite3.Connection) -> None:
    """Version 17: artifacts shared with given accounts (viewer / commenter / editor), a share link fixed to one
    version, embedding (off), folders, the account that published a version."""
    for statement in ARTIFACT_MEMBERS_SQL:
        connection.execute(statement)
    add_columns(connection, {
        "artifacts": [("folder", "TEXT NOT NULL DEFAULT ''"), ("shared_version", "INTEGER"),
                      ("embed", "INTEGER NOT NULL DEFAULT 0"), ("embed_origins", "TEXT")],
        "artifact_versions": [("author_id", "TEXT")],
    })


# Each artifact's own chat per account (docs/ARTIFACTS.md §7 "The chat inside an artifact", engine/assistant/artifacts/
# chats.py): the conversation the artifact's chat pane continues, kept so its history reopens with the artifact
ARTIFACT_CHATS_SQL = (
    "CREATE TABLE IF NOT EXISTS artifact_chats (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE, "
    "user_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL, created_at TEXT NOT NULL, "
    "PRIMARY KEY (artifact_id, user_id))",
    "CREATE INDEX IF NOT EXISTS idx_artifact_chats_conversation ON artifact_chats(conversation_id)",
)


def artifact_chats(connection: sqlite3.Connection) -> None:
    """Version 18: the chat of each artifact per account (its chat pane's conversation)."""
    for statement in ARTIFACT_CHATS_SQL:
        connection.execute(statement)


# The capabilities a viewer always allows an artifact's page (Settings > Artifacts, engine/assistant/artifacts/runtime/
# grants.py), and embedding only for named sites (the owner, 2026-11-16): an embed without sites is switched off
ARTIFACT_GRANTS_SQL = (
    "CREATE TABLE IF NOT EXISTS artifact_grants (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE, "
    "user_id TEXT NOT NULL DEFAULT '', capability TEXT NOT NULL, granted_at TEXT NOT NULL, "
    "PRIMARY KEY (artifact_id, user_id, capability))",
    "CREATE INDEX IF NOT EXISTS idx_artifact_grants_user ON artifact_grants(user_id)",
    "UPDATE artifacts SET embed = 0 WHERE embed != 0 AND (embed_origins IS NULL OR embed_origins IN ('', '[]'))",
)


def artifact_grants(connection: sqlite3.Connection) -> None:
    """Version 19: the always-allowed capabilities per artifact and account; embedding without named sites off."""
    for statement in ARTIFACT_GRANTS_SQL:
        connection.execute(statement)


def conversation_imports_with_chats(connection: sqlite3.Connection) -> None:
    """Version 20: conversation_imports is a person table (person_split.PERSON_TABLES): its foreign key names the
    conversations, which a split database keeps in the person file, so step 10 had made it in the framework's file
    where every insert failed (no such table main.conversations). With the person file attached it is made there
    and the rows of the framework's table (none can exist, kept anyway) go with it; one file: nothing to move."""
    from engine.storage import person_split

    if not person_split.attached(connection):
        return
    misplaced = connection.execute("SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND "
                                   "name = 'conversation_imports'").fetchone()
    conversation_imports(connection)                      # in the person file now (SplitConnection)
    if misplaced:
        connection.execute("INSERT OR IGNORE INTO person.conversation_imports (source, original_id, conversation_id, "
                           "imported_at) SELECT source, original_id, conversation_id, imported_at FROM "
                           "main.conversation_imports WHERE conversation_id IN (SELECT id FROM person.conversations)")
        connection.execute("DROP TABLE main.conversation_imports")


# Which chat space held a chat (the chat spaces, retired: the table stays, nothing writes it any more)
CHAT_SPACES_SQL = (
    "CREATE TABLE IF NOT EXISTS chat_spaces (conversation_id TEXT PRIMARY KEY, space TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_chat_spaces_space ON chat_spaces(space)",
)


def chat_spaces(connection: sqlite3.Connection) -> None:
    """Version 21: the registry of the chat spaces, one row per chat kept outside the default space."""
    for statement in CHAT_SPACES_SQL:
        connection.execute(statement)


def workflow_examples_with_chats(connection: sqlite3.Connection) -> None:
    """Version 22: workflow_examples (engine/agents/tool_choice/workflow_examples.py, made by its store on first use)
    is a person table too: its foreign key names the conversations, so made in the framework's file every insert
    failed like conversation_imports' (step 20). With the person file attached a misplaced table is made again there
    from its own statements (the table and its indexes) and its rows go with it; one file or none made yet: nothing."""
    from engine.storage import person_split

    if not person_split.attached(connection):
        return
    found = connection.execute("SELECT type, sql FROM main.sqlite_master WHERE tbl_name = 'workflow_examples' AND "
                               "sql IS NOT NULL ORDER BY type = 'index'").fetchall()
    if not any(row[0] == "table" for row in found):
        return
    if not connection.execute("SELECT 1 FROM person.sqlite_master WHERE name = 'workflow_examples'").fetchone():
        for _, sql in found:
            connection.execute(sql)                          # SplitConnection: in the person file (PERSON_TABLES)
    connection.execute("INSERT OR IGNORE INTO person.workflow_examples SELECT * FROM main.workflow_examples WHERE "
                       "conversation_id IS NULL OR conversation_id IN (SELECT id FROM person.conversations)")
    connection.execute("DROP TABLE main.workflow_examples")


SKILL_VERSIONS_SQL = (
    "CREATE TABLE IF NOT EXISTS skill_versions (id TEXT PRIMARY KEY, skill_key TEXT NOT NULL, user_id TEXT, kind TEXT "
    "NOT NULL, path TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, description TEXT NOT NULL, when_to_use TEXT NOT NULL "
    "DEFAULT '', body TEXT NOT NULL, language TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', reason TEXT NOT "
    "NULL, actor TEXT NOT NULL DEFAULT '', replaced_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_skill_versions_key ON skill_versions(skill_key, replaced_at)",
)


def skill_editing(connection: sqlite3.Connection) -> None:
    """Version 23 (UNS-15, the skills editor): skills.when_to_use, the trigger an owner or user writes for a learned
    skill (matched with its name and description; "" for the skills of before), and skill_versions, every state a
    save or a restore replaced (a learned skill's fields, a SKILL.md file's whole text), so no edit is ever lost."""
    add_columns(connection, {"skills": [("when_to_use", "TEXT NOT NULL DEFAULT ''")]})
    for statement in SKILL_VERSIONS_SQL:
        connection.execute(statement)


def gallery_index(connection: sqlite3.Connection) -> None:
    """Version 24 (UNS-12, the Gallery): files(kind, created_at, id), so a page of the newest files of a kind walks the
    index and stops after the page instead of sorting every file (40,000 files: 25-40 ms -> under 1 ms a page)."""
    connection.execute("CREATE INDEX IF NOT EXISTS idx_files_kind_created ON files(kind, created_at, id)")


def usage_index(connection: sqlite3.Connection) -> None:
    """Version 28 (FEAT-21, the usage dashboard): turn_stats(started_at, user_id, model), so the owner's all-accounts
    figures of a period read the index instead of every turn (a year of 50,000 turns: the 7 days 13.7 -> 6.9 ms, the
    30 days 24 -> 16 ms; the whole year is a full read either way)."""
    connection.execute("CREATE INDEX IF NOT EXISTS idx_turn_stats_started ON turn_stats(started_at, user_id, model)")


GROUP_SQL = (
    "CREATE TABLE IF NOT EXISTS user_groups (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, "
    "created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS user_group_members (group_id TEXT NOT NULL, user_id TEXT NOT NULL, "
    "PRIMARY KEY (group_id, user_id))",
    "CREATE INDEX IF NOT EXISTS idx_user_group_members_user ON user_group_members(user_id)",
    "CREATE TABLE IF NOT EXISTS user_group_grants (group_id TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, "
    "PRIMARY KEY (group_id, kind, value))",
)


def user_groups(connection: sqlite3.Connection) -> None:
    """Version 29 (FEAT-19): user_groups, user_group_members and user_group_grants, the owner's groups of accounts and
    what each may use (engine/security/auth/user_groups.py). New tables only: with no group nothing is limited."""
    for statement in GROUP_SQL:
        connection.execute(statement)


def team_channels(connection: sqlite3.Connection) -> None:
    """Version 31 (FEAT-18): the shared team channels, their members and their messages (engine/assistant/
    team_channels.py). New tables only; a message's thread is its parent_id (the thread's first message)."""
    connection.execute("CREATE TABLE IF NOT EXISTS team_channels (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                       "created_by TEXT, created_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0)")
    connection.execute("CREATE TABLE IF NOT EXISTS team_channel_members (channel_id TEXT NOT NULL, user_id TEXT NOT NULL, "
                       "PRIMARY KEY (channel_id, user_id))")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_team_channel_members_user ON team_channel_members(user_id)")
    connection.execute("CREATE TABLE IF NOT EXISTS team_channel_messages (id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, "
                       "parent_id TEXT, user_id TEXT, assistant INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, "
                       "model TEXT, created_at TEXT NOT NULL)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_team_channel_messages_channel ON team_channel_messages("
                       "channel_id, parent_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_team_channel_messages_parent ON team_channel_messages(parent_id)")


def team_channel_files(connection: sqlite3.Connection) -> None:
    """Version 34 (FEAT-18): team_channel_files, the files attached to a team channel's messages (engine/assistant/
    team_channels.py; the files themselves in <data>/team_channels/<channel id>/). A new table only: a previous
    version reads its channels as before, without the files."""
    connection.execute("CREATE TABLE IF NOT EXISTS team_channel_files (id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, "
                       "message_id TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL, mime TEXT, kind TEXT, "
                       "size INTEGER NOT NULL, created_at TEXT NOT NULL)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_team_channel_files_message ON team_channel_files(message_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_team_channel_files_channel ON team_channel_files(channel_id)")


def agent_run_stats(connection: sqlite3.Connection) -> None:
    """Version 33 (MCP plan block D): agent_run_stats, one row per delegated run (engine/maintenance/usage_stats.py
    record_agent_run): the sub-agents' telemetry. A new table only."""
    connection.execute("CREATE TABLE IF NOT EXISTS agent_run_stats (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "started_at TEXT NOT NULL, user_id TEXT, agent TEXT NOT NULL, kind TEXT NOT NULL, model TEXT, "
                       "status TEXT NOT NULL, complete INTEGER NOT NULL, accepted INTEGER, steps INTEGER NOT NULL, "
                       "seconds REAL NOT NULL, tool_calls INTEGER NOT NULL, failed_calls INTEGER NOT NULL, "
                       "prompt_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, files INTEGER NOT NULL)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_agent_run_stats_started ON agent_run_stats(started_at, user_id)")


def scim_provisioning(connection: sqlite3.Connection) -> None:
    """Version 32 (FEAT-20 SCIM): users.disabled (an account the identity provider deactivated: no sign-in) and
    scim_links (the provider's externalId and e-mail of a user or a group, engine/security/auth/scim.py)."""
    add_columns(connection, {"users": [("disabled", "INTEGER NOT NULL DEFAULT 0")]})
    connection.execute("CREATE TABLE IF NOT EXISTS scim_links (kind TEXT NOT NULL, id TEXT NOT NULL, external_id TEXT, "
                       "email TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (kind, id))")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_scim_links_external ON scim_links(kind, external_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_scim_links_email ON scim_links(kind, email)")


def oidc_identities(connection: sqlite3.Connection) -> None:
    """Version 30 (FEAT-20): oidc_identities, the identity provider's subjects linked to CarlEgid accounts
    (engine/security/auth/oidc.py). A new table only."""
    connection.execute("CREATE TABLE IF NOT EXISTS oidc_identities (issuer TEXT NOT NULL, subject TEXT NOT NULL, "
                       "user_id TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (issuer, subject))")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_oidc_identities_user ON oidc_identities(user_id)")


def chat_order(connection: sqlite3.Connection) -> None:
    """Version 25 (UNS-19): conversations.sort_order, the place a user gave a pinned chat by dragging it in the
    sidebar (0 the top). NULL for every chat of before, and a NULL keeps today's order exactly: pinned on top, the most
    recent first (engine/storage/conversation_store/chat_order.py)."""
    add_columns(connection, {"conversations": [("sort_order", "REAL")]})


INVITE_SQL = (
    # the owner's invite codes (engine/security/auth/invites.py): only the code's sha256 is kept, never a role
    "CREATE TABLE IF NOT EXISTS invite_codes (id TEXT PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, hint TEXT NOT NULL, "
    "note TEXT NOT NULL DEFAULT '', max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0, expires_at TEXT NOT "
    "NULL, created_by TEXT, created_at TEXT NOT NULL, revoked_at TEXT)",
    "CREATE TABLE IF NOT EXISTS invite_uses (invite_id TEXT NOT NULL, user_id TEXT NOT NULL, used_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_invite_uses_invite ON invite_uses(invite_id)",
)


def invite_codes(connection: sqlite3.Connection) -> None:
    """Version 26 (UNS-22): invite_codes, the owner's codes for new network accounts (hashed, with uses, expiry and
    revocation), and invite_uses, which account joined with which code. New tables only: nothing of before changes."""
    for statement in INVITE_SQL:
        connection.execute(statement)


def chat_sides(connection: sqlite3.Connection) -> None:
    """Version 27 (CHS-1): chat_sides, the side each chat was made on (the chat spaces, retired). A new table only."""
    for statement in (
        "CREATE TABLE IF NOT EXISTS chat_sides (conversation_id TEXT PRIMARY KEY, side TEXT NOT NULL, "
        "origin TEXT NOT NULL, recorded_at TEXT NOT NULL)",
        "CREATE TRIGGER IF NOT EXISTS chat_sides_fixed BEFORE UPDATE ON chat_sides "
        "BEGIN SELECT RAISE(ABORT, 'a chat keeps the side it was made on'); END",
    ):
        connection.execute(statement)


MAIN_STEPS = (
    Step(1, "baseline: added columns, per-user memory names, indexes, legacy values", baseline),
    Step(2, "conversations.toolbox: per-chat tool groups (I217 M4)", chat_toolbox),
    Step(3, "investigations: the per-chat investigation notebooks", investigations),
    Step(4, "users.gender: the user's gender, the colour of his circle (2026-11-06)", user_gender),
    Step(5, "conversations.permission_mode: the chat's ask / accept_edits mode", permission_mode),
    Step(6, "inbox_items: the results inbox of the unattended runs", results_inbox),
    Step(7, "conversations.fast_mode: the chat's fast mode on the same model", fast_mode),
    Step(8, "conversations.remote_workspace: the chat's ssh:// folder", remote_workspace),
    Step(9, "conversations.participants: the participants of a group chat", participants),
    Step(10, "conversation_imports: the chats imported from Claude Code / Cursor", conversation_imports),
    Step(11, "audit_log.decided_by: who settled each logged action (S2)", audit_decided_by),
    Step(12, "project_hook_chat_decisions: a chat's hook decisions kept across restarts", hook_chat_decisions),
    Step(13, "memory_versions: the history of each long-term memory, who / what changed it (P32)", memory_versions),
    Step(14, "artifacts: the accounts' artifacts, their versions, pins and assets (docs/ARTIFACTS.md)", artifacts),
    Step(15, "artifact_kv / artifact_db / artifact_comments / artifact_permissions: the artifacts' runtime",
         artifact_runtime),
    Step(16, "artifact_seen: the artifacts shared with a user that he opened by their link", artifact_seen),
    Step(17, "artifact_members + folder / shared_version / embed: sharing with accounts, fixed-version links, folders",
         artifact_collaboration),
    Step(18, "artifact_chats: each artifact's own chat per account (the chat pane inside the artifact)",
         artifact_chats),
    Step(19, "artifact_grants + embed only for named sites: always-allowed capabilities, embedding without sites off",
         artifact_grants),
    Step(20, "conversation_imports in the person's file, beside the chats its foreign key names",
         conversation_imports_with_chats),
    Step(21, "chat_spaces: which chat space (a person's file, CarlEgid's) holds each chat", chat_spaces),
    Step(22, "workflow_examples in the person's file, beside the chats its foreign key names",
         workflow_examples_with_chats),
    Step(23, "skills.when_to_use + skill_versions: the skills editor's trigger and kept versions (UNS-15)",
         skill_editing),
    Step(24, "files(kind, created_at, id): the Gallery's newest files without a sort of every file (UNS-12)",
         gallery_index),
    Step(25, "conversations.sort_order: the place the user dragged a pinned chat to (UNS-19)", chat_order),
    Step(26, "invite_codes + invite_uses: the owner's invite codes for new accounts (UNS-22)", invite_codes),
    Step(27, "chat_sides: the side each chat belongs to, CarlEgid.SYSTEM or one person, fixed at creation (CHS-1)",
         chat_sides),
    Step(28, "turn_stats(started_at, user_id, model): the usage dashboard's all-accounts figures (FEAT-21)",
         usage_index),
    Step(29, "user_groups + members + grants: the owner's groups of accounts and what they may use (FEAT-19)",
         user_groups),
    Step(30, "oidc_identities: the identity provider's subjects linked to CarlEgid accounts (FEAT-20)",
         oidc_identities),
    Step(31, "team_channels + members + messages: the shared team channels with threads (FEAT-18)", team_channels),
    Step(32, "users.disabled + scim_links: SCIM provisioning by the identity provider (FEAT-20)", scim_provisioning),
    Step(33, "agent_run_stats: one row per delegated run, the sub-agents' telemetry (MCP plan block D)", agent_run_stats),
    Step(34, "team_channel_files: the files attached to the team channels' messages (FEAT-18)", team_channel_files),
) + MORE_STEPS
