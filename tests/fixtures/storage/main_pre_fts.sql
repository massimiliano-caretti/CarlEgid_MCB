-- AR-16 fixture: memory names already per user, legacy values already converted (meta rows), but no message
-- full-text index yet (no messages_fts, no "messages_fts_built" meta row). user_version 0.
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
CREATE TABLE users (
    id            TEXT PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    instructions  TEXT,
    created_at    TEXT NOT NULL
);
CREATE TABLE conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New chat',
    model       TEXT,
    archived    INTEGER NOT NULL DEFAULT 0,
    pinned      INTEGER NOT NULL DEFAULT 0,
    profile     TEXT,
    user_id     TEXT,
    project_id  TEXT,
    temporary   INTEGER NOT NULL DEFAULT 0,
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
    tool_ok         INTEGER,
    feedback        TEXT,
    feedback_comment TEXT,
    hidden          INTEGER NOT NULL DEFAULT 0,
    variant_group   TEXT,
    variant_index   INTEGER,
    attachments     TEXT,
    model           TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX idx_messages_conversation ON messages(conversation_id, seq);
CREATE TABLE memories (
    id                     TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    type                   TEXT NOT NULL DEFAULT 'user',
    description            TEXT NOT NULL,
    content                TEXT NOT NULL,
    embedding              TEXT,
    source_conversation_id TEXT,
    user_id                TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_used_at           TEXT,
    use_count              INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX idx_memories_user_name ON memories(ifnull(user_id, ''), name);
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

INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES ('alice', 'alice', 'Alice', 'salt$hash', '2026-02-01');
INSERT INTO conversations (id, title, model, profile, user_id, created_at, updated_at) VALUES ('c1', 'Trip planning', 'qwen', 'precise', 'alice', '2026-02-02T10:00:00', '2026-02-02T10:05:00');
INSERT INTO conversations (id, title, user_id, temporary, created_at, updated_at) VALUES ('c2', 'Scratch', NULL, 1, '2026-02-03T09:00:00', '2026-02-03T09:00:00');
INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES ('m1', 'c1', 'user', 'Which glacier should we hike in Iceland?', '2026-02-02T10:00:00');
INSERT INTO messages (id, conversation_id, role, content, feedback, created_at) VALUES ('m2', 'c1', 'assistant', 'Solheimajokull is the easiest glacier walk.', 'up', '2026-02-02T10:01:00');
INSERT INTO messages (id, conversation_id, role, content, hidden, variant_group, variant_index, created_at) VALUES ('m3', 'c1', 'assistant', 'An older glacier answer', 1, 'm1', 0, '2026-02-02T10:00:30');
INSERT INTO messages (id, conversation_id, role, content, tool_name, tool_ok, created_at) VALUES ('m4', 'c2', 'tool', 'harbour: porto', 'translate', 1, '2026-02-03T09:00:00');
INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) VALUES ('k1', 'favourite-colour', 'colour', 'Alice likes cobalt blue', 'alice', '2026-02-01', '2026-02-01');
INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) VALUES ('k2', 'hiking-boots', 'boots', 'Boots size 43, bought in Reykjavik', NULL, '2026-02-01', '2026-02-01');
INSERT INTO audit_log VALUES ('a1', '2026-02-02T10:02:00', 'alice', 'c1', 'main', 'weather', '{}', 'error', 'failed');
INSERT INTO meta VALUES ('legacy_values_migrated:audit_log.outcome', '1');
INSERT INTO meta VALUES ('legacy_values_migrated:conversations.profile', '1');
INSERT INTO memories (id, name, description, content, user_id, created_at, updated_at) VALUES ('k3', 'favourite-colour', 'colour', 'Guest likes green', NULL, '2026-02-01', '2026-02-01');
