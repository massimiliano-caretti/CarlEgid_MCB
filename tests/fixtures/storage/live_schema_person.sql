-- Schema only (no rows) of a live file migrated through every step since 2026-10 (2026-11-24): the shape
-- the temporary-chat proof runs on besides a fresh one.
PRAGMA user_version = 22;
CREATE TABLE conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'Nuova chat',
    model       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    pinned      INTEGER NOT NULL DEFAULT 0,
    profile     TEXT,                         -- profilo di comportamento della chat
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
, user_id TEXT, project_id TEXT, temporary INTEGER NOT NULL DEFAULT 0, code_folder TEXT, plan_mode INTEGER NOT NULL DEFAULT 0, persona TEXT, hints_mode INTEGER NOT NULL DEFAULT 0, knowledge_collection TEXT, documents_only INTEGER NOT NULL DEFAULT 0, extra_folders TEXT, speech_override TEXT, toolbox TEXT, permission_mode TEXT NOT NULL DEFAULT 'ask', fast_mode INTEGER NOT NULL DEFAULT 0, remote_workspace TEXT, participants TEXT);
CREATE TABLE messages (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    id              TEXT UNIQUE NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,            -- user | assistant | tool
    content         TEXT NOT NULL DEFAULT '',
    thinking        TEXT,
    tool_calls      TEXT,                     -- JSON: [{id, name, arguments}]
    tool_call_id    TEXT,
    tool_name       TEXT,
    attachments     TEXT,                     -- JSON: [file_info]
    model           TEXT,
    created_at      TEXT NOT NULL
, tool_ok INTEGER, feedback TEXT, feedback_comment TEXT, hidden INTEGER NOT NULL DEFAULT 0, variant_group TEXT, variant_index INTEGER, stats TEXT);
CREATE TABLE files (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT,
    name            TEXT NOT NULL,
    path            TEXT NOT NULL,
    mime            TEXT,
    kind            TEXT,                     -- image | video | audio | text | file
    origin          TEXT,                     -- upload | generated
    description     TEXT,                     -- descrizione testuale (es. immagine vista dal modello vision)
    created_at      TEXT NOT NULL
);
CREATE TABLE conversation_summaries (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary         TEXT NOT NULL,
    covered_seq     INTEGER NOT NULL,         -- ultimo messaggio (seq) incluso nel riassunto
    updated_at      TEXT NOT NULL
, compacted_seq INTEGER);
CREATE TABLE working_memory (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    content         TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE shared_links (
    token           TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    created_at      TEXT NOT NULL
, expires_at TEXT, exclude_attachments INTEGER NOT NULL DEFAULT 0, exclude_sources INTEGER NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0, last_viewed_at TEXT);
CREATE TABLE canvas_documents (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    title           TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE canvas_versions (
    id          TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES canvas_documents(id) ON DELETE CASCADE,
    number      INTEGER NOT NULL,
    content     TEXT NOT NULL,
    author      TEXT NOT NULL,                -- 'assistant' or 'user'
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE (document_id, number)
);
CREATE TABLE conversation_exchanges (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT,
    user_seq        INTEGER NOT NULL,
    text            TEXT NOT NULL,
    embedding       BLOB NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, user_seq)
);
CREATE TABLE turn_journal (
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
CREATE TABLE turn_notes (
    message_id      TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    note            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE TABLE task_runs (
        id                 TEXT PRIMARY KEY,
        conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        user_id            TEXT,
        request_message_id TEXT,
        request_seq        INTEGER,
        request_text       TEXT,
        options            TEXT,              -- JSON: model, effort, persona, verification... of the request
        status             TEXT NOT NULL,
        stop_detail        TEXT,
        model              TEXT,
        coding             INTEGER NOT NULL DEFAULT 0,
        steps              INTEGER NOT NULL DEFAULT 0,
        resumed_from       TEXT,
        trace_files        TEXT,              -- JSON list of trace file names of the turn
        started_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL,
        ended_at           TEXT
    );
CREATE TABLE task_state (
        run_id      TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        part        TEXT NOT NULL,
        data        TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        PRIMARY KEY (run_id, part)
    );
CREATE TABLE task_events (
        run_id  TEXT NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
        seq     INTEGER NOT NULL,
        kind    TEXT NOT NULL,
        at      REAL NOT NULL,
        step    INTEGER NOT NULL DEFAULT 0,
        data    TEXT NOT NULL,
        PRIMARY KEY (run_id, seq)
    );
CREATE TABLE task_chat_settings (
        conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        trace_mode      TEXT
    );
CREATE TABLE step_notes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    after_message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    note            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE TABLE vc_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    number          INTEGER NOT NULL,          -- handle shown to the model, per chat (1, 2, 3...)
    source_key      TEXT NOT NULL,             -- message id, step-note-<id>, turn-note-<message id>
    message_id      TEXT REFERENCES messages(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,             -- tool | user | assistant | step_note | turn_note
    reason          TEXT NOT NULL,             -- masked | superseded | trimmed | note_dropped
    tool_name       TEXT,
    path            TEXT,
    arguments       TEXT,                      -- JSON of the tool call (tool outputs)
    turn            INTEGER,
    step            INTEGER,
    seq             REAL,
    tokens          INTEGER NOT NULL,
    searchable      INTEGER NOT NULL DEFAULT 1, -- 0: recall results and recall notes (copies of other items)
    text            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, source_key),
    UNIQUE (conversation_id, number)
);
CREATE TABLE vc_chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES vc_items(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    position        INTEGER NOT NULL,
    label           TEXT NOT NULL DEFAULT '',
    text            TEXT NOT NULL,
    embedding       BLOB                       -- float32, NULL until computed (deferred, batched)
);
CREATE TABLE vc_blocks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    first_seq       REAL NOT NULL,
    last_seq        REAL NOT NULL,
    first_number    INTEGER,
    last_number     INTEGER,
    line            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE TABLE chat_topics (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    topics          TEXT NOT NULL DEFAULT '[]',   -- JSON list of short phrases
    summary         TEXT NOT NULL DEFAULT '',
    source          TEXT NOT NULL,                -- model | keywords (deterministic fallback, upgraded later)
    signature       TEXT NOT NULL,
    computed_at     TEXT NOT NULL
);
CREATE TABLE "memories" (
    id                     TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,      -- slug kebab-case, usato nei collegamenti [[name]]
    type                   TEXT NOT NULL DEFAULT 'user',
    description            TEXT NOT NULL,             -- una riga: serve a decidere la pertinenza
    content                TEXT NOT NULL,             -- il fatto (+ Perche'/Come applicarlo)
    embedding              TEXT,                      -- JSON del vettore (ricerca semantica)
    source_conversation_id TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_used_at           TEXT,
    use_count              INTEGER NOT NULL DEFAULT 0
, user_id TEXT, why TEXT, scope TEXT NOT NULL DEFAULT 'user', review_at TEXT, confirmed INTEGER NOT NULL DEFAULT 1);
CREATE TABLE sensitive_chats (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    categories      TEXT NOT NULL,            -- JSON list
    sources         TEXT NOT NULL DEFAULT '[]',   -- JSON list of {category, source, at} (the most recent ones)
    updated_at      TEXT NOT NULL
);
CREATE TABLE investigations (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    notebook        TEXT NOT NULL,
    suggested       INTEGER NOT NULL DEFAULT 0,
    updated_at      TEXT NOT NULL
);
CREATE TABLE memory_versions (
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
CREATE VIRTUAL TABLE memories_fts USING fts5(name, description, content, content='memories', content_rowid='rowid');
CREATE VIRTUAL TABLE messages_fts USING fts5(content, tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE messages_fts_vocab USING fts5vocab(messages_fts, 'row');
CREATE TABLE conversation_imports (source TEXT NOT NULL, original_id TEXT NOT NULL, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE, imported_at TEXT NOT NULL, PRIMARY KEY (source, original_id));
CREATE INDEX idx_messages_conversation ON messages(conversation_id, seq);
CREATE INDEX idx_conversations_user ON conversations(user_id, updated_at);
CREATE INDEX idx_canvas_conversation ON canvas_documents(conversation_id);
CREATE INDEX idx_exchanges_user ON conversation_exchanges(user_id);
CREATE INDEX idx_turn_journal_conversation ON turn_journal(conversation_id, state);
CREATE INDEX idx_turn_notes_conversation ON turn_notes(conversation_id);
CREATE INDEX idx_files_path ON files(path);
CREATE INDEX idx_files_conversation ON files(conversation_id);
CREATE INDEX idx_messages_variant_group ON messages(variant_group);
CREATE INDEX idx_messages_role ON messages(role, hidden, created_at);
CREATE INDEX idx_task_runs_conversation ON task_runs(conversation_id, request_seq);
CREATE INDEX idx_step_notes_conversation ON step_notes(conversation_id);
CREATE INDEX idx_vc_chunks_conversation ON vc_chunks(conversation_id, id);
CREATE INDEX idx_vc_chunks_item ON vc_chunks(item_id);
CREATE INDEX idx_vc_blocks_conversation ON vc_blocks(conversation_id, id);
CREATE INDEX idx_memories_user ON memories(user_id);
CREATE UNIQUE INDEX idx_memories_user_name ON memories(ifnull(user_id, ''), name);
CREATE INDEX idx_memory_versions_user ON memory_versions(user_id, action, created_at);
CREATE INDEX idx_conversation_imports_conversation ON conversation_imports(conversation_id);
CREATE TRIGGER messages_fts_ai AFTER INSERT ON messages
        WHEN new.role IN ('user', 'assistant') AND new.content != '' BEGIN
        INSERT INTO messages_fts(rowid, content) VALUES (new.seq, new.content);
    END;
CREATE TRIGGER messages_fts_ad AFTER DELETE ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.seq;
    END;
CREATE TRIGGER messages_fts_au AFTER UPDATE OF content, role ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.seq;
        INSERT INTO messages_fts(rowid, content) SELECT new.seq, new.content
            WHERE new.role IN ('user', 'assistant') AND new.content != '';
    END;
CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, name, description, content) VALUES (new.rowid, new.name, new.description, new.content);
END;
CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, name, description, content) VALUES ('delete', old.rowid, old.name, old.description, old.content);
END;
CREATE TRIGGER memories_au AFTER UPDATE OF name, description, content ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, name, description, content) VALUES ('delete', old.rowid, old.name, old.description, old.content);
    INSERT INTO memories_fts(rowid, name, description, content) VALUES (new.rowid, new.name, new.description, new.content);
END;
