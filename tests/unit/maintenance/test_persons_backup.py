"""A backup restores the Entity's conversations: in the framework's own file, the data folder's."""

from __future__ import annotations

import dataclasses

from engine.core import accounts_folder
from engine.maintenance.backup_manager import BackupManager
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database


def _round_trip(data):
    from engine.core.settings.loading import get_settings

    settings = get_settings()
    settings = dataclasses.replace(settings, paths=dataclasses.replace(settings.paths, data_dir=data))
    database = Database(settings.paths.database_file, settings.paths.conversations_file)
    store = ConversationStore(database)
    store.create_conversation(title="before the backup")
    manager = BackupManager(settings, database)
    made = manager.create_backup()
    store.create_conversation(title="after the backup")
    manager.restore_backup(made["name"])
    titles = sorted(row["title"] for row in database.query("SELECT title FROM conversations"))
    database.close()
    return settings, titles


def test_the_entity_s_conversations_come_back_with_a_restore(tmp_path):
    settings, titles = _round_trip(tmp_path / "data")
    assert titles == ["before the backup"]
    assert settings.paths.conversations_file == settings.paths.database_file          # one file: the data folder's
    assert not (tmp_path / "data" / accounts_folder.NAME).exists()
