"""
The main database's schema (SCHEMA, created by Database at start) and the full-text index of the chat messages.
A schema change is a new numbered step of main_migrations.py, never an edit of SCHEMA alone.
"""

# Full-text index of the chat messages (chat archive search): a plain FTS5 table whose rowid is messages.seq,
# kept in sync by triggers, so EVERY write path (add, delete, cascade of a deleted chat, edits) updates it.
# Only user and assistant texts are indexed; hidden messages (old branches/versions) are filtered at query time.
MESSAGE_FTS_KEY = "messages_fts_built"
MESSAGE_FTS_ROLES = "('user', 'assistant')"
MESSAGE_FTS_SQL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, tokenize='unicode61 remove_diacritics 2')",
    # Document frequency of every word (TF-IDF keywords of the chat archive, engine/memory/chat_topics.py)
    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts_vocab USING fts5vocab(messages_fts, 'row')",
    f"""CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages
        WHEN new.role IN {MESSAGE_FTS_ROLES} AND new.content != '' BEGIN
        INSERT INTO messages_fts(rowid, content) VALUES (new.seq, new.content);
    END""",
    """CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.seq;
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE OF content, role ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.seq;
        INSERT INTO messages_fts(rowid, content) SELECT new.seq, new.content
            WHERE new.role IN {MESSAGE_FTS_ROLES} AND new.content != '';
    END""",
)

# History of the long-term memories (P32, engine/memory/long_term_memory/history.py): one row per change of a memory,
# the whole memory as it was after the change (a deleted one: as it was before), with who / what changed it. No
# foreign key: the history outlives a deleted memory (it can be restored); a person table (person_split.py), beside
# the memories. Bounded per memory and per user (history.py MAX_VERSIONS_PER_MEMORY, MAX_DELETED_KEPT).
MEMORY_VERSIONS_SQL = """
CREATE TABLE IF NOT EXISTS memory_versions (
    memory_id              TEXT NOT NULL,             -- memories.id
    version                INTEGER NOT NULL,          -- 1, 2, 3... per memory
    user_id                TEXT,                      -- the memory's user (NULL = guest)
    action                 TEXT NOT NULL,             -- created | updated | merged | edited | confirmed | ... | restored
    actor                  TEXT NOT NULL,             -- who / what: user | remember_tool | extractor | correction | ...
    detail                 TEXT,                      -- e.g. "from version 3", the chat it came from
    name                   TEXT NOT NULL,
    type                   TEXT NOT NULL,
    description            TEXT NOT NULL,
    content                TEXT NOT NULL,
    why                    TEXT,
    scope                  TEXT,
    review_at              TEXT,
    confirmed              INTEGER,
    source_conversation_id TEXT,
    created_at             TEXT NOT NULL,
    PRIMARY KEY (memory_id, version)
);
CREATE INDEX IF NOT EXISTS idx_memory_versions_user ON memory_versions(user_id, action, created_at);
"""

