"""
The readable memory copy (data/memory) removes or rewrites only the files CarlEgid wrote: a file the user put in
the folder is never deleted nor overwritten, even when its name looks like a memory.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.memory.long_term_memory import MIRROR_MANIFEST_NAME, LongTermMemory
from engine.storage.database import Database


class FakeEmbeddings:
    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        return [[float(len(text) % 7 + 1), 1.0, float(sum(map(ord, text)) % 11)] for text in texts]


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "carlegid.db")
    yield db
    db.close()


def make(database, folder):
    return LongTermMemory(database, FakeEmbeddings(), "fake", folder)


def test_user_files_survive_the_cleanup(database, tmp_path):
    folder = tmp_path / "memory"
    memory = make(database, folder)
    asyncio.run(memory.save("one fact", "first", name="one", user_id=None))
    asyncio.run(memory.save("two fact", "second", name="two", user_id=None))
    memory.flush_mirror()
    assert json.loads((folder / MIRROR_MANIFEST_NAME).read_text()) == ["one.md", "two.md"]
    (folder / "my-notes.md").write_text("notes of the user", encoding="utf-8")
    memory.delete("two")
    memory.flush_mirror()
    assert not (folder / "two.md").exists()                         # CarlEgid's copy of a deleted memory
    assert (folder / "my-notes.md").read_text() == "notes of the user"
    assert json.loads((folder / MIRROR_MANIFEST_NAME).read_text()) == ["one.md"]


def test_user_file_with_a_memory_name_is_not_overwritten(database, tmp_path):
    folder = tmp_path / "memory"
    folder.mkdir()
    (folder / "plans.md").write_text("my own plans", encoding="utf-8")
    memory = make(database, folder)
    asyncio.run(memory.save("a fact", "desc", name="plans", user_id=None))
    memory.flush_mirror()
    assert (folder / "plans.md").read_text() == "my own plans"
    memory.delete("plans")
    memory.flush_mirror()
    assert (folder / "plans.md").read_text() == "my own plans"


def test_copies_of_older_versions_are_recognised_without_manifest(database, tmp_path):
    folder = tmp_path / "memory"
    folder.mkdir()
    # Written by a version without the manifest: the exact header CarlEgid writes
    (folder / "old.md").write_text("---\nname: old\ndescription: d\ntype: user\nupdated_at: 2026-01-01\n---\n\nx\n",
                                   encoding="utf-8")
    (folder / "lookalike.md").write_text("---\nname: something-else\n---\n", encoding="utf-8")
    memory = make(database, folder)
    asyncio.run(memory.save("a fact", "desc", name="kept", user_id=None))
    memory.flush_mirror()
    assert not (folder / "old.md").exists()
    assert (folder / "lookalike.md").exists()
    assert (folder / "kept.md").exists()


def test_unreadable_manifest_keeps_unknown_files(database, tmp_path):
    folder = tmp_path / "memory"
    memory = make(database, folder)
    asyncio.run(memory.save("a fact", "desc", name="kept", user_id=None))
    memory.flush_mirror()
    (folder / MIRROR_MANIFEST_NAME).write_text("{broken", encoding="utf-8")
    (folder / "user.md").write_text("mine", encoding="utf-8")
    memory.delete("kept")
    memory.flush_mirror()
    assert (folder / "user.md").read_text() == "mine"
    assert not (folder / "kept.md").exists()          # recognised by its header
