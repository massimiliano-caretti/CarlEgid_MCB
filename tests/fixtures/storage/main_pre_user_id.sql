-- AR-16 fixture: the oldest main-database shape, before accounts (no user_id, profile... columns; memory names
-- globally UNIQUE; no users table; no message full-text index; audit outcomes still in Italian). Tables added later
-- are missing: the engine's SCHEMA creates them at open. user_version 0 (no numbered steps yet).
CREATE TABLE audit_log (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    user_id         TEXT,
    conversation_id TEXT,
    agent           TEXT,
    tool            TEXT NOT NULL,
    arguments       TEXT,
    outcome         TEXT NOT NULL,
    summary         TEXT
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New chat',
    model       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    pinned      INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE messages (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    id              TEXT UNIQUE NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL DEFAULT '',
    thinking        TEXT,
    tool_calls      TEXT,
    tool_call_id    TEXT,
    tool_name       TEXT,
    attachments     TEXT,
    model           TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE memories (
    id                     TEXT PRIMARY KEY,
    name                   TEXT UNIQUE NOT NULL,
    type                   TEXT NOT NULL DEFAULT 'user',
    description            TEXT NOT NULL,
    content                TEXT NOT NULL,
    embedding              TEXT,
    source_conversation_id TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_used_at           TEXT,
    use_count              INTEGER NOT NULL DEFAULT 0
);
CREATE VIRTUAL TABLE memories_fts USING fts5(name, description, content, content='memories', content_rowid='rowid');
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

INSERT INTO conversations VALUES ('c1', 'Trip planning', 'qwen', 0, 1, '2026-01-02T10:00:00', '2026-01-02T10:05:00');
INSERT INTO conversations VALUES ('c2', 'Nuova chat', NULL, 1, 0, '2026-01-03T09:00:00', '2026-01-03T09:00:00');
INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES ('m1', 'c1', 'user', 'Which glacier should we hike in Iceland?', '2026-01-02T10:00:00');
INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES ('m2', 'c1', 'assistant', 'Solheimajokull is the easiest glacier walk.', '2026-01-02T10:01:00');
INSERT INTO messages (id, conversation_id, role, content, tool_name, created_at) VALUES ('m3', 'c1', 'tool', 'glacier weather: windy', 'weather', '2026-01-02T10:02:00');
INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES ('m4', 'c2', 'user', 'Translate harbour into Italian', '2026-01-03T09:00:00');
INSERT INTO memories (id, name, description, content, created_at, updated_at) VALUES ('k1', 'favourite-colour', 'colour', 'The user likes cobalt blue', '2026-01-01', '2026-01-01');
INSERT INTO memories (id, name, type, description, content, created_at, updated_at) VALUES ('k2', 'hiking-boots', 'reference', 'boots', 'Boots size 43, bought in Reykjavik', '2026-01-01', '2026-01-01');
INSERT INTO audit_log VALUES ('a1', '2026-01-02T10:02:00', NULL, 'c1', 'main', 'weather', '{}', 'eseguito', 'ok');
INSERT INTO audit_log VALUES ('a2', '2026-01-02T10:03:00', NULL, 'c1', 'main', 'run_shell', '{}', 'negato', 'denied');