SCHEMA = """
-- Log of the agent's actions (what it did, when, with which outcome)
CREATE TABLE IF NOT EXISTS audit_log (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    user_id         TEXT,
    conversation_id TEXT,
    agent           TEXT,
    tool            TEXT NOT NULL,
    arguments       TEXT,
    outcome         TEXT NOT NULL,            -- ok | error | denied
    summary         TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);

-- Scheduled tasks (reminders and agent tasks) and notifications for the user
CREATE TABLE IF NOT EXISTS scheduled_tasks (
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
);
CREATE TABLE IF NOT EXISTS notifications (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    title           TEXT NOT NULL,
    body            TEXT,
    conversation_id TEXT,
    created_at      TEXT NOT NULL,
    read            INTEGER NOT NULL DEFAULT 0
);

-- Learned skills: working, reusable scripts (procedural memory)
CREATE TABLE IF NOT EXISTS skills (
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

-- Knowledge: folders of the user indexed for semantic search (RAG)
CREATE TABLE IF NOT EXISTS knowledge_sources (
    id              TEXT PRIMARY KEY,
    user_id         TEXT,
    path            TEXT NOT NULL,
    status          TEXT NOT NULL,
    file_count      INTEGER NOT NULL DEFAULT 0,
    chunk_count     INTEGER NOT NULL DEFAULT 0,
    last_indexed_at TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_files (
    id          TEXT PRIMARY KEY,
    source_id   TEXT NOT NULL,
    path        TEXT NOT NULL,
    mtime       REAL NOT NULL,
    size        INTEGER NOT NULL,
    indexed_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_files_source ON knowledge_files(source_id);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id          TEXT PRIMARY KEY,
    file_id     TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    text        TEXT NOT NULL,
    location    TEXT,
    embedding   BLOB
);
CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_file ON knowledge_chunks(file_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_source ON knowledge_chunks(source_id);
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(text, content='knowledge_chunks', content_rowid='rowid');
CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO knowledge_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
END;
CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
END;

-- Internal engine settings: see the meta table below (e.g. the embedding model the vectors were computed with)
-- Read-only links to a conversation (anyone on the local network with the link can read it)
CREATE TABLE IF NOT EXISTS shared_links (
    token           TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    created_at      TEXT NOT NULL
);

-- Users a project is shared with (they read its chats and create their own in it)
CREATE TABLE IF NOT EXISTS project_members (
    project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    added_at    TEXT NOT NULL,
    PRIMARY KEY (project_id, user_id)
);

-- Shared project assistant (engine/agents/project_assistant.py): memory of a project shared by its members
CREATE TABLE IF NOT EXISTS project_memories (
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
CREATE INDEX IF NOT EXISTS idx_project_memories_project ON project_memories(project_id, created_at);

-- Nightly batch jobs (engine/scheduler/batch_jobs.py): "process this folder tonight", resumable per file
CREATE TABLE IF NOT EXISTS batch_jobs (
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
CREATE TABLE IF NOT EXISTS batch_job_files (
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
CREATE INDEX IF NOT EXISTS idx_batch_job_files_job ON batch_job_files(job_id, status);

-- One row per answered turn: duration, steps, tools and tokens (usage statistics)
CREATE TABLE IF NOT EXISTS turn_stats (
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
CREATE INDEX IF NOT EXISTS idx_turn_stats_user ON turn_stats(user_id, started_at);

-- Devices subscribed to Web Push notifications
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint    TEXT PRIMARY KEY,
    user_id     TEXT,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- Pairing tokens of the browser extension (integrations/browser-carlegid): one per user (NULL = guest/owner)
CREATE TABLE IF NOT EXISTS browser_tokens (
    token_hash  TEXT PRIMARY KEY,             -- sha256 of the token (the plain token is shown once, then only in the extension)
    user_id     TEXT,
    language    TEXT,                         -- interface language of the user when paired (default answer language)
    created_at  TEXT NOT NULL,
    last_used   TEXT
);

-- API keys of the client-compatible APIs (/v1), per user (NULL = the owner at this computer): engine/auth/api_keys.py.
-- Only the sha256 of a key is stored; its first characters (prefix) identify it in the list.
CREATE TABLE IF NOT EXISTS api_keys (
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

-- Signed outbound webhooks (owner only): engine/integrations/webhooks.py. The signing secret is a protected file
-- (data/secrets/webhook_<id>), never a column.
CREATE TABLE IF NOT EXISTS webhook_endpoints (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    url             TEXT NOT NULL,
    allow_lan       INTEGER NOT NULL DEFAULT 0,   -- 1 = a private (LAN) address or this computer is allowed
    include_report  INTEGER NOT NULL DEFAULT 0,   -- 1 = the payload carries the report (secrets masked)
    last_status     TEXT,
    last_sent_at    TEXT,
    created_at      TEXT NOT NULL
);

-- Canvas documents (texts written together with the user) and their versions: the editor was removed 2026-12-14,
-- the tables stay (never changed nor deleted) for the documents of before, copied into document artifacts at
-- start-up (engine/assistant/artifacts/canvas_migration.py)
CREATE TABLE IF NOT EXISTS canvas_documents (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    title           TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS canvas_versions (
    id          TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES canvas_documents(id) ON DELETE CASCADE,
    number      INTEGER NOT NULL,
    content     TEXT NOT NULL,
    author      TEXT NOT NULL,                -- 'assistant' or 'user'
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE (document_id, number)
);
CREATE INDEX IF NOT EXISTS idx_canvas_conversation ON canvas_documents(conversation_id);

-- Question/answer exchanges of the chats with their embedding: search in past conversations
CREATE TABLE IF NOT EXISTS conversation_exchanges (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    user_seq        INTEGER NOT NULL,
    text            TEXT NOT NULL,
    embedding       BLOB NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, user_seq)
);
CREATE INDEX IF NOT EXISTS idx_exchanges_user ON conversation_exchanges(user_id);

-- Chat archive (engine/memory/chat_topics.py): topics and one-line summary of each chat, computed in the background.
-- signature = "<last visible seq>:<visible messages>" when computed: a different one means the chat changed since.
CREATE TABLE IF NOT EXISTS chat_topics (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    topics          TEXT NOT NULL DEFAULT '[]',   -- JSON list of short phrases
    summary         TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL,                -- model | keywords (deterministic fallback, upgraded later)
    signature       TEXT NOT NULL,
    computed_at     TEXT NOT NULL
);

-- Lessons learned from programming errors (error signature -> how to fix it)
CREATE TABLE IF NOT EXISTS code_lessons (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    signature   TEXT NOT NULL,
    lesson      TEXT NOT NULL,
    uses        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_code_lessons_signature ON code_lessons(signature, user_id);

-- Path permission rules: allow / ask / deny the tools on a folder (per user, optionally per project)
CREATE TABLE IF NOT EXISTS permission_rules (
    id          TEXT PRIMARY KEY,
    user_id     TEXT REFERENCES users(id) ON DELETE CASCADE,
    project_id  TEXT REFERENCES projects(id) ON DELETE CASCADE,
    scope       TEXT NOT NULL,                -- file_read | file_write | shell | all
    path        TEXT NOT NULL,                -- absolute ("~" allowed) or relative to the open project
    action      TEXT NOT NULL,                -- allow | ask | deny
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_permission_rules_user ON permission_rules(user_id, project_id);

-- Turn journal (crash-safe resume, engine/agents/turn_journal.py): one row per running turn or background job,
-- deleted at the normal end; a row found at start-up means the work was interrupted (shutdown or crash)
CREATE TABLE IF NOT EXISTS turn_journal (
    id                  TEXT PRIMARY KEY,         -- conversation id for a chat turn, job id for a background job
    kind                TEXT NOT NULL,            -- turn | job
    conversation_id     TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id             TEXT,
    state               TEXT NOT NULL,            -- running | interrupted
    reason              TEXT,                     -- crash | shutdown
    started_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,            -- last sign of life of the turn
    interrupted_at      TEXT,
    request_seq         INTEGER,                  -- user message that started the turn
    request_text        TEXT,                     -- original request (kept across resumes)
    options             TEXT,                     -- JSON: model, effort, persona, plan_mode... (job: its kind)
    step                INTEGER NOT NULL DEFAULT 0,
    last_tool           TEXT,                     -- JSON: last tool call (name, arguments, done)
    partial_message_id  TEXT,                     -- assistant message being streamed (not saved yet)
    partial_model       TEXT,
    partial_text        TEXT,
    partial_thinking    TEXT,
    repaired            INTEGER NOT NULL DEFAULT 0,  -- transcript made valid again after the interruption
    details             TEXT                      -- JSON: what the recovery did
);
CREATE INDEX IF NOT EXISTS idx_turn_journal_conversation ON turn_journal(conversation_id, state);

-- Project hooks approved by the user (engine/coding/project_hooks.py): code folder + signature of the exact commands;
-- a changed command (e.g. CarlEgid.md edited) has another signature and is asked again
CREATE TABLE IF NOT EXISTS project_hook_approvals (
    root        TEXT NOT NULL,
    signature   TEXT NOT NULL,
    user_id     TEXT,
    approved_at TEXT NOT NULL,
    PRIMARY KEY (root, signature)
);
-- The same, decided for one chat only ("allow" / "deny"): kept across engine restarts, kept CHAT_DECISION_DAYS
-- (no foreign key: a profile's chats may live in a file of their own; a chat id is never reused)
CREATE TABLE IF NOT EXISTS project_hook_chat_decisions (
    conversation_id TEXT NOT NULL,
    signature       TEXT NOT NULL,
    decision        TEXT NOT NULL,
    decided_at      REAL NOT NULL,
    PRIMARY KEY (conversation_id, signature)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Calendar and address book
CREATE TABLE IF NOT EXISTS calendar_events (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    title       TEXT NOT NULL,
    start_at    TEXT NOT NULL,                -- local time, ISO
    end_at      TEXT NOT NULL,
    location    TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    name        TEXT NOT NULL,
    email       TEXT,
    phone       TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL
);

-- Projects: folders of chats with their own instructions and an associated documents folder
CREATE TABLE IF NOT EXISTS projects (
    id                  TEXT PRIMARY KEY,
    user_id             TEXT,
    name                TEXT NOT NULL,
    instructions        TEXT NOT NULL DEFAULT '',
    knowledge_source_id TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

-- Optional accounts: without signing in CarlEgid is used as "guest" (user_id NULL)
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,              -- scrypt: salt$hash (hexadecimal)
    instructions  TEXT,                       -- personal standing instructions (like CLAUDE.md)
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,             -- sha256 of the token (the plain token stays only in the browser)
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New chat',
    model       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    pinned      INTEGER NOT NULL DEFAULT 0,
    profile     TEXT,                         -- behaviour profile of the chat
    user_id     TEXT,                         -- owner (NULL = guest)
    project_id  TEXT,                         -- project the chat belongs to (optional)
    temporary   INTEGER NOT NULL DEFAULT 0,   -- temporary chat: not in the history, no memory
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    id              TEXT UNIQUE NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,            -- user | assistant | tool
    content         TEXT NOT NULL DEFAULT '',
    thinking        TEXT,
    tool_calls      TEXT,                     -- JSON: [{id, name, arguments}]
    tool_call_id    TEXT,
    tool_name       TEXT,
    tool_ok         INTEGER,                  -- outcome of the tool (1 ok, 0 error)
    feedback        TEXT,                     -- rating given by the user: up | down
    feedback_comment TEXT,
    hidden          INTEGER NOT NULL DEFAULT 0, -- earlier version of an answer (hidden)
    variant_group   TEXT,                     -- id of the user message it is an answer version of
    variant_index   INTEGER,
    attachments     TEXT,                     -- JSON: [file_info]
    model           TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, seq);

-- Context note of a turn (time, memories, documents...) sent with its user message: kept so that the
-- message is rendered the same way in the following turns (prompt cache of the model)
CREATE TABLE IF NOT EXISTS turn_notes (
    message_id      TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    note            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turn_notes_conversation ON turn_notes(conversation_id);

-- System notes sent to the model between the steps of an agentic turn (verification outcome, debugging stage,
-- requirements...): kept with the message they followed, so the following requests render them in the same
-- place (prompt cache of the model). Not part of the visible chat.
CREATE TABLE IF NOT EXISTS step_notes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    after_message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    note            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_step_notes_conversation ON step_notes(conversation_id);

CREATE TABLE IF NOT EXISTS files (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT,
    name            TEXT NOT NULL,
    path            TEXT NOT NULL,
    mime            TEXT,
    kind            TEXT,                     -- image | video | audio | text | file
    origin          TEXT,                     -- upload | generated
    description     TEXT,                     -- text description (e.g. image seen by the vision model)
    created_at      TEXT NOT NULL
);

-- Short-term memory: progressive summary of the old part of each chat
CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary         TEXT NOT NULL,
    covered_seq     INTEGER NOT NULL,         -- last message (seq) included in the summary
    updated_at      TEXT NOT NULL
);

-- Confidential data (engine/privacy/sensitive.py): the categories (health, legal, financial) of the files a chat
-- read; what is derived from them never leaves this computer without an explicit approval
CREATE TABLE IF NOT EXISTS sensitive_chats (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    categories      TEXT NOT NULL,            -- JSON list
    sources         TEXT NOT NULL DEFAULT '[]',   -- JSON list of {category, source, at} (the most recent ones)
    updated_at      TEXT NOT NULL
);

-- Working memory: the agent's notepad for the task in progress in a chat
CREATE TABLE IF NOT EXISTS working_memory (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    content         TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- Investigation notebooks: one per chat, JSON (engine/agents/modes/investigation.py); '' = only the suggestion was shown
CREATE TABLE IF NOT EXISTS investigations (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    notebook        TEXT NOT NULL,
    suggested       INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT NOT NULL
);

-- Long-term memory: one fact per row, typed as in Claude's memory
--   user      who the user is, role, skills, preferences
--   feedback  guidance on how to work (corrections and confirmed approaches) + why
--   project   work/goals in progress, constraints, deadlines (absolute dates)
--   reference pointers to external resources (URLs, paths, documents, dashboards)
CREATE TABLE IF NOT EXISTS memories (
    id                     TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,             -- kebab-case slug, used in [[name]] links (unique per user)
    type                   TEXT NOT NULL DEFAULT 'user',
    description            TEXT NOT NULL,             -- one line: used to decide relevance
    content                TEXT NOT NULL,             -- the fact (+ Why/How to apply it)
    embedding              TEXT,                      -- JSON of the vector (semantic search)
    source_conversation_id TEXT,
    user_id                TEXT,              -- who the memory is about (NULL = guest)
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_used_at           TEXT,
    use_count              INTEGER NOT NULL DEFAULT 0
);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(name, description, content, content='memories', content_rowid='rowid');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, name, description, content) VALUES (new.rowid, new.name, new.description, new.content);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, name, description, content) VALUES ('delete', old.rowid, old.name, old.description, old.content);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF name, description, content ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, name, description, content) VALUES ('delete', old.rowid, old.name, old.description, old.content);
    INSERT INTO memories_fts(rowid, name, description, content) VALUES (new.rowid, new.name, new.description, new.content);
END;
""" + MEMORY_VERSIONS_SQL
