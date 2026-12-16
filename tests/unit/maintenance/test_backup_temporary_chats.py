"""
A temporary chat never enters a backup (engine/maintenance/backup_scrub.py): a backup taken while it is open used to
keep its rows in the copied database (docs/TEMPORARY_CHAT.md). Ordinary chats are kept and restored as before.
"""

from __future__ import annotations

import json
import sqlite3
import zipfile

from engine.maintenance import backup_manifest as rules


def _archive_db(services, name: str, scratch) -> sqlite3.Connection:
    with zipfile.ZipFile(services.backups.backup_dir / name) as opened:
        manifest = json.loads(opened.read(rules.MANIFEST_NAME))
        opened.extract(rules.DATABASE_NAME, scratch)
    return sqlite3.connect(scratch / rules.DATABASE_NAME), manifest


def test_a_backup_taken_during_a_temporary_chat_leaves_it_out(services, tmp_path):
    services.settings.backup.encrypt = False
    kept = services.conversations.create_conversation(title="Kept")
    services.conversations.add_message(kept["id"], "user", "ordinary words stay")
    temporary = services.conversations.create_conversation(title="Secret", temporary=True)
    services.conversations.add_message(temporary["id"], "user", "zebra-violet-secret")

    created = services.backups.create_backup()
    connection, manifest = _archive_db(services, created["name"], tmp_path)
    try:
        ids = {row[0] for row in connection.execute("SELECT id FROM conversations")}
        assert kept["id"] in ids and temporary["id"] not in ids
        texts = [row[0] for row in connection.execute("SELECT content FROM messages")]
        assert "ordinary words stay" in texts and not any("zebra-violet" in t for t in texts)
    finally:
        connection.close()
    raw = (tmp_path / rules.DATABASE_NAME).read_bytes()
    assert b"zebra-violet-secret" not in raw                       # not even in a freed page of the copy
    assert manifest["temporary_chats_left_out"] == 1
    # the live chat is untouched by the backup
    assert services.conversations.get_conversation(temporary["id"]) is not None


def test_without_temporary_chats_the_copy_is_not_rewritten(services, tmp_path):
    services.settings.backup.encrypt = False
    services.conversations.create_conversation(title="Only one")
    created = services.backups.create_backup()
    connection, manifest = _archive_db(services, created["name"], tmp_path)
    connection.close()
    assert "temporary_chats_left_out" not in manifest
