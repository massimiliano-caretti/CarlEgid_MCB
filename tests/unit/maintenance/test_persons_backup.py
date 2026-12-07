"""A backup restores the Entity's conversations: in the framework's own file (storage.legacy_persons off, the default),
or, with the switch on (the rollback), in a legacy profile's own folder (Synthetic_Person, backup_manifest)."""

from __future__ import annotations

import dataclasses

import pytest

from engine.core import persons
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
    persons.configure(tmp_path / "data", legacy=False)
    settings, titles = _round_trip(tmp_path / "data")
    assert titles == ["before the backup"]
    assert settings.paths.conversations_file == settings.paths.database_file          # one file: the data folder's
    assert not (tmp_path / "data" / persons.ROOT).exists()


@pytest.mark.parametrize("legacy", [True])
def test_with_the_switch_on_her_folder_s_conversations_come_back_too(tmp_path, legacy):
    data = tmp_path / "data"
    persons.create(data, dataclasses.replace(persons.default(persons.MAIN), born="2026-11-21"))
    persons.configure(data, legacy=legacy)
    try:
        settings, titles = _round_trip(data)
        assert titles == ["before the backup"]
        assert persons.ROOT in settings.paths.conversations_file.parts               # her own folder's file
    finally:
        persons.configure(data, legacy=False)
