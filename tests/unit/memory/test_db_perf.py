"""
Database and I/O performance changes: they must not change any result.

  - message cache of ConversationStore coherent on every write path (two users, two chats);
  - stable memory index (recalls do not reorder it; the extractor's lookups do not count as uses);
  - numpy similarity of memories/skills equal to the earlier pure-Python computation;
  - new indexes present; recall of pending exchanges in one query with the same result;
  - incremental, debounced memory mirror with exactly the files of a full rewrite;
  - one pooled HTTP client for Ollama, /api/ps cached, closed at shutdown;
  - lazy restore points, still undoable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
from pathlib import Path

import httpx
import pytest

from engine.storage.conversation_store import ConversationStore, _message_to_dict
from engine.storage.database import Database


@pytest.fixture()
def database(tmp_path):
    db = Database(tmp_path / "carlegid.db")
    yield db
    db.close()


def fresh(db: Database, conversation_id: str) -> list[dict]:
    """The visible messages read directly from the database (what list_messages returned before the cache)."""
    rows = db.query("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY seq", (conversation_id,))
    return [_message_to_dict(r) for r in rows]


def assert_coherent(store: ConversationStore, db: Database, *conversation_ids: str) -> None:
    for conversation_id in conversation_ids:
        assert store.list_messages(conversation_id) == fresh(db, conversation_id)
        assert store.list_messages(conversation_id) == fresh(db, conversation_id)      # second call: from the cache


# ---------------------------------------------------------------------------
# E1: message cache
# ---------------------------------------------------------------------------

def _turn(store: ConversationStore, conversation_id: str, question: str, answer: str) -> tuple[dict, dict]:
    user = store.add_message(conversation_id, "user", question)
    store.add_message(conversation_id, "assistant", "", tool_calls=[{"id": "c1", "name": "read_file", "arguments": {"path": "a"}}])
    store.add_message(conversation_id, "tool", "content", tool_call_id="c1", tool_name="read_file", tool_ok=True)
    reply = store.add_message(conversation_id, "assistant", answer)
    return user, reply


def test_message_cache_coherent_on_every_write_path(database):
    store = ConversationStore(database)
    other_store = ConversationStore(database)               # a second store on the same database shares the cache
    alice = store.create_conversation(user_id="alice")["id"]
    bob = store.create_conversation(user_id="bob")["id"]
    assert_coherent(store, database, alice, bob)

    user_a, reply_a = _turn(store, alice, "question A1", "answer A1")
    _turn(store, bob, "question B1", "answer B1")
    assert_coherent(store, database, alice, bob)
    other_store.add_message(alice, "user", "follow-up from another store")
    assert_coherent(store, database, alice, bob)

    store.set_feedback(reply_a["id"], "up", "good")
    assert_coherent(store, database, alice, bob)
    store.append_attachment(reply_a["id"], {"id": "f1", "name": "x.png"})
    assert_coherent(store, database, alice, bob)
    store.set_attachments(reply_a["id"], [{"id": "f2", "name": "y.png"}])
    assert_coherent(store, database, alice, bob)

    # Regenerate: the answer becomes a hidden version, a new one arrives, then the old one is selected again
    store.delete_messages_from(alice, store.list_messages(alice)[-1]["id"])        # drop the follow-up
    assert_coherent(store, database, alice, bob)
    assert store.archive_answer_variant(alice, user_a) is not None
    assert_coherent(store, database, alice, bob)
    store.add_message(alice, "assistant", "answer A1 (second version)")
    assert_coherent(store, database, alice, bob)
    assert store.select_variant(alice, store.get_message(user_a["id"]), 1)
    assert_coherent(store, database, alice, bob)
    assert store.list_messages(alice)[-1]["content"] == "answer A1"

    # Edit: the message and what follows become a hidden branch, then the branch is selected back
    _turn(store, alice, "question A2", "answer A2")
    edited = store.list_messages(alice)[-4]
    store.archive_branch(alice, edited["id"])
    assert_coherent(store, database, alice, bob)
    new_question = store.add_message(alice, "user", "question A2 edited")
    assert_coherent(store, database, alice, bob)
    assert store.select_branch(alice, new_question, 1)
    assert_coherent(store, database, alice, bob)
    assert store.list_messages(alice)[-1]["content"] == "answer A2"

    # Plan mode writes the attachments directly: it drops the cached copy
    from engine.agents.modes.plan_mode import plan_attachment, update_plan
    plan_reply = store.add_message(bob, "assistant", "plan", attachments=[plan_attachment("pending", "1. do it")])
    store.list_messages(bob)
    attachment_id = plan_reply["attachments"][0]["id"]
    assert update_plan(database, store.get_message(plan_reply["id"]), attachment_id, status="approved")
    assert_coherent(store, database, alice, bob)
    assert store.list_messages(bob)[-1]["attachments"][0]["status"] == "approved"

    store.delete_conversation(bob)
    assert store.list_messages(bob) == [] == fresh(database, bob)
    assert_coherent(store, database, alice)


def test_message_cache_hands_out_copies_and_avoids_queries(database):
    store = ConversationStore(database)
    chat = store.create_conversation(user_id=None)["id"]
    _turn(store, chat, "hello", "hi")
    first = store.list_messages(chat)
    first[0]["content"] = "changed by a caller"
    first[1]["tool_calls"][0]["arguments"]["path"] = "changed"
    first.append({"role": "user"})
    assert store.list_messages(chat) == fresh(database, chat)

    calls = []
    original = database.query
    database.query = lambda sql, params=(): (calls.append(sql), original(sql, params))[1]
    try:
        for _ in range(5):
            store.list_messages(chat)
        assert not [sql for sql in calls if "FROM messages" in sql]                # all served from the cache
        store.add_message(chat, "user", "next")
        assert store.list_messages(chat)[-1]["content"] == "next"                  # appended, still no re-read
        assert len([sql for sql in calls if sql.startswith("SELECT * FROM messages WHERE conversation_id")]) == 0
    finally:
        database.query = original
    assert store.list_messages(chat) == fresh(database, chat)


@pytest.mark.single_file_db
def test_message_cache_dropped_by_restore(database, tmp_path):
    store = ConversationStore(database)
    chat = store.create_conversation(user_id="alice")["id"]
    store.add_message(chat, "user", "before the backup")
    backup = tmp_path / "backup.db"
    database.backup_to(backup)
    store.add_message(chat, "user", "after the backup")
    assert len(store.list_messages(chat)) == 2
    import sqlite3
    source = sqlite3.connect(backup)
    try:
        database.restore_from(source)
    finally:
        source.close()
    assert [m["content"] for m in store.list_messages(chat)] == ["before the backup"]


def test_message_cache_lru_bound(database, monkeypatch):
    from engine.storage import conversation_store
    monkeypatch.setattr(conversation_store.rows, "MESSAGE_CACHE_CONVERSATIONS", 3)
    store = ConversationStore(database)
    chats = [store.create_conversation(user_id="u")["id"] for _ in range(6)]
    for chat in chats:
        store.add_message(chat, "user", chat)
        store.list_messages(chat)
    assert len(store._cache.entries) == 3
    assert_coherent(store, database, *chats)


# ---------------------------------------------------------------------------
# A3 / E3 / E5: long-term memory and skills
# ---------------------------------------------------------------------------

DIMENSION = 24


def vector_for(text: str, dimension: int = DIMENSION) -> list[float]:
    rng = random.Random(hashlib.sha256(text.encode()).hexdigest())
    return [rng.uniform(-1, 1) for _ in range(dimension)]


class FakeEmbeddings:
    def __init__(self, dimension: int = DIMENSION):
        self.dimension = dimension

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        return [vector_for(text, self.dimension) for text in texts]


def old_cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def old_memory_search(db, embedding, top_k, min_similarity, user_id):
    rows = db.query("SELECT * FROM memories WHERE embedding IS NOT NULL AND user_id IS ?", (user_id,))
    scored = [(old_cosine(embedding, json.loads(row["embedding"])), row) for row in rows]
    scored = sorted((s for s in scored if s[0] >= min_similarity), key=lambda s: s[0], reverse=True)
    return [(row["id"], round(score, 3)) for score, row in scored[:top_k]]


def make_memory(database, tmp_path, dimension=DIMENSION):
    from engine.memory.long_term_memory import LongTermMemory
    return LongTermMemory(database, FakeEmbeddings(dimension), "fake-embed", tmp_path / "memory")


def test_memory_index_stable_after_recalls(database, tmp_path):
    memory = make_memory(database, tmp_path)

    async def scenario():
        for number in range(8):
            await memory.save(f"fact number {number} about topic {number % 3}", f"description {number}", name=f"fact-{number}",
                              user_id="alice")
        before = memory.index_text("alice")
        for query in ("topic 1", "fact number 5", "description 7", "something else"):
            assert await memory.search(query, top_k=3, min_similarity=-1.0, user_id="alice")
        assert memory.index_text("alice") == before                       # recalls never reorder the index
        assert sum(m["use_count"] for m in memory.list_all("alice")) > 0
        # The extractor's lookups are not uses
        counts = {m["id"]: m["use_count"] for m in memory.list_all("alice")}
        await memory.search("topic 2", top_k=5, min_similarity=-1.0, user_id="alice", mark_used=False)
        assert {m["id"]: m["use_count"] for m in memory.list_all("alice")} == counts
        # Order of creation; a new memory is appended at the end
        lines = before.splitlines()
        assert [line.split("] ")[1].split(" - ")[0] for line in lines] == [f"fact-{n}" for n in range(8)]
        await memory.save("a brand new fact", "new description", name="fact-new", user_id="alice")
        assert memory.index_text("alice").splitlines()[:-1] == lines
        memory.flush_mirror()

    asyncio.run(scenario())


def test_memory_extractor_lookup_is_not_a_use(database, tmp_path):
    from engine.memory.memory_extractor import MemoryExtractor
    memory = make_memory(database, tmp_path)

    async def scenario():
        await memory.save("likes green tea", "drink preference", name="tea", user_id=None)
        extractor = MemoryExtractor(FakeEmbeddings(), "fake", memory)
        await extractor._known_memories("likes green tea", None)
        assert memory.get_by_name("tea")["use_count"] == 0

    asyncio.run(scenario())


def test_numpy_memory_similarity_equals_pure_python(database, tmp_path):
    memory = make_memory(database, tmp_path)

    async def scenario():
        for user in ("alice", "bob", None):
            for number in range(25):
                await memory.save(f"{user} fact {number} " + "x" * number, f"{user} description {number}",
                                  name=f"{user}-{number}", user_id=user)
        for user in ("alice", "bob", None):
            for query in ("fact 3", "description 12", "completely unrelated words", "x x x x"):
                embedding = vector_for(query)
                expected = old_memory_search(database, embedding, 6, 0.0, user)
                results = await memory.search(query, top_k=6, min_similarity=0.0, user_id=user, mark_used=False)
                assert [(r["id"], r["score"]) for r in results] == expected
                # Rows are complete (same keys as before)
                assert all({"name", "content", "use_count", "score"} <= set(r) for r in results)
        # Duplicates by similarity are still found: the stored vector itself, and a slightly different one
        stored = json.loads(database.query("SELECT embedding FROM memories WHERE name = 'alice-4'")[0][0])
        assert memory._find_semantic_duplicate(stored, "alice")["name"] == "alice-4"
        assert memory._find_semantic_duplicate([x * 1.5 + 0.01 for x in stored], "alice")["name"] == "alice-4"
        assert memory._find_semantic_duplicate(stored, "bob") is None
        assert memory._find_semantic_duplicate(vector_for("unrelated"), "alice") is None
        memory.flush_mirror()

    asyncio.run(scenario())


def test_memory_vector_cache_follows_changes(database, tmp_path):
    memory = make_memory(database, tmp_path)

    async def scenario():
        from engine.memory.long_term_memory import embedding_text
        first = await memory.save("the cat is called Tom", "cat name", name="cat", user_id="alice")
        query = embedding_text("dog", "dog name", "the dog is called Rex")         # embeds exactly as the memory
        assert all(r["name"] != "dog" for r in await memory.search(query, min_similarity=-1.0, user_id="alice"))
        await memory.save("the dog is called Rex", "dog name", name="dog", user_id="alice")   # own write: invalidated
        results = await memory.search(query, min_similarity=0.99, user_id="alice")
        assert [r["name"] for r in results] == ["dog"]
        memory.delete("dog", "alice")
        assert all(r["name"] != "dog" for r in await memory.search(query, min_similarity=-1.0, user_id="alice"))
        # Deletion by other code (account cleanup) is noticed through the signature of the rows
        cat_query = embedding_text("cat", "cat name", "the cat is called Tom")
        assert [r["name"] for r in await memory.search(cat_query, min_similarity=0.99, user_id="alice")] == ["cat"]
        with database.transaction() as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (first["id"],))
        assert memory._vectors.scores("alice", vector_for(cat_query)) is None      # no rows left: no matrix
        # Vectors of different sizes (embedding model changing): the row-by-row path, same as before
        memory._client = FakeEmbeddings(8)
        await memory.save("small vector fact", "small", name="small", user_id="alice")
        results = await memory.search("small vector fact", min_similarity=0.0, user_id="alice", mark_used=False)
        assert [(r["id"], r["score"]) for r in results] == old_memory_search(database, vector_for("small vector fact", 8), 6, 0.0, "alice")
        memory.flush_mirror()

    asyncio.run(scenario())


def test_numpy_skill_similarity_equals_pure_python(database, tmp_path):
    from engine.memory.skill_library import SkillLibrary
    library = SkillLibrary(database, FakeEmbeddings(), "fake-embed", tmp_path / "skills")

    async def scenario():
        for number in range(15):
            await library.save(f"skill {number}", f"does thing {number}", f"print({number})", "alice", deduplicate=False)
        await library.save("bob skill", "bob thing", "print('b')", "bob")
        for query in ("skill 3. does thing 3", "thing", "anything"):
            embedding = vector_for(query)
            rows = database.query("SELECT * FROM skills WHERE embedding IS NOT NULL AND user_id IS ?", ("alice",))
            scored = [(old_cosine(embedding, json.loads(r["embedding"])), r) for r in rows]
            expected = [(r["id"], round(s, 3)) for s, r in
                        sorted((s for s in scored if s[0] >= -1.0), key=lambda s: s[0], reverse=True)[:3]]
            results = await library.search(query, "alice", top_k=3, min_similarity=-1.0)
            assert [(r["id"], r["score"]) for r in results] == expected
            assert all(r["user_id"] == "alice" for r in results)
        # Identical description = same vector: deduplicated into the existing skill
        again = await library.save("skill 3", "does thing 3", "print('new')", "alice")
        assert again["name"] == "skill_3" and again["code"] == "print('new')"
        assert library.delete(again["id"], "alice")
        assert all(r["id"] != again["id"] for r in await library.search("skill 3. does thing 3", "alice", min_similarity=-1.0))

    asyncio.run(scenario())


def old_full_mirror(memories: list[dict], folder: Path) -> None:
    """The mirror as it was written before (every file rewritten at each change)."""
    folder.mkdir(parents=True, exist_ok=True)
    names = {m["name"] for m in memories}
    for stale in folder.glob("*.md"):
        if stale.stem not in names and stale.name != "MEMORY.md":
            stale.unlink()
    for m in memories:
        (folder / f"{m['name']}.md").write_text(
            f"---\nname: {m['name']}\ndescription: {m['description']}\ntype: {m['type']}\n"
            f"updated_at: {m['updated_at']}\n---\n\n{m['content']}\n", encoding="utf-8")
    index = "\n".join(f"- [{m['name']}]({m['name']}.md) — [{m['type']}] {m['description']}" for m in memories)
    (folder / "MEMORY.md").write_text(f"# Long-term memory\n\n{index}\n", encoding="utf-8")


def folder_content(folder: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md"))}


def test_memory_mirror_identical_and_debounced(database, tmp_path):
    memory = make_memory(database, tmp_path)
    mirror = tmp_path / "memory" / "users" / "alice"

    async def scenario():
        for number in range(4):
            await memory.save(f"fact {number}", f"description {number}", name=f"fact-{number}", user_id="alice")
        # Debounced: nothing written yet inside the event loop
        assert not (mirror / "MEMORY.md").exists()
        await asyncio.sleep(0.8)
        assert (mirror / "MEMORY.md").exists()
        expected = tmp_path / "expected"
        old_full_mirror(memory.list_all("alice"), expected)
        assert folder_content(mirror) == folder_content(expected)

        # Update + delete: only the changed file is rewritten, the deleted one removed
        untouched = mirror / "fact-0.md"
        stamp = untouched.stat().st_mtime_ns
        target = memory.get_by_name("fact-1", "alice")
        memory.update(target["id"], content="fact 1 changed")
        memory.delete("fact-2", "alice")
        memory.flush_mirror()
        old_full_mirror(memory.list_all("alice"), expected)
        assert folder_content(mirror) == folder_content(expected)
        assert untouched.stat().st_mtime_ns == stamp
        assert not (mirror / "fact-2.md").exists()

    asyncio.run(scenario())

    # Outside an event loop the write is immediate (scripts, worker threads)
    memory.delete("fact-3", "alice")
    assert not (mirror / "fact-3.md").exists()


def test_memory_mirror_first_write_repairs_everything(database, tmp_path):
    from engine.memory.long_term_memory import LongTermMemory
    folder = tmp_path / "memory"
    first = LongTermMemory(database, FakeEmbeddings(), "fake", folder)
    asyncio.run(first.save("one", "first", name="one", user_id=None))
    first.flush_mirror()
    (folder / "one.md").write_text("tampered", encoding="utf-8")
    (folder / "ghost.md").write_text("a memory that no longer exists", encoding="utf-8")
    (folder / "CarlEgid.md").write_text("instructions", encoding="utf-8")          # reserved: kept
    restarted = LongTermMemory(database, FakeEmbeddings(), "fake", folder)
    restarted.update(restarted.get_by_name("one")["id"], description="first (edited)")
    with_reserved = folder_content(folder)
    expected = tmp_path / "expected"
    old_full_mirror(restarted.list_all(None), expected)
    # ghost.md was not written by CarlEgid (no manifest entry, no memory header): a user file, never removed
    assert with_reserved.pop("ghost.md") == "a memory that no longer exists"
    assert {k: v for k, v in with_reserved.items() if k != "CarlEgid.md"} == folder_content(expected)


# ---------------------------------------------------------------------------
# E4: indexes and the pending exchanges in one query
# ---------------------------------------------------------------------------

@pytest.mark.single_file_db
def test_performance_indexes_exist(database):
    names = {row["name"] for row in database.query("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_files_path", "idx_files_conversation", "idx_messages_variant_group", "idx_messages_role",
            "idx_audit_conversation", "idx_audit_user", "idx_notifications_user", "idx_scheduled_due",
            "idx_skills_user", "idx_messages_conversation"} <= names
    plan = " ".join(str(tuple(r)) for r in database.query("EXPLAIN QUERY PLAN SELECT * FROM files WHERE path = ?", ("x",)))
    assert "idx_files_path" in plan


def old_pending(db, conversation_id, limit):
    from datetime import datetime, timezone
    from engine.memory.conversation_recall import UNANSWERED_GRACE
    condition = "AND m.conversation_id = ?" if conversation_id else ""
    rows = db.query(
        f"""SELECT m.conversation_id, m.seq, m.content, m.created_at, c.user_id FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE m.role = 'user' AND m.hidden = 0 AND c.temporary = 0 AND m.content != '' {condition}
              AND NOT EXISTS (SELECT 1 FROM conversation_exchanges e
                              WHERE e.conversation_id = m.conversation_id AND e.user_seq = m.seq)
            ORDER BY m.created_at DESC LIMIT ?""",
        ((conversation_id, limit) if conversation_id else (limit,)))
    pending = []
    recent = (datetime.now(timezone.utc) - UNANSWERED_GRACE).isoformat(timespec="seconds")
    for row in rows:
        answer = db.query(
            """SELECT content FROM messages WHERE conversation_id = ? AND seq > ? AND role = 'assistant' AND hidden = 0
                 AND content != '' AND seq < COALESCE((SELECT MIN(seq) FROM messages WHERE conversation_id = ? AND seq > ?
                                                       AND role = 'user' AND hidden = 0), 9223372036854775807)
               ORDER BY seq DESC LIMIT 1""",
            (row["conversation_id"], row["seq"], row["conversation_id"], row["seq"]))
        if not answer and row["created_at"] > recent:
            continue
        pending.append({**dict(row), "answer": answer[0]["content"] if answer else ""})
    return pending


def test_recall_pending_single_query_same_result(database):
    from engine.memory.conversation_recall import ConversationRecall
    store = ConversationStore(database)
    recall = ConversationRecall(database, FakeEmbeddings(), "fake")
    first = store.create_conversation(user_id="alice")["id"]
    second = store.create_conversation(user_id="bob")["id"]
    _turn(store, first, "q1", "a1")
    _turn(store, first, "q2", "a2")
    store.add_message(first, "user", "q3 unanswered")                    # recent, no answer: skipped
    user, _ = _turn(store, second, "q4", "a4 first")
    store.archive_answer_variant(second, user)
    store.add_message(second, "assistant", "a4 regenerated")
    store.add_message(second, "user", "q5")
    store.add_message(second, "assistant", "")                           # empty answers do not count
    with database.transaction() as conn:                                 # an old message without answer
        conn.execute("UPDATE messages SET created_at = '2020-01-01T00:00:00+00:00' WHERE content = 'q5'")
    for conversation_id in (None, first, second):
        assert recall._pending(conversation_id, 48) == old_pending(database, conversation_id, 48)
    answers = {p["content"]: p["answer"] for p in recall._pending(None, 48)}
    assert answers == {"q1": "a1", "q2": "a2", "q4": "a4 regenerated", "q5": ""}


# ---------------------------------------------------------------------------
# E6: pooled Ollama client, cached /api/ps
# ---------------------------------------------------------------------------

def test_ollama_client_pooled_and_ps_cached(monkeypatch):
    from engine.llm.backends import ollama_client as module
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "main:7b", "model": "main:7b", "size": 10}]})
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}})
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        return httpx.Response(200, json={})

    real_client = httpx.AsyncClient
    created = []

    def factory(*args, **kwargs):
        client = real_client(*args, transport=httpx.MockTransport(handler), **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)
    client = module.OllamaClient("http://ollama.test")

    async def scenario():
        first = await client.loaded_models()
        second = await client.list_running()
        assert first == second and requests.count("/api/ps") == 1          # cached
        first[0]["name"] = "mutated"
        assert (await client.loaded_models())[0]["name"] == "main:7b"      # copies handed out
        assert (await client.chat("main:7b", [{"role": "user", "content": "hi"}]))["content"] == "ok"
        await client.loaded_models()
        assert requests.count("/api/ps") == 1                              # the model was loaded: still valid
        await client.chat("other:3b", [{"role": "user", "content": "hi"}])
        await client.loaded_models()
        assert requests.count("/api/ps") == 2                              # another model loaded: asked again
        await client.unload_model("other:3b")
        await client.loaded_models()
        assert requests.count("/api/ps") == 3
        await client.loaded_models(max_age=0)
        assert requests.count("/api/ps") == 4
        await client.embed("embed-model", ["text"])
        assert len(created) == 1                                           # one pooled client for everything
        await client.aclose()
        assert created[0].is_closed
        await client.loaded_models(max_age=0)                              # a new client after close
        assert len(created) == 2
        await client.aclose()

    asyncio.run(scenario())
    asyncio.run(client.loaded_models(max_age=0))                           # another event loop: its own client
    assert len(created) == 3


# ---------------------------------------------------------------------------
# E8: lazy restore points
# ---------------------------------------------------------------------------

def test_checkpoints_lazy_and_undoable(tmp_path):
    from engine.coding.workspace.checkpoints import CheckpointStore
    store = CheckpointStore(tmp_path / "checkpoints")
    chat_dir = tmp_path / "checkpoints" / "chat"
    project = tmp_path / "project"
    project.mkdir()
    source = project / "main.py"
    source.write_text("v1", encoding="utf-8")

    assert store.begin("chat", "turn without edits") == 1
    assert not chat_dir.exists()                                         # nothing written for a turn without edits
    assert store.turn_changes("chat") == []
    assert store.begin("chat", "first edit turn") == 1                   # the unused number is reused
    store.save_original("chat", source, "v1")
    source.write_text("v2", encoding="utf-8")
    store.save_original("chat", source, "v2")                            # second save in the same turn: ignored
    assert [c["label"] for c in store.list("chat")] == ["first edit turn"]

    number = store.begin("chat", "second edit turn")
    assert number == 2 and not (chat_dir / "2").exists()
    assert store.turn_changes("chat") == []                              # the new turn has not changed anything
    created = project / "new.py"
    store.save_original("chat", created, None)
    created.write_text("new", encoding="utf-8")
    source.write_text("v3", encoding="utf-8")
    store.save_original("chat", source, "v2")
    assert [p.name for p, _ in store.turn_changes("chat")] == ["new.py", "main.py"]
    assert [c["id"] for c in store.list("chat")] == [2, 1]

    store.begin("chat", "turn without edits again")
    restored = store.restore("chat", 1)                                  # undo both turns
    assert source.read_text(encoding="utf-8") == "v1" and not created.exists()
    assert sorted(Path(p).name for p in restored) == ["main.py", "new.py"]
    assert store.list("chat") == []
