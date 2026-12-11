"""
P33: the map of a user's memories (engine/assistant/memory_map/index.py and records.py) on a real database: the kinds
decided over every memory, concepts from shared name words, the per-user scope, the caps, the cache by signature, the
filters, and the records a memory leads down to (conversation, message, versions, corrections, same conversation).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.assistant.memory_map import index as memory_index
from engine.assistant.memory_map.records import memory_records
from engine.memory.long_term_memory.history import ACTOR_CORRECTION, record
from engine.memory.long_term_memory.memory import LongTermMemory
from engine.storage.database import Database

ME, OTHER = "me", "other"


def _add(database, memory_id, content, *, name=None, kind="user", user=ME, conversation=None, description="",
         created="2026-10-20T10:00:00", confirmed=1):
    with database.transaction() as conn:
        conn.execute("""INSERT INTO memories (id, name, type, description, content, source_conversation_id, user_id,
                                              created_at, updated_at, confirmed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (memory_id, name or memory_id, kind, description or content[:40], content, conversation, user,
                      created, created, confirmed))


@pytest.fixture
def database(tmp_path):
    memory_index.clear_cache()
    database = Database(tmp_path / "map.sqlite3")
    yield database
    memory_index.clear_cache()
    database.close()


def _nodes(answer):
    return {node["id"]: node for node in answer["nodes"]}


def test_kinds_are_decided_over_every_memory_and_concepts_come_from_shared_name_words(database):
    _add(database, "a", "The user's sister Giulia lives in Bristol.", name="user-sister-giulia")
    _add(database, "b", "Bristol is rainy; Giulia likes jazz.", name="user-jazz-evenings")
    _add(database, "c", "Goes to jazz concerts with Marco on 31 October.", name="user-jazz-concerts")
    _add(database, "d", "Uses Linux at home.", name="user-linux")
    nodes = _nodes(asyncio.run(memory_index.memory_map(database, ME)))
    assert nodes["person:giulia"]["role"] == "sister" and set(nodes["person:giulia"]["memory_ids"]) == {"a", "b"}
    assert nodes["place:bristol"]["count"] == 2             # "Bristol is" starts a sentence: known as a place
    assert nodes["concept:jazz"]["count"] == 2              # the name word shared by b and c ("likes jazz" in b too)
    assert nodes["concept:linux"]["kind"] == "concept" and nodes["person:marco"]["count"] == 1
    assert nodes["event:day:2026-10-31"]["word"] == "concert"
    assert "concept:evenings" not in nodes                  # a name word of one memory only


def test_edges_weigh_the_memories_two_nodes_share_and_another_users_memories_never_count(database):
    _add(database, "a", "Lunch with Giulia in Turin.")
    _add(database, "b", "Giulia moved to Turin.")
    _add(database, "x", "Secret trip with Giulia to Oslo.", user=OTHER)
    answer = asyncio.run(memory_index.memory_map(database, ME))
    edges = {(edge["source"], edge["target"]): edge["weight"] for edge in answer["edges"]}
    assert edges[("person:giulia", "place:turin")] == 2
    assert "place:oslo" not in _nodes(answer) and answer["totals"]["memories"] == 2
    assert {memory["id"] for memory in answer["memories"]} == {"a", "b"}


def test_filters_search_and_caps(database, monkeypatch):
    _add(database, "a", "Lunch with Giulia in Turin.", kind="user")
    _add(database, "b", "Project on FTIR with Marco.", kind="project")
    only_project = asyncio.run(memory_index.memory_map(database, ME, types="project,unknown"))
    assert only_project["totals"]["memories"] == 1 and "person:giulia" not in _nodes(only_project)
    places = asyncio.run(memory_index.memory_map(database, ME, kinds="place"))
    assert {node["kind"] for node in places["nodes"]} == {"place"}
    searched = asyncio.run(memory_index.memory_map(database, ME, query="giu"))
    assert searched["totals"]["memories"] == 1 and _nodes(searched)["person:giulia"]["match"] is True
    assert asyncio.run(memory_index.memory_map(database, ME, query="nothing-like-it"))["nodes"] == []
    monkeypatch.setattr(memory_index, "MAX_NODES", 2)
    capped = asyncio.run(memory_index.memory_map(database, ME))
    assert len(capped["nodes"]) == 2 and capped["truncated"] is True and capped["totals"]["nodes"] > 2


