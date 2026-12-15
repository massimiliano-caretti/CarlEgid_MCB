"""
RG-5, the memories as readable files both ways (engine/memory/long_term_memory/files.py, memory.memory_files): the
first sync writes every memory and the index, a hand edit changes what the next search recalls, a new file is a new
memory, a file deleted by hand is asked once (never a silent deletion), a deleted memory takes only its untouched file,
and 2,000 memories sync in well under 2 s.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from engine.memory.long_term_memory import LongTermMemory
from engine.memory.long_term_memory import files as memory_files
from engine.memory.long_term_memory.files import INDEX_NAME, KIND_FILE_DELETED, STATE_NAME, MemoryFiles
from engine.memory.proposals import CONFIRMED, DISMISSED, PENDING, WITHDRAWN, ProposalStore
from engine.storage.database import Database


class NoEmbeddings:
    """Ollama away: the memories are found by the text search (what a hand edit must change)."""

    def __init__(self):
        self.calls = 0

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        raise ConnectionError("no embedding model in the tests")


@pytest.fixture
def setup(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    memory = LongTermMemory(database, NoEmbeddings(), "fake")
    proposals = ProposalStore(tmp_path / "proposals.json")
    memory.files = MemoryFiles(memory, tmp_path / "data", debounce_s=0, proposals=lambda: proposals)
    yield SimpleNamespace(memory=memory, files=memory.files, proposals=proposals,
                          folder=memory_files.folder_of(tmp_path / "data", None), database=database)
    database.close()


def run(coroutine):
    return asyncio.run(coroutine)


def save(memory, name, content, description, memory_type="user"):
    return run(memory.save(content, description, memory_type, name=name, user_id=None))


def touch_later(path):
    """A hand edit within the same clock tick still changes the recorded stat (size or mtime)."""
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))


# --------------------------------------------------------------------------------------------------------------------
# The format
# --------------------------------------------------------------------------------------------------------------------

def test_file_text_round_trips_and_parse_is_lenient():
    memory = {"name": "coffee", "type": "feedback", "description": "Coffee\nwithout sugar", "content": "No sugar.\n",
              "created_at": "2026-12-01T10:00:00", "updated_at": "2026-12-02T10:00:00"}
    text = memory_files.file_text(memory)
    assert text.startswith("---\nname: coffee\ntype: feedback\ndescription: Coffee without sugar\n"
                           "created: 2026-12-01T10:00:00\nupdated: 2026-12-02T10:00:00\n---\n\nNo sugar.\n")
    assert memory_files.parse(text, "coffee") == {"name": "coffee", "type": "feedback",
                                                  "description": "Coffee without sugar", "content": "No sugar."}
    plain = memory_files.parse("# My bike\n\nIt is blue, see [[garage]].", "My Bike")
    assert plain == {"name": "my-bike", "type": "user", "description": "My bike",
                     "content": "# My bike\n\nIt is blue, see [[garage]]."}
    assert memory_files.parse('---\ntype: "nonsense"\ndescription: \'x\'\n---\nbody', "a")["type"] == "user"
    assert memory_files.parse("   \n", "empty") is None
    assert memory_files.linked_names("[[Garage]] and [[bike|my bike]] and [[garage#where]]") == ["garage", "bike"]


def test_the_folder_is_the_accounts_own(tmp_path):
    assert memory_files.folder_of(tmp_path, None) == tmp_path / "CARLEGID_SYSTEM" / "memory_files"
    folder = memory_files.folder_of(tmp_path, "0123456789abcdef0123456789abcdef")
    assert folder.name == "memory_files" and folder.parent.parent.name == "accounts"


# --------------------------------------------------------------------------------------------------------------------
# Database -> files
# --------------------------------------------------------------------------------------------------------------------

def test_first_sync_writes_every_memory_and_the_index_then_nothing(setup):
    save(setup.memory, "coffee", "The user takes coffee without sugar.", "Coffee without sugar")
    save(setup.memory, "bike", "The user's bike is blue.", "Blue bike")
    report = run(setup.files.sync(None, force=True))
    assert report.written == 2
    assert sorted(p.name for p in setup.folder.glob("*.md")) == [INDEX_NAME, "bike.md", "coffee.md"]
    index = (setup.folder / INDEX_NAME).read_text(encoding="utf-8")
    assert "- [[coffee]] — [user] Coffee without sugar" in index and "- [[bike]] — [user] Blue bike" in index
    assert set(json.loads((setup.folder / STATE_NAME).read_text())["files"]) == {"bike.md", "coffee.md"}
    before = {p.name: p.stat().st_mtime_ns for p in setup.folder.glob("*.md")}
    assert not run(setup.files.sync(None, force=True))                       # idempotent: nothing written again
    assert {p.name: p.stat().st_mtime_ns for p in setup.folder.glob("*.md")} == before


def test_a_database_edit_rewrites_the_file_and_a_deleted_memory_takes_its_file(setup):
    saved = save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    save(setup.memory, "tea", "Green tea.", "Tea")
    run(setup.files.sync(None, force=True))
    setup.memory.update(saved["id"], content="Coffee with a little milk.")
    assert run(setup.files.sync(None, force=True)).written == 1
    assert "with a little milk" in (setup.folder / "coffee.md").read_text()
    setup.memory.confirm(saved["id"])                                       # nothing the file says changed
    mtime = (setup.folder / "coffee.md").stat().st_mtime_ns
    assert not run(setup.files.sync(None, force=True))
    assert (setup.folder / "coffee.md").stat().st_mtime_ns == mtime
    setup.memory.delete("tea")
    assert run(setup.files.sync(None, force=True)).removed == 1
    assert not (setup.folder / "tea.md").exists()
    assert "[[tea]]" not in (setup.folder / INDEX_NAME).read_text()


def test_a_users_empty_file_with_a_memorys_name_is_never_overwritten(setup):
    setup.folder.mkdir(parents=True)
    (setup.folder / "coffee.md").write_text("", encoding="utf-8")
    save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    assert (setup.folder / "coffee.md").read_text() == ""
    assert (setup.folder / "coffee-2.md").read_text().startswith("---\nname: coffee\n")


# --------------------------------------------------------------------------------------------------------------------
# Files -> database
# --------------------------------------------------------------------------------------------------------------------

def test_a_hand_edit_changes_what_the_next_search_recalls(setup):
    saved = save(setup.memory, "pet", "The user has a cat named Miso.", "The user's pet")
    run(setup.files.sync(None, force=True))
    assert run(setup.memory.search("zebra", user_id=None)) == []
    path = setup.folder / "pet.md"
    path.write_text(path.read_text().replace("a cat named Miso", "a zebra named Stripes")
                    .replace("type: user", "type: project"), encoding="utf-8")
    touch_later(path)
    found = run(setup.memory.search("zebra", user_id=None))                 # the search syncs first
    assert [m["id"] for m in found] == [saved["id"]]
    assert found[0]["content"] == "The user has a zebra named Stripes." and found[0]["type"] == "project"
    versions = setup.memory.history.versions(saved["id"], None)
    assert versions[0]["action"] == "edited" and versions[0]["actor"] == "user"
    text = path.read_text()
    assert "zebra named Stripes" in text and "type: project" in text      # the user's file as he wrote it
    assert not run(setup.files.sync(None, force=True))                     # recorded: no ping-pong


def test_a_new_file_is_a_new_memory_and_a_copy_never_overwrites_another(setup):
    save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    setup.folder.joinpath("Garden Plan.md").write_text("Tomatoes in April, see [[coffee]].", encoding="utf-8")
    setup.folder.joinpath("coffee copy.md").write_text(
        (setup.folder / "coffee.md").read_text().replace("without sugar.", "with honey."), encoding="utf-8")
    report = run(setup.files.sync(None, force=True))
    assert report.created == 2
    garden = setup.memory.get_by_name("garden-plan")
    assert garden["content"] == "Tomatoes in April, see [[coffee]]." and garden["description"] == "Tomatoes in April, see [[coffee]]."
    assert setup.memory.get_by_name("coffee")["content"] == "Coffee without sugar."
    assert setup.memory.get_by_name("coffee-copy")["content"] == "Coffee with honey."
    assert not setup.folder.joinpath("garden-plan.md").exists()             # the user's file is the memory's file
    assert not run(setup.files.sync(None, force=True))


def test_a_lost_record_is_rebuilt_without_touching_the_memories(setup):
    save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    (setup.folder / STATE_NAME).unlink()
    report = run(setup.files.sync(None, force=True))
    assert report.created == report.edited == report.written == 0
    assert len(setup.memory.list_all(None)) == 1
    assert "coffee.md" in json.loads((setup.folder / STATE_NAME).read_text())["files"]


# --------------------------------------------------------------------------------------------------------------------
# A file deleted by hand: asked once
# --------------------------------------------------------------------------------------------------------------------

def test_a_deleted_file_asks_once_and_delete_removes_the_memory(setup):
    saved = save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    (setup.folder / "coffee.md").unlink()
    assert run(setup.files.sync(None, force=True)).asked == 1
    assert not run(setup.files.sync(None, force=True))                     # asked once
    pending = setup.proposals.list(None, PENDING, KIND_FILE_DELETED)
    assert len(pending) == 1 and pending[0]["memory_id"] == saved["id"] and pending[0]["text"] == "coffee: Coffee"
    assert setup.memory.get(saved["id"]) is not None                       # never removed without the answer
    assert not (setup.folder / "coffee.md").exists()
    services = SimpleNamespace(proposals=setup.proposals, long_term_memory=setup.memory)
    assert memory_files.confirm_file_deletion(services, pending[0]["id"], None)["status"] == CONFIRMED
    assert setup.memory.get(saved["id"]) is None
    run(setup.files.sync(None, force=True))
    assert json.loads((setup.folder / STATE_NAME).read_text())["files"] == {}
    with pytest.raises(memory_files.FileDeletionError):
        memory_files.confirm_file_deletion(services, pending[0]["id"], None)


def test_dismiss_writes_the_file_again_and_putting_it_back_withdraws_the_question(setup):
    save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    path = setup.folder / "coffee.md"
    text = path.read_text()
    path.unlink()
    run(setup.files.sync(None, force=True))
    first = setup.proposals.list(None, PENDING, KIND_FILE_DELETED)[0]
    setup.proposals.resolve(first["id"], DISMISSED)
    assert run(setup.files.sync(None, force=True)).restored == 1
    assert path.read_text() == text
    path.unlink()
    run(setup.files.sync(None, force=True))
    second = setup.proposals.list(None, PENDING, KIND_FILE_DELETED)[0]
    path.write_text(text, encoding="utf-8")                               # put back from the bin
    run(setup.files.sync(None, force=True))
    assert setup.proposals.get(second["id"])["status"] == WITHDRAWN
    assert setup.memory.get_by_name("coffee") is not None


def test_without_a_proposal_store_the_file_comes_back(tmp_path):
    database = Database(tmp_path / "carlegid.db")
    try:
        memory = LongTermMemory(database, NoEmbeddings(), "fake")
        memory.files = MemoryFiles(memory, tmp_path / "data", debounce_s=0)
        save(memory, "coffee", "Coffee without sugar.", "Coffee")
        run(memory.files.sync(None, force=True))
        path = memory_files.folder_of(tmp_path / "data", None) / "coffee.md"
        path.unlink()
        assert run(memory.files.sync(None, force=True)).restored == 1 and path.exists()
    finally:
        database.close()


# --------------------------------------------------------------------------------------------------------------------
# The lazy watcher
# --------------------------------------------------------------------------------------------------------------------

def test_off_by_default_and_the_debounce_skips_a_second_check(setup, tmp_path):
    database = Database(tmp_path / "other.db")
    try:
        assert LongTermMemory(database, NoEmbeddings(), "fake").files is None
    finally:
        database.close()
    setup.files.debounce_s = 60

    async def twice():
        return await setup.files.sync(None), await setup.files.sync(None)

    first, second = run(twice())
    assert first is not None and second is None


def test_a_change_of_the_database_is_written_after_the_debounce(setup):
    async def scenario():
        setup.files.debounce_s = 0.05
        save_task = setup.memory.save("Coffee without sugar.", "Coffee", name="coffee", user_id=None)
        await save_task
        assert not (setup.folder / "coffee.md").exists()                 # not at once: debounced
        await asyncio.sleep(0.3)
        return (setup.folder / "coffee.md").exists()

    assert run(scenario())


def test_install_wires_the_engines_memory(tmp_path):
    memory = SimpleNamespace(files=None)
    settings = SimpleNamespace(memory=SimpleNamespace(memory_files_debounce_s=2.5),
                               paths=SimpleNamespace(data_dir=tmp_path))
    installed = memory_files.install(SimpleNamespace(settings=settings, long_term_memory=memory))
    assert memory.files is installed and installed.debounce_s == 2.5


# --------------------------------------------------------------------------------------------------------------------
# 2,000 memories
# --------------------------------------------------------------------------------------------------------------------

def test_two_thousand_memories_sync_well_under_two_seconds(setup):
    now = "2026-12-15T10:00:00"
    with setup.database.transaction() as conn:
        conn.executemany(
            """INSERT INTO memories (id, name, type, description, content, user_id, created_at, updated_at)
               VALUES (?, ?, 'user', ?, ?, NULL, ?, ?)""",
            [(f"id{i:05d}", f"fact-{i:05d}", f"Fact number {i}", f"The user said fact {i}. " * 8, now, now)
             for i in range(2000)])
    started = time.perf_counter()
    first = setup.files.scan(None)
    first_s = time.perf_counter() - started
    started = time.perf_counter()
    again = setup.files.scan(None)
    again_s = time.perf_counter() - started
    path = setup.folder / "fact-01000.md"
    path.write_text(path.read_text().replace("fact 1000.", "fact one thousand."), encoding="utf-8")
    touch_later(path)
    started = time.perf_counter()
    report = run(setup.files.sync(None, force=True))
    edit_s = time.perf_counter() - started
    print(f"\n2,000 memories: first sync {first_s:.3f} s, unchanged {again_s:.3f} s, one hand edit {edit_s:.3f} s")
    assert first.written == 2000 and not again and report.edited == 1
    assert "fact one thousand" in setup.memory.get("id01000")["content"]
    assert first_s < 2.0 and again_s < 2.0 and edit_s < 2.0


# --------------------------------------------------------------------------------------------------------------------
# Through the real engine: the memory panel and the card
# --------------------------------------------------------------------------------------------------------------------

def test_the_panel_shows_a_hand_edit_and_the_card_deletes_the_memory(isolated_settings):
    from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

    with _client() as client:
        services = client.app.state.services
        assert services.long_term_memory.files is None                        # off by default
        installed = memory_files.install(services)
        installed.debounce_s = 0

        async def embed(model, texts):
            return [[float(len(text) % 7 + 1), 1.0, float(text.count(" ") + 1)] for text in texts]
        services.ollama.embed = embed
        created = _ok(client.post("/api/memory", json={"content": "Uses Linux.", "description": "OS", "type": "user"}))
        _ok(client.get("/api/memory"))
        [path] = [p for p in services.settings.paths.data_dir.rglob("memory_files/*.md") if p.name != INDEX_NAME]
        path.write_text(path.read_text(encoding="utf-8").replace("Uses Linux.", "Uses FreeBSD."), encoding="utf-8")
        touch_later(path)
        listed = _ok(client.get("/api/memory"))
        assert [(m["id"], m["content"]) for m in listed] == [(created["id"], "Uses FreeBSD.")]
        path.unlink()
        assert len(_ok(client.get("/api/memory"))) == 1                       # asked, not deleted
        [card] = _ok(client.get("/api/proposals", params={"kind": KIND_FILE_DELETED}))
        assert card["memory_id"] == created["id"]
        assert _ok(client.post(f"/api/proposals/{card['id']}/confirm", json={}))["status"] == CONFIRMED
        assert _ok(client.get("/api/memory")) == []
        assert client.post(f"/api/proposals/{card['id']}/confirm", json={}).status_code == 409


def test_a_file_renamed_by_hand_stays_the_memorys_file_and_asks_nothing(setup):
    saved = save(setup.memory, "coffee", "Coffee without sugar.", "Coffee")
    run(setup.files.sync(None, force=True))
    (setup.folder / "coffee.md").rename(setup.folder / "Morning coffee.md")
    report = run(setup.files.sync(None, force=True))
    assert report.asked == 0 and report.created == 0 and setup.proposals.list(None, PENDING, KIND_FILE_DELETED) == []
    assert set(json.loads((setup.folder / STATE_NAME).read_text())["files"]) == {"Morning coffee.md"}
    assert [m["id"] for m in setup.memory.list_all(None)] == [saved["id"]]
    assert "[[Morning coffee]]" in (setup.folder / INDEX_NAME).read_text()
    assert not run(setup.files.sync(None, force=True)) and not (setup.folder / "coffee.md").exists()
