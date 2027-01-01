-- Schema only (no rows) of a live file migrated through every step since 2026-10 (2026-11-24): the shape
-- the temporary-chat proof runs on besides a fresh one.
PRAGMA user_version = 22;
CREATE TABLE users (
    id            TEXT PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,              -- scrypt: sale$hash (esadecimali)
    instructions  TEXT,                       -- istruzioni permanenti personali (come CLAUDE.md)
    created_at    TEXT NOT NULL
, role TEXT NOT NULL DEFAULT 'user', totp_secret TEXT, totp_enabled INTEGER NOT NULL DEFAULT 0, gender TEXT NOT NULL DEFAULT '');
CREATE TABLE sessions (
    token_hash  TEXT PRIMARY KEY,             -- sha256 del token (il token in chiaro resta solo al browser)
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
, user_agent TEXT, address TEXT);
CREATE TABLE audit_log (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    user_id         TEXT,
    conversation_id TEXT,
    agent           TEXT,
    tool            TEXT NOT NULL,
    arguments       TEXT,
    outcome         TEXT NOT NULL,            -- eseguito | errore | negato
    summary         TEXT
, decided_by TEXT);
CREATE TABLE scheduled_tasks (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    title           TEXT NOT NULL,
    kind            TEXT NOT NULL,            -- reminder | agent_task
    prompt          TEXT NOT NULL DEFAULT '',
    schedule_type   TEXT NOT NULL,            -- once | interval | daily | weekly
    schedule        TEXT NOT NULL,            -- JSON
    next_run_at     TEXT,                     -- UTC ISO
    last_run_at     TEXT,
    last_status     TEXT,
    enabled         INTEGER NOT NULL DEFAULT 1,
    conversation_id TEXT,
    created_at      TEXT NOT NULL
, state TEXT, skill_id TEXT, automation TEXT);
CREATE TABLE notifications (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    title           TEXT NOT NULL,
    body            TEXT,
    conversation_id TEXT,
    created_at      TEXT NOT NULL,
    read            INTEGER NOT NULL DEFAULT 0
, title_key TEXT, title_params TEXT, body_key TEXT, body_params TEXT);
CREATE TABLE skills (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    name        TEXT UNIQUE NOT NULL,
    description TEXT NOT NULL,
    language    TEXT NOT NULL DEFAULT 'python',
    code        TEXT NOT NULL,
    file_path   TEXT NOT NULL,
    embedding   TEXT,
    use_count   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE knowledge_sources (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    path            TEXT NOT NULL,
    status          TEXT NOT NULL,
    file_count      INTEGER NOT NULL DEFAULT 0,
    chunk_count     INTEGER NOT NULL DEFAULT 0,
    last_indexed_at TEXT,
    created_at      TEXT NOT NULL
, notice TEXT, sync_enabled INTEGER NOT NULL DEFAULT 1, refresh_hours REAL, kind TEXT, remote TEXT);
CREATE TABLE knowledge_files (
    id          TEXT PRIMARY KEY,
    source_id   TEXT NOT NULL,
    path        TEXT NOT NULL,
    mtime       REAL NOT NULL,
    size        INTEGER NOT NULL,
    indexed_at  TEXT NOT NULL
, index_version INTEGER NOT NULL DEFAULT 1, ocr_status TEXT, title TEXT, content_hash TEXT, extractor TEXT, quality TEXT, author TEXT, doc_date TEXT);
CREATE TABLE knowledge_chunks (
    id          TEXT PRIMARY KEY,
    file_id     TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    text        TEXT NOT NULL,
    location    TEXT,
    embedding   BLOB
, header TEXT);
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE calendar_events (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    title       TEXT NOT NULL,
    start_at    TEXT NOT NULL,                -- ora locale ISO
    end_at      TEXT NOT NULL,
    location    TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE contacts (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    name        TEXT NOT NULL,
    email       TEXT,
    phone       TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE projects (
    id                  TEXT PRIMARY KEY,
    user_id             TEXT,
    name                TEXT NOT NULL,
    instructions        TEXT NOT NULL DEFAULT '',
    knowledge_source_id TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
, folder TEXT, shared_assistant INTEGER NOT NULL DEFAULT 0, hooks TEXT, verification_level TEXT, tool_preset TEXT, toolbox TEXT);
CREATE TABLE code_lessons (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    signature   TEXT NOT NULL,
    lesson      TEXT NOT NULL,
    uses        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE TABLE project_members (
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added_at    TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'editor',
    PRIMARY KEY (project_id, user_id)
);
CREATE TABLE turn_stats (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT,
    user_id         TEXT,
    model           TEXT,
    started_at      TEXT NOT NULL,
    seconds         REAL NOT NULL,
    steps           INTEGER NOT NULL DEFAULT 0,
    tool_calls      INTEGER NOT NULL DEFAULT 0,
    tool_errors     INTEGER NOT NULL DEFAULT 0,
    prompt_tokens   INTEGER NOT NULL DEFAULT 0,
    output_tokens   INTEGER NOT NULL DEFAULT 0,
    coding          INTEGER NOT NULL DEFAULT 0,
    effort          TEXT
);
CREATE TABLE push_subscriptions (
    endpoint    TEXT PRIMARY KEY,
    user_id     TEXT,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    created_at  TEXT NOT NULL
, restricted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE browser_tokens (
    token_hash  TEXT PRIMARY KEY,             -- sha256 of the token (the plain token is shown once, then only in the extension)
    user_id     TEXT,
    language    TEXT,                         -- interface language of the user when paired (default answer language)
    created_at  TEXT NOT NULL,
    last_used   TEXT
);
CREATE TABLE permission_rules (
    id          TEXT PRIMARY KEY,
    user_id     TEXT REFERENCES users(id) ON DELETE CASCADE,
    project_id  TEXT REFERENCES projects(id) ON DELETE CASCADE,
    scope       TEXT NOT NULL,                -- file_read | file_write | shell | all
    path        TEXT NOT NULL,                -- absolute ("~" allowed) or relative to the open project
    action      TEXT NOT NULL,                -- allow | ask | deny
    created_at  TEXT NOT NULL
);
CREATE TABLE project_memories (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,                -- kebab-case slug, unique in the project
    kind        TEXT NOT NULL DEFAULT 'fact', -- fact | decision | convention
    description TEXT NOT NULL,                -- one line, shown in the index of the chats
    content     TEXT NOT NULL,
    author_id   TEXT,                         -- user who saved it (NULL = guest/owner at the computer)
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (project_id, name)
);
CREATE TABLE batch_jobs (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    title           TEXT NOT NULL,
    folder          TEXT NOT NULL,
    pattern         TEXT NOT NULL DEFAULT '*',
    recursive       INTEGER NOT NULL DEFAULT 0,
    preset          TEXT NOT NULL DEFAULT 'custom',  -- summarize | translate | extract | custom
    instruction     TEXT NOT NULL DEFAULT '',
    skill_id        TEXT,
    output_mode     TEXT NOT NULL DEFAULT 'report',  -- folder (one file per input) | report (one combined file)
    output_folder   TEXT,
    write_approved  INTEGER NOT NULL DEFAULT 0,      -- the owner pre-approved writing into output_folder
    status          TEXT NOT NULL,                   -- waiting | running | done | error | cancelled
    conversation_id TEXT,
    report_path     TEXT,
    error           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT
);
CREATE TABLE batch_job_files (
    id          TEXT PRIMARY KEY,
    job_id      TEXT NOT NULL REFERENCES batch_jobs(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending', -- pending | running | done | error | skipped
    output_path TEXT,
    result      TEXT,                            -- answer kept for the combined report
    error       TEXT,
    updated_at  TEXT NOT NULL,
    UNIQUE (job_id, path)
);
CREATE TABLE project_hook_approvals (
    root        TEXT NOT NULL,
    signature   TEXT NOT NULL,
    user_id     TEXT,
    approved_at TEXT NOT NULL,
    PRIMARY KEY (root, signature)
);
CREATE TABLE permission_grants (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    conversation_id TEXT,
    project_key TEXT,
    kind TEXT NOT NULL,
    categories TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL
);
CREATE TABLE knowledge_collections (
                id TEXT PRIMARY KEY, user_id TEXT, name TEXT NOT NULL, created_at TEXT NOT NULL, description TEXT, instructions TEXT, model TEXT);
CREATE TABLE knowledge_collection_sources (
                collection_id TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (collection_id, source_id));
CREATE TABLE knowledge_import_reports (
                source_id TEXT NOT NULL, path TEXT NOT NULL, status TEXT NOT NULL, detail TEXT, updated_at TEXT NOT NULL,
                PRIMARY KEY (source_id, path));
CREATE TABLE knowledge_collection_members (
                collection_id TEXT NOT NULL, user_id TEXT NOT NULL, added_at TEXT NOT NULL,
                PRIMARY KEY (collection_id, user_id));
CREATE TABLE api_keys (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    name        TEXT NOT NULL,
    prefix      TEXT NOT NULL,
    key_hash    TEXT NOT NULL UNIQUE,
    scope       TEXT NOT NULL,            -- full | chat | no_tools | read_only | project | collection | trigger
    target      TEXT,                     -- project / collection / automation id of the scopes that name one
    expires_at  TEXT,                     -- NULL = never
    last_used   TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE webhook_endpoints (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    url             TEXT NOT NULL,
    allow_lan       INTEGER NOT NULL DEFAULT 0,   -- 1 = a private (LAN) address or this computer is allowed
    include_report  INTEGER NOT NULL DEFAULT 0,   -- 1 = the payload carries the report (secrets masked)
    last_status     TEXT,
    last_sent_at    TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE knowledge_collection_exclusions (
                collection_id TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY (collection_id, path));
CREATE TABLE turn_kind_examples (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        text TEXT NOT NULL,
        shown_kind TEXT NOT NULL,
        vote TEXT NOT NULL,
        kind TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id));
CREATE TABLE turn_kind_not_code_words (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        word TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id, word));
CREATE TABLE agent_gate_marks (
        user_id TEXT NOT NULL DEFAULT '',
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        agent TEXT NOT NULL,
        terms TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, run_id, kind, agent));
CREATE TABLE browsing_memory_users (
                user_key TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, collection_id TEXT,
                updated_at TEXT NOT NULL);
CREATE TABLE inbox_items (id TEXT PRIMARY KEY, user_id TEXT, title TEXT NOT NULL, title_key TEXT, title_params TEXT, source TEXT NOT NULL, status TEXT NOT NULL, conversation_id TEXT, task_id TEXT, detail TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '', payload TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE project_hook_chat_decisions (
    conversation_id TEXT NOT NULL,
    signature       TEXT NOT NULL,
    decision        TEXT NOT NULL,
    decided_at      REAL NOT NULL,
    PRIMARY KEY (conversation_id, signature)
);
CREATE TABLE artifacts (id TEXT PRIMARY KEY, user_id TEXT, title TEXT NOT NULL, description TEXT NOT NULL
    DEFAULT '', icon TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'page', visibility TEXT NOT NULL DEFAULT
    'private', share_token TEXT, current_version INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT
    NOT NULL, conversation_id TEXT, capabilities TEXT, folder TEXT NOT NULL DEFAULT '', shared_version INTEGER, embed INTEGER NOT NULL DEFAULT 0, embed_origins TEXT);
CREATE TABLE artifact_versions (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, created_at TEXT NOT NULL, author TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', manifest
    TEXT NOT NULL, author_id TEXT, PRIMARY KEY (artifact_id, version));
CREATE TABLE artifact_pins (user_id TEXT NOT NULL DEFAULT '', artifact_id TEXT NOT NULL REFERENCES
    artifacts(id) ON DELETE CASCADE, pinned_at TEXT NOT NULL, PRIMARY KEY (user_id, artifact_id));
CREATE TABLE artifact_assets (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON
    DELETE CASCADE, user_id TEXT, name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL);
CREATE TABLE artifact_kv (artifact_id TEXT NOT NULL, viewer TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, size INTEGER NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (artifact_id, viewer, key));
CREATE TABLE artifact_db (artifact_id TEXT NOT NULL, collection TEXT NOT NULL, doc_id TEXT NOT NULL, data TEXT NOT NULL, size INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT, PRIMARY KEY (artifact_id, collection, doc_id));
CREATE TABLE artifact_comments (id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, thread_id TEXT NOT NULL, author_id TEXT, author_name TEXT NOT NULL, author_kind TEXT NOT NULL, body TEXT NOT NULL, anchor TEXT, to_assistant INTEGER NOT NULL DEFAULT 0, resolved INTEGER NOT NULL DEFAULT 0, resolved_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE artifact_permissions (artifact_id TEXT NOT NULL, capability TEXT NOT NULL, allowed INTEGER NOT NULL, decided_by TEXT, decided_at TEXT NOT NULL, PRIMARY KEY (artifact_id, capability));
CREATE TABLE artifact_seen (user_id TEXT NOT NULL, artifact_id TEXT NOT NULL, share_token TEXT NOT NULL, seen_at TEXT NOT NULL, PRIMARY KEY (user_id, artifact_id));
CREATE TABLE artifact_members (artifact_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL, added_by TEXT, added_at TEXT NOT NULL, PRIMARY KEY (artifact_id, user_id));
CREATE TABLE artifact_chats (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE, user_id TEXT NOT NULL DEFAULT '', conversation_id TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (artifact_id, user_id));
CREATE TABLE artifact_grants (artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE, user_id TEXT NOT NULL DEFAULT '', capability TEXT NOT NULL, granted_at TEXT NOT NULL, PRIMARY KEY (artifact_id, user_id, capability));
CREATE VIRTUAL TABLE knowledge_chunks_fts USING fts5(header, text, content='knowledge_chunks', content_rowid='rowid');
CREATE TABLE chat_spaces (conversation_id TEXT PRIMARY KEY, space TEXT NOT NULL);
CREATE INDEX idx_audit_created ON audit_log(created_at);
CREATE INDEX idx_knowledge_files_source ON knowledge_files(source_id);
CREATE INDEX idx_knowledge_chunks_file ON knowledge_chunks(file_id);
CREATE INDEX idx_knowledge_chunks_source ON knowledge_chunks(source_id);
CREATE INDEX idx_code_lessons_signature ON code_lessons(signature, user_id);
CREATE INDEX idx_turn_stats_user ON turn_stats(user_id, started_at);
CREATE INDEX idx_permission_rules_user ON permission_rules(user_id, project_id);
CREATE INDEX idx_audit_conversation ON audit_log(conversation_id);
CREATE INDEX idx_audit_user ON audit_log(user_id, created_at);
CREATE INDEX idx_notifications_user ON notifications(user_id, read);
CREATE INDEX idx_scheduled_due ON scheduled_tasks(enabled, next_run_at);
CREATE INDEX idx_skills_user ON skills(user_id);
CREATE INDEX idx_project_memories_project ON project_memories(project_id, created_at);
CREATE INDEX idx_batch_job_files_job ON batch_job_files(job_id, status);
CREATE INDEX idx_permission_grants_user ON permission_grants(user_id);
CREATE INDEX idx_knowledge_collections_user ON knowledge_collections(user_id);
CREATE INDEX idx_knowledge_files_version ON knowledge_files(source_id, index_version);
CREATE INDEX idx_knowledge_files_hash ON knowledge_files(content_hash);
CREATE INDEX idx_turn_kind_examples_user ON turn_kind_examples(user_id, created_at);
CREATE INDEX idx_agent_gate_marks_user ON agent_gate_marks(user_id, created_at);
CREATE INDEX idx_inbox_items_user ON inbox_items(user_id, read, created_at);
CREATE INDEX idx_artifacts_user ON artifacts(user_id, updated_at);
CREATE UNIQUE INDEX idx_artifacts_share_token ON artifacts(share_token) WHERE share_token IS NOT NULL;
CREATE INDEX idx_artifact_assets_artifact ON artifact_assets(artifact_id);
CREATE INDEX idx_artifact_comments_artifact ON artifact_comments(artifact_id, thread_id, created_at);
CREATE INDEX idx_artifact_seen_artifact ON artifact_seen(artifact_id);
CREATE INDEX idx_artifact_members_user ON artifact_members(user_id);
CREATE INDEX idx_artifact_chats_conversation ON artifact_chats(conversation_id);
CREATE INDEX idx_artifact_grants_user ON artifact_grants(user_id);
CREATE INDEX idx_chat_spaces_space ON chat_spaces(space);
CREATE TRIGGER knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
                INSERT INTO knowledge_chunks_fts(rowid, header, text) VALUES (new.rowid, new.header, new.text); END;
CREATE TRIGGER knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
                INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, header, text)
                VALUES ('delete', old.rowid, old.header, old.text); END;
