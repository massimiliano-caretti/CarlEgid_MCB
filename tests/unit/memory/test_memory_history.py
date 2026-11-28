"""
P32: the history of the long-term memories (engine/memory/long_term_memory/history.py).

  - every change keeps a version with its action and who / what made it; a change of nothing adds none
  - a memory written before the history began gets its state then ("earlier") at its first change
  - restore: an older version comes back (a deleted memory with the same id), recorded as a version itself
  - per user: another user's memory has no history to read or restore
  - bounded: the newest versions per memory, the newest deleted memories per user (the rest dropped, logged)
  - a person table: with her file attached, the history lives in it, beside her memories
  - the real writers name themselves: the remember / forget tools, the correction learner, a proposal saved
"""

from __future__ import annotations

import asyncio

import pytest

from engine.memory.long_term_memory import LongTermMemory, history
from engine.memory.long_term_memory.history import word_diff
from engine.storage.database import Database


def run(coro):
    return asyncio.run(coro)


class FakeEmbeddings:
    async def embed(self, model, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 16
            for word in text.lower().split():
                vector[sum(map(ord, word)) % 16] += 1.0
            vectors.append(vector)
        return vectors


@pytest.fixture
def memory(tmp_path):
    database = Database(tmp_path / "main.sqlite3")
    store = LongTermMemory(database, FakeEmbeddings(), "embed")
    yield store
    database.close()


def _trail(store, memory_id, user_id=None):
    return [(v["version"], v["action"], v["actor"]) for v in store.history.versions(memory_id, user_id)][::-1]


def test_every_change_keeps_a_version_with_its_actor(memory):
    saved = run(memory.save("The user lives in Turin.", "Lives in Turin", "user", name="home", actor="extractor",
                            confirmed=False))
    run(memory.save("The user lives in Milan.", "Lives in Milan", "user", name="home", actor="remember_tool"))
    memory.confirm(saved["id"])                                       # already confirmed by the explicit save
    memory.update(saved["id"], content="The user lives in Milan.")    # the same text: no new version
    run(memory.update_and_reembed(saved["id"], actor="user", description="Lives in Milan, Italy",
                                  review_at="2020-01-01"))
    memory.keep(saved["id"])                                          # overdue: no review date any more
    memory.delete(saved["id"], actor="user")
    assert _trail(memory, saved["id"]) == [(1, "created", "extractor"), (2, "updated", "remember_tool"),
                                           (3, "edited", "user"), (4, "kept", "user"), (5, "deleted", "user")]
    first = memory.history.version(saved["id"], 1, None)
    assert first["content"] == "The user lives in Turin." and first["confirmed"] == 0
    assert memory.history.deleted(None)[0]["memory_id"] == saved["id"]


def test_a_memory_of_before_gets_its_state_then_first(memory):
    with memory.database.transaction() as conn:
        conn.execute("INSERT INTO memories (id, name, type, description, content, user_id, created_at, updated_at) "
                     "VALUES ('old', 'old-fact', 'user', 'Old', 'Written long ago.', NULL, '2025-01-01', '2025-02-01')")
    memory.update("old", content="Rewritten.", actor="user")
    versions = memory.history.versions("old", None)
    assert [(v["action"], v["actor"]) for v in versions] == [("edited", "user"), ("earlier", "earlier")]
    assert versions[1]["content"] == "Written long ago." and versions[1]["created_at"] == "2025-02-01"


def test_restore_brings_back_an_older_version_and_a_deleted_memory(memory):
    saved = run(memory.save("Likes tea.", "Drinks tea", "user", name="drink", user_id="u1", actor="user"))
    run(memory.update_and_reembed(saved["id"], actor="user", content="Likes green tea.", review_at="2030-01-01"))
    restored = run(memory.restore(saved["id"], 1, "u1"))
    assert restored["content"] == "Likes tea." and restored["review_at"] == saved["review_at"]
    assert _trail(memory, saved["id"], "u1")[-1] == (3, "restored", "user")
    assert memory.history.versions(saved["id"], "u1")[0]["detail"] == "from version 1"
    memory.delete(saved["id"], "u1", actor="remember_tool", action="forgotten")
    assert memory.get(saved["id"]) is None
    back = run(memory.restore(saved["id"], 2, "u1"))
    assert back["id"] == saved["id"] and back["content"] == "Likes green tea." and back["user_id"] == "u1"
    assert back["created_at"] == saved["created_at"]
    assert run(memory.search("green tea", user_id="u1"))[0]["id"] == saved["id"]       # searchable again
    assert memory.history.deleted("u1") == []


def test_a_restored_name_never_takes_another_memory_s(memory):
    saved = run(memory.save("Fact one.", "One", "user", name="fact"))
    memory.delete(saved["id"])
    run(memory.save("Another fact.", "Another", "reference", name="fact", semantic_dedup=False))
    back = run(memory.restore(saved["id"], 1, None))
    assert back["name"] != "fact" and back["name"].startswith("fact")


def test_another_user_s_history_is_never_read_nor_restored(memory):
    saved = run(memory.save("Secret.", "Secret", "user", user_id="alice"))
    run(memory.update_and_reembed(saved["id"], content="Secret, changed."))
    assert memory.history.versions(saved["id"], "bob") == []
    assert memory.history.compare(saved["id"], 1, 2, "bob") is None
    assert run(memory.restore(saved["id"], 1, "bob")) is None
    assert memory.get(saved["id"])["content"] == "Secret, changed."


def test_the_history_is_bounded(memory, monkeypatch):
    monkeypatch.setattr(history, "MAX_VERSIONS_PER_MEMORY", 3)
    monkeypatch.setattr(history, "MAX_DELETED_KEPT", 2)
    saved = run(memory.save("Version 0.", "Counter", "user", name="counter"))
    for number in range(1, 6):
        memory.update(saved["id"], content=f"Version {number}.")
    assert [v["version"] for v in memory.history.versions(saved["id"], None)] == [6, 5, 4]
    gone = [run(memory.save(f"Deleted fact {n}.", f"Gone {n}", "reference", name=f"gone-{n}", semantic_dedup=False))
            for n in range(3)]
    for item in gone:
        memory.delete(item["id"])
    kept = {row["memory_id"] for row in memory.history.deleted(None)}
    assert kept == {gone[1]["id"], gone[2]["id"]}                     # the oldest deletion's history dropped
    assert memory.history.versions(saved["id"], None)                 # a live memory's history is never dropped


def test_compare_gives_the_changed_fields_and_the_words():
    runs = word_diff("The user likes tea.", "The user likes green tea!")
    assert {"op": "insert", "text": "green "} in runs and {"op": "delete", "text": "."} in runs
    assert "".join(r["text"] for r in runs if r["op"] != "insert") == "The user likes tea."
    assert "".join(r["text"] for r in runs if r["op"] != "delete") == "The user likes green tea!"


def test_compare_of_two_versions(memory):
    saved = run(memory.save("Uses Linux.", "OS", "user", name="os"))
    run(memory.update_and_reembed(saved["id"], content="Uses Linux and macOS.", type="reference"))
    comparison = memory.history.compare(saved["id"], 1, 2, None)
    assert comparison["changed"] == ["type", "content"]
    assert {"op": "insert", "text": " and macOS"} in comparison["content"]


def test_the_history_lives_in_the_person_s_file(tmp_path):
    database = Database(tmp_path / "main.sqlite3", tmp_path / "person" / "conversations.sqlite3")
    try:
        names = {row[0] for row in database.query("SELECT name FROM person.sqlite_master")}
        assert {"memory_versions", "idx_memory_versions_user"} <= names
        assert not database.query("SELECT 1 FROM main.sqlite_master WHERE name = 'memory_versions'")
        store = LongTermMemory(database, FakeEmbeddings(), "embed")
        saved = run(store.save("Her fact.", "Hers", "user"))
        assert _trail(store, saved["id"]) == [(1, "created", "engine")]
    finally:
        database.close()


def test_account_deletion_removes_the_history():
    from engine.security.auth.account_cleanup import PERSONAL_TABLES

    assert "memory_versions" in PERSONAL_TABLES


def test_the_real_writers_name_themselves(services):
    from engine.memory.correction_learner.rules import save_feedback
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.memory import ForgetTool, RememberTool

    async def embed(model, texts):
        return await FakeEmbeddings().embed(model, texts)
    services.ollama.embed = embed
    store = services.long_term_memory
    chat = services.conversations.create_conversation()

    async def emit(_event):
        return None
    context = ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit)
    run(RememberTool().run({"description": "Likes trains", "content": "The user likes trains.", "name": "trains"},
                             context))
    trains = store.get_by_name("trains")
    run(ForgetTool().run({"name": "trains"}, context))
    assert _trail(store, trains["id"]) == [(1, "created", "remember_tool"), (2, "forgotten", "remember_tool")]
    learned = run(save_feedback(store, "Answer in English", "Answer in English.", None, chat["id"]))
    proposed = run(save_feedback(store, "Never use tables", "Never use tables.", None, chat["id"], actor="proposal"))
    assert _trail(store, learned.memory["id"]) == [(1, "created", "correction")]
    assert _trail(store, proposed.memory["id"]) == [(1, "created", "proposal")]
