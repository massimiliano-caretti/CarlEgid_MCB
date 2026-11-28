"""
UNS-19: the order of the chats in the sidebar (engine/storage/conversation_store/chat_order.py, main migration step
24). With no place set the history keeps the order of before (pinned on top, the most recent first); a placed pinned
list keeps its order without touching any date; a chat dropped among the pinned is pinned there; a chat pinned from
its menu still appears on top; another account's chats are never touched; a database of version 23 gains the column
with every chat unplaced, so its order is the same.
"""

from __future__ import annotations

import sqlite3

import pytest

from engine.storage import database as database_module
from engine.storage.conversation_store import ConversationStore, chat_order
from engine.storage.database import Database

OLD_ORDER = ("SELECT id FROM conversations WHERE temporary = 0 AND user_id IS ? AND project_id IS NULL "
             "ORDER BY pinned DESC, updated_at DESC")


def _chats(store: ConversationStore, user_id: str | None, count: int, pinned: tuple[int, ...] = ()) -> list[str]:
    ids = []
    for index in range(count):
        chat = store.create_conversation(user_id=user_id, title=f"Chat {index}")
        store.add_message(chat["id"], "user", f"text {index}")
        with store._db.transaction() as conn:          # distinct dates, the oldest first
            conn.execute("UPDATE conversations SET updated_at = ?, pinned = ? WHERE id = ?",
                         (f"2026-11-{10 + index:02d}T10:00:00+00:00", int(index in pinned), chat["id"]))
        ids.append(chat["id"])
    return ids


def _listed(store: ConversationStore, user_id: str | None = "u1") -> list[str]:
    return [chat["id"] for chat in store.list_conversations(user_id=user_id)]


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "chats.db")
    yield ConversationStore(database)
    database.close()


def test_without_a_place_the_order_is_the_one_of_before(store):
    _chats(store, "u1", 8, pinned=(1, 4, 6))
    assert _listed(store) == [row[0] for row in store._db.query(OLD_ORDER, ("u1",))]
    assert all(chat["sort_order"] is None for chat in store.list_conversations(user_id="u1"))


def test_a_placed_pinned_list_keeps_its_order_and_the_dates(store):
    ids = _chats(store, "u1", 6, pinned=(1, 3))
    dates = {chat["id"]: chat["updated_at"] for chat in store.list_conversations(user_id="u1")}
    # chat 0 (unpinned, the oldest) dropped between the two pinned ones: it is pinned there
    assert chat_order.place(store, "u1", [ids[1], ids[0], ids[3]]) == [ids[1], ids[0], ids[3]]
    listed = store.list_conversations(user_id="u1")
    assert [chat["id"] for chat in listed][:3] == [ids[1], ids[0], ids[3]]
    assert [chat["id"] for chat in listed][3:] == [ids[5], ids[4], ids[2]]            # the rest: the most recent first
    assert {chat["id"]: chat["updated_at"] for chat in listed} == dates               # no date touched
    assert [chat["pinned"] for chat in listed] == [True, True, True, False, False, False]


def test_a_chat_pinned_from_its_menu_appears_on_top_and_unpinning_drops_the_place(store):
    ids = _chats(store, "u1", 4, pinned=(0, 1))
    chat_order.place(store, "u1", [ids[0], ids[1]])
    store.update_conversation(ids[2], pinned=True)         # pinned now: no place yet, on top as before UNS-19
    assert _listed(store)[:3] == [ids[2], ids[0], ids[1]]
    chat_order.forget(store, ids[0])
    store.update_conversation(ids[0], pinned=False)
    assert store.get_conversation(ids[0])["sort_order"] is None
    assert _listed(store)[:2] == [ids[2], ids[1]]


def test_another_accounts_chats_and_temporary_ones_are_never_placed(store):
    mine = _chats(store, "u1", 2)
    theirs = _chats(store, "u2", 2)
    temporary = store.create_conversation(user_id="u1", temporary=True)
    assert chat_order.place(store, "u1", [theirs[0], mine[1], temporary["id"], "missing", mine[1]]) == [mine[1]]
    assert not any(chat["pinned"] for chat in store.list_conversations(user_id="u2"))
    assert store.get_conversation(temporary["id"])["pinned"] is False


def test_the_merge_of_several_chat_spaces_sorts_like_the_sql():
    chats = [{"id": "a", "pinned": False, "updated_at": "5"}, {"id": "b", "pinned": True, "sort_order": 1.0, "updated_at": "4"},
             {"id": "c", "pinned": True, "sort_order": None, "updated_at": "3"}, {"id": "d", "pinned": True,
              "sort_order": 0.0, "updated_at": "2"}, {"id": "e", "pinned": False, "updated_at": "6"}]
    chats.sort(key=lambda chat: chat["updated_at"], reverse=True)
    chats.sort(key=chat_order.rank)
    assert [chat["id"] for chat in chats] == ["c", "d", "b", "e", "a"]


@pytest.mark.single_file_db
def test_a_database_of_version_23_gains_the_column_with_the_same_order(tmp_path):
    path = tmp_path / "v23.db"
    database = Database(path)
    store = ConversationStore(database)
    _chats(store, "u1", 6, pinned=(2, 5))
    before = _listed(store)
    database.close()
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE conversations DROP COLUMN sort_order")      # the shape of version 23
    raw.execute("PRAGMA user_version = 23")
    raw.commit()
    raw.close()
    database = Database(path)
    try:
        assert database.query("PRAGMA user_version")[0][0] == len(database_module.MAIN_STEPS) >= 24
        assert {row[1] for row in database.query("PRAGMA table_info(conversations)")} >= {"sort_order"}
        assert _listed(ConversationStore(database)) == before
    finally:
        database.close()