def test_the_index_is_cached_by_the_signature_of_the_memory_set(database):
    _add(database, "a", "Lunch with Giulia in Turin.")
    first = memory_index.index_for(database, ME)
    assert memory_index.index_for(database, ME) is first
    with database.transaction() as conn:
        conn.execute("UPDATE memories SET content = 'Lunch with Paola in Turin.', updated_at = '2026-10-21' "
                     "WHERE id = 'a'")
    second = memory_index.index_for(database, ME)
    assert second is not first and "person:paola" in second.nodes
    assert memory_index.index_for(database, OTHER).order == []


def test_the_spelling_a_confirmed_memory_corrects_is_one_person(database):
    _add(database, "a", "Her name is Giulia (non Gïulia).", name="user-sister-name")
    _add(database, "b", "Dinner with Gïulia in Rome.")
    index = memory_index.index_for(database, ME)
    assert index.of_memory["b"].count("person:giulia") == 1 and "person:giulia" in index.of_memory["a"]
    assert index.names == {"Gïulia": "Giulia"}


def test_records_lead_down_to_the_conversation_message_versions_and_corrections(database):
    with database.transaction() as conn:
        conn.execute("INSERT INTO conversations (id, title, user_id, created_at, updated_at) VALUES "
                     "('c1', 'Family', ?, '2026-10-20T09:00:00', '2026-10-20T09:00:00')", (ME,))
        conn.execute("INSERT INTO conversations (id, title, user_id, created_at, updated_at) VALUES "
                     "('c2', 'Theirs', ?, '2026-10-20T09:00:00', '2026-10-20T09:00:00')", (OTHER,))
        for seq, (role, text, at) in enumerate((("user", "My sister is Giulia", "2026-10-20T09:59:00"),
                                                ("assistant", "Noted", "2026-10-20T09:59:30"),
                                                ("user", "Later message", "2026-10-20T11:00:00"))):
            conn.execute("INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES (?, 'c1', ?, ?, ?)",
                         (f"m{seq}", role, text, at))
    _add(database, "a", "The user's sister Giulia. See [[b]].", conversation="c1")
    _add(database, "b", "Giulia likes Turin.", conversation="c1")
    _add(database, "z", "Mine, from their chat.", conversation="c2")
    _add(database, "x", "Not mine.", user=OTHER)
    with database.transaction() as conn:
        record(conn, "a", "created", "extractor")
        record(conn, "a", "edited", ACTOR_CORRECTION, always=True)
    long_term = LongTermMemory(database, None, "none")
    found = memory_records(long_term, "a", ME, memory_index.index_for(database, ME))
    assert found["conversation"]["title"] == "Family" and found["conversation"]["exists"] is True
    assert found["message"]["id"] == "m0" and found["message"]["excerpt"] == "My sister is Giulia"
    assert [version["actor"] for version in found["versions"]] == [ACTOR_CORRECTION, "extractor"]
    assert [item["kind"] for item in found["corrections"]] == [ACTOR_CORRECTION]
    assert [item["id"] for item in found["same_conversation"]] == ["b"] and found["links"][0]["id"] == "b"
    assert "person:giulia" in {node["id"] for node in found["nodes"]}
    gone = memory_records(long_term, "z", ME)
    assert gone["conversation"] == {"id": "c2", "title": None, "created_at": None, "exists": False}
    assert gone["message"] is None
    assert memory_records(long_term, "x", ME) is None and memory_records(long_term, "unknown", ME) is None


def test_a_surname_alone_is_the_full_name_it_belongs_to(database):
    _add(database, "a", "Met Salvatore Sanfilippo in Pisa.")
    _add(database, "b", "Read a paper written by Sanfilippo.")
    index = memory_index.index_for(database, ME)
    assert index.of_memory["b"] == index.of_memory["a"][:1] == ["person:salvatore sanfilippo"]
