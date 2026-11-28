"""A backup of an installation whose persons live in their own folders restores her conversations too: the
framework's file through the database, hers with her Synthetic_Person folder (backup_manifest)."""

from __future__ import annotations

import dataclasses

from engine.core import persons
from engine.maintenance.backup_manager import BackupManager
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database


def test_her_conversations_come_back_with_a_restore(tmp_path):
    from engine.core.settings.loading import get_settings

    data = tmp_path / "data"
    persons.ensure_fresh(data)
    settings = get_settings()
    settings = dataclasses.replace(settings, paths=dataclasses.replace(settings.paths, data_dir=data))
    database = Database(settings.paths.database_file, settings.paths.conversations_file)
    assert database.person_file == persons.of(settings.paths).conversations_file
    store = ConversationStore(database)
    store.create_conversation(title="before the backup")
    manager = BackupManager(settings, database)
    made = manager.create_backup()
    store.create_conversation(title="after the backup")
    manager.restore_backup(made["name"])
    titles = sorted(row["title"] for row in database.query("SELECT title FROM conversations"))
    assert titles == ["before the backup"]
    database.close()
