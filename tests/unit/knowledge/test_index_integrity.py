"""
The owner's findings of 2026-12-19 on the document index (engine/knowledge/index_build.py), each reproduced first:

  CRIT-10  a price of 110 EUR was indexed while the file already said 280 EUR, and the next scan thought it current:
           a stable version is indexed (fingerprint before and after the read), with the fingerprint of what was read;
  CRIT-11  a SQLite error while inserting the new chunks left the document with no index: the old chunks go only in
           the transaction that inserts and checks the new ones;
  CRIT-12  a scan cut by a lowered file limit removed a document still on disk: only a complete scan removes, and
           only what it verified absent.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from engine.core.settings import KnowledgeSettings
from engine.knowledge import index_build
from engine.knowledge.index_model import file_hash
from engine.knowledge.knowledge_index import KnowledgeIndex
from engine.storage.database import Database


FILLER = ("The document describes the terms agreed with the supplier, the dates of the payments and the people "
          "to contact for each question about the service. ") * 3


class Embedder:
    def __init__(self):
        self.calls = 0

    async def embed(self, model, texts):
        self.calls += 1
        return [[1.0, float(len(text) % 7), 0.5] for text in texts]


def make_index(tmp_path: Path) -> tuple[KnowledgeIndex, Database]:
    database = Database(tmp_path / "db.sqlite3")
    return KnowledgeIndex(database, Embedder(), "fake-embed", [],
                          options=KnowledgeSettings(reranker="off", ocr="off")), database


def texts(database: Database) -> list[str]:
    return [row["text"] for row in database.query(
        "SELECT c.text FROM knowledge_chunks c JOIN knowledge_files f ON f.id = c.file_id ORDER BY f.path, c.chunk_index")]


def paths(database: Database) -> set[str]:
    return {Path(row["path"]).name for row in database.query("SELECT path FROM knowledge_files")}


def later(path: Path, seconds: float) -> None:
    stamp = path.stat().st_mtime + seconds
    os.utime(path, (stamp, stamp))


# --------------------------------------------------------------------------- #
# CRIT-10
# --------------------------------------------------------------------------- #

def test_a_file_changed_while_it_is_read_is_indexed_in_its_new_version(tmp_path, monkeypatch):
    folder = tmp_path / "docs"
    folder.mkdir()
    offer = folder / "offer.md"
    offer.write_text("# Offer\n\nThe price of the service is 110 EUR per month.\n" + FILLER, encoding="utf-8")
    index, database = make_index(tmp_path)
    real, reads = index_build.load_document_full, []

    def read_then_the_owner_saves(path):
        document = real(path)
        reads.append(path)
        if len(reads) == 1:                         # the owner saves the new price while the old text is being read
            offer.write_text("# Offer\n\nThe price of the service is 280 EUR per month.\n" + FILLER, encoding="utf-8")
            later(offer, 5)
        return document

    monkeypatch.setattr(index_build, "load_document_full", read_then_the_owner_saves)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        assert any("280 EUR" in text for text in texts(database))
        assert not any("110 EUR" in text for text in texts(database))
        (row,) = database.query("SELECT mtime, size, content_hash FROM knowledge_files")
        assert row["mtime"] == offer.stat().st_mtime and row["size"] == offer.stat().st_size
        assert row["content_hash"] == file_hash(offer)
        again = asyncio.run(index.index_source(source["id"]))
        assert again["updated"] == 0                # the stored fingerprint is the indexed version's: current
    finally:
        database.close()


def test_a_file_that_never_stops_changing_keeps_its_previous_index(tmp_path, monkeypatch):
    folder = tmp_path / "docs"
    folder.mkdir()
    log = folder / "notes.md"
    log.write_text("# Notes\n\nfirst version of the notes\n" + FILLER, encoding="utf-8")
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        real, counter = index_build.load_document_full, [0]

        def always_changing(path):
            document = real(path)
            counter[0] += 1
            log.write_text(f"# Notes\n\nversion {counter[0]} of the notes\n" + FILLER, encoding="utf-8")
            later(log, counter[0] * 3)
            return document

        monkeypatch.setattr(index_build, "load_document_full", always_changing)
        log.write_text("# Notes\n\nsecond version of the notes\n" + FILLER, encoding="utf-8")
        later(log, 1)
        result = asyncio.run(index.index_source(source["id"]))
        assert texts(database) and "first version" in texts(database)[0]     # the old index kept, not a torn one
        assert result["report"].get("failed") == 1                          # said, and read again next time
        (report,) = database.query("SELECT detail FROM knowledge_import_reports WHERE path = ?", (str(log),))
        assert "changing" in report["detail"]
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# CRIT-11
# --------------------------------------------------------------------------- #

def test_a_failed_reindex_keeps_the_old_index_of_the_document(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    contract = folder / "contract.md"
    contract.write_text("# Contract\n\nThe alpha clause says the rent is due on the first day.\n" + FILLER, encoding="utf-8")
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        before = texts(database)
        assert any("alpha clause" in text for text in before)
        with database.transaction() as conn:          # a real SQLite error while the new chunks are inserted
            conn.execute("CREATE TEMP TRIGGER fail_insert BEFORE INSERT ON main.knowledge_chunks "
                         "WHEN new.text LIKE '%beta clause%' BEGIN SELECT RAISE(ABORT, 'disk I/O error'); END")
        contract.write_text("# Contract\n\nThe beta clause says the rent is due on the fifth day.\n" + FILLER, encoding="utf-8")
        later(contract, 5)
        result = asyncio.run(index.index_source(source["id"]))
        assert texts(database) == before                                     # the old version still answers
        assert paths(database) == {"contract.md"} and result["files"] == 1
        with database.transaction() as conn:
            conn.execute("DROP TRIGGER temp.fail_insert")
        asyncio.run(index.index_source(source["id"]))                        # retried at the next scan
        assert any("beta clause" in text for text in texts(database))
        assert not any("alpha clause" in text for text in texts(database))
    finally:
        database.close()


# --------------------------------------------------------------------------- #
# CRIT-12
# --------------------------------------------------------------------------- #

def _three_files(folder: Path) -> None:
    for name in ("a.md", "b.md", "c.md"):
        (folder / name).write_text(f"# {name}\n\nThe text of document {name} about the garden.\n" + FILLER, encoding="utf-8")


def test_a_scan_cut_by_the_file_limit_never_removes_a_document_on_disk(tmp_path, monkeypatch):
    folder = tmp_path / "docs"
    folder.mkdir()
    _three_files(folder)
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        assert paths(database) == {"a.md", "b.md", "c.md"}
        monkeypatch.setattr(index_build, "MAX_FILES_PER_SOURCE", 1)          # the owner lowers the scan limit
        result = asyncio.run(index.index_source(source["id"]))
        assert paths(database) == {"a.md", "b.md", "c.md"}
        assert result["removed"] == 0 and result["scan"] == "partial"
    finally:
        database.close()


def test_an_unreadable_subfolder_never_removes_its_documents(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    folder = tmp_path / "docs"
    (folder / "private").mkdir(parents=True)
    _three_files(folder)
    (folder / "private" / "d.md").write_text("# d\n\nThe text of document d about the garden.\n" + FILLER, encoding="utf-8")
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        assert "d.md" in paths(database)
        (folder / "private").chmod(0)                # a permission change, an unmounted sub-share
        try:
            result = asyncio.run(index.index_source(source["id"]))
        finally:
            (folder / "private").chmod(0o755)
        assert "d.md" in paths(database) and result["scan"] == "unreachable"
    finally:
        database.close()


def test_a_complete_scan_still_removes_a_deleted_document(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    _three_files(folder)
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        (folder / "b.md").unlink()
        result = asyncio.run(index.index_source(source["id"]))
        assert paths(database) == {"a.md", "c.md"} and result["removed"] == 1 and result["scan"] == "complete"
    finally:
        database.close()


def test_a_file_that_appears_again_before_the_removal_is_kept(tmp_path, monkeypatch):
    """Verified absence: a file the walk did not see (renamed away and back by a sync tool) is checked on disk again
    before its index goes."""
    folder = tmp_path / "docs"
    folder.mkdir()
    _three_files(folder)
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        real = index_build.IndexingMixin._candidate_files

        def walk_while_b_is_away(self, root, *rest):
            hidden = folder / "b.md"
            moved = hidden.rename(tmp_path / "b.md")
            try:
                return real(self, root, *rest)
            finally:
                moved.rename(hidden)

        monkeypatch.setattr(index_build.IndexingMixin, "_candidate_files", walk_while_b_is_away)
        asyncio.run(index.index_source(source["id"]))
        assert paths(database) == {"a.md", "b.md", "c.md"}
    finally:
        database.close()



def test_a_walk_interrupted_by_a_chat_turn_never_removes(tmp_path):
    folder = tmp_path / "docs"
    for sub in ("one", "two"):
        (folder / sub).mkdir(parents=True)
        _three_files(folder / sub)
    index, database = make_index(tmp_path)
    try:
        source = index.add_source(str(folder), None)
        asyncio.run(index.index_source(source["id"]))
        assert len(database.query("SELECT id FROM knowledge_files")) == 6
        index.residency = type("Busy", (), {"turn_active": True})()     # a chat turn starts during the walk
        result = asyncio.run(index.index_source(source["id"], background=True))
        assert result["scan"] == "interrupted" and result["removed"] == 0
        assert len(database.query("SELECT id FROM knowledge_files")) == 6
    finally:
        database.close()
