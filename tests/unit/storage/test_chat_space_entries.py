"""
Chat spaces phase 2a, the engine (storage.chat_spaces on, two spaces: the main person's and CarlEgid's): where a turn,
a /v1 request, a scheduled job, a recovery and the cross-chat code run; CarlEgid.SYSTEM's turns without a person or a
self; its own memories; the caches keyed by space; the switch off leaves everything as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.chat import interlocutors
from engine.agents.chat.request import ChatTurnRequest
from engine.storage import space_ids, space_routing
from engine.storage.chat_spaces import CHAT_SPACE, chat_space
from tests.support.chat_spaces_fixture import MAIN_FIRST, MAIN_LAST, spaced_services, spaced_settings  # noqa: F401

CarlEgid = space_ids.system_space(None)               # the guest's (a local request without an account)


def _carlegid_chat(services, title="system chat", user_id=None):
    with chat_space(space_ids.system_space(user_id)):
        return services.conversations.create_conversation(title=title, user_id=user_id)


# -- the registry and the interlocutors -------------------------------------------------------------------------------

def test_a_chat_made_in_a_space_is_registered_and_its_deletion_unregisters_it(spaced_services):
    database = spaced_services.database
    chat = _carlegid_chat(spaced_services)["id"]
    assert space_ids.space_of(database, chat) == CarlEgid
    plain = spaced_services.conversations.create_conversation(title="default")["id"]
    assert space_ids.space_of(database, plain) is None            # the default space: no row
    with chat_space(CarlEgid):
        spaced_services.conversations.delete_conversation(chat)
    assert space_ids.space_of(database, chat) is None


def test_the_interlocutors_and_the_space_of_a_new_chat(spaced_services):
    offered = interlocutors.offered(spaced_services, None)
    assert offered[0] == {"id": "carlegid", "label": "CarlEgid.SYSTEM"}
    assert offered[1]["label"] == f"{MAIN_FIRST}.{MAIN_LAST}"
    assert interlocutors.new_chat_space(spaced_services, None, "carlegid") == CarlEgid
    assert interlocutors.new_chat_space(spaced_services, None, None, client="vscode") == CarlEgid
    assert interlocutors.new_chat_space(spaced_services, None, "person:someone-else") == CarlEgid   # no persons
    chat = _carlegid_chat(spaced_services)["id"]
    plain = spaced_services.conversations.create_conversation(title="default")["id"]
    assert interlocutors.space_for(spaced_services, chat, None) == CarlEgid
    assert interlocutors.space_for(spaced_services, plain, None, "carlegid") is None    # an existing chat keeps its own


def test_the_turn_enters_the_chats_space_and_makes_a_new_chat_in_the_chosen_one(spaced_services):
    from engine.agents.chat.streaming import TurnStreamingMixin

    runner = SimpleNamespace(_services=spaced_services)

    async def run():
        TurnStreamingMixin._enter_space(runner, ChatTurnRequest(conversation_id=None, interlocutor="carlegid"))
        made = spaced_services.conversations.create_conversation(title="new")
        return CHAT_SPACE.get(), made["id"]

    space, chat = asyncio.run(run())
    assert space == CarlEgid and space_ids.space_of(spaced_services.database, chat) == CarlEgid
    assert CHAT_SPACE.get() is None                                # the turn's own context only


# -- /v1 (VS Code): always CarlEgid ----------------------------------------------------------------------------------

def test_compat_chats_are_carlegids_and_an_old_one_keeps_its_space(spaced_services):
    from engine.api.compat.common import prepare_conversation, session_key

    messages = [{"role": "user", "content": "write a function"}]
    made = prepare_conversation(spaced_services, messages, None)
    assert space_ids.space_of(spaced_services.database, made) == CarlEgid
    assert prepare_conversation(spaced_services, messages, None) == made       # the session finds it again
    old = [{"role": "user", "content": "an older session"}]
    derived = f"vscode{session_key(old)}"
    spaced_services.conversations.create_conversation(title="old", conversation_id=derived)   # default space
    assert prepare_conversation(spaced_services, old, None) == derived
    assert space_ids.space_of(spaced_services.database, derived) is None       # never made twice


# -- CarlEgid.SYSTEM: no person, no self, its own memories ------------------------------------------------------------

def test_a_carlegid_turn_has_no_self_and_speaks_as_the_system():
    from engine.agents.prompts import identity
    from engine.assistant.style.assistant_identity import personal_turn, speaker_gender

    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(assistant_gender="feminine")))
    with chat_space(CarlEgid):
        assert space_routing.system_turn()
        assert identity.assistant_name() == "CarlEgid" and identity.body_line() == ""
        assert speaker_gender(services) == ""
        assert not personal_turn(SimpleNamespace(), False, False)
    assert not space_routing.system_turn()


def test_carlegids_memories_are_its_own(spaced_services, monkeypatch):
    memory = spaced_services.long_term_memory

    async def embed(text):
        return [1.0, 0.0]

    monkeypatch.setattr(memory, "_embed", embed)

    async def save(content):
        return await memory.save(content=content, description=content, memory_type="user", user_id=None)

    with chat_space(CarlEgid):
        asyncio.run(save("a fact told to the system"))
        assert [m["content"] for m in memory.list_all(None)] == ["a fact told to the system"]
    assert memory.list_all(None) == []                             # the person's memories: none of the system's


def test_the_vector_caches_key_by_space(spaced_services):
    from engine.memory.exchange_vectors import ExchangeVectors
    from engine.memory.vector_cache import EmbeddingMatrixCache

    database = spaced_services.database
    cache, vectors = EmbeddingMatrixCache(database, "memories"), ExchangeVectors(database)
    assert cache._key("u") == (database.default_space, "u")
    with chat_space(CarlEgid):
        assert cache._key("u") == (CarlEgid, "u") and vectors._key("u") == (CarlEgid, "u")


# -- cross-chat code: every space -------------------------------------------------------------------------------------

def test_the_chat_list_merges_the_spaces_newest_first(spaced_services):
    store = spaced_services.conversations
    first = store.create_conversation(title="person chat")["id"]
    store.add_message(first, "user", "hello")
    with spaced_services.database.transaction() as conn:          # older than the system chat made next
        conn.execute("UPDATE conversations SET updated_at = '2026-01-01T00:00:00+00:00' WHERE id = ?", (first,))
    second = _carlegid_chat(spaced_services)["id"]
    with chat_space(CarlEgid):
        store.add_message(second, "user", "fix the bug")
    pairs = store.list_conversations(with_spaces=True)
    assert [(space, chat["id"]) for space, chat in pairs][0] == (CarlEgid, second)
    assert {chat["id"] for chat in store.list_conversations()} == {first, second}
    shown = interlocutors.listed(spaced_services, None, pairs)
    assert {item["interlocutor"]["label"] for item in shown} == {"CarlEgid.SYSTEM", f"{MAIN_FIRST}.{MAIN_LAST}"}
    assert [item["id"] for item in interlocutors.listed(spaced_services, "carlegid", pairs)] == [second]


def test_the_archive_search_finds_the_chats_of_every_space(spaced_services):
    from engine.memory.chat_archive import search_archive

    store = spaced_services.conversations
    chat = _carlegid_chat(spaced_services, "pineapple refactor")["id"]
    with chat_space(CarlEgid):
        store.add_message(chat, "user", "the pineapple module")
    other = store.create_conversation(title="pineapple cake")["id"]
    store.add_message(other, "user", "a pineapple recipe")
    found = asyncio.run(search_archive(spaced_services, None, q="pineapple"))
    assert {item["id"] for item in found["items"]} == {chat, other}
    assert all(item["message_count"] == 1 for item in found["items"])


def test_the_interrupted_turns_of_every_space_are_recovered(spaced_services):
    from engine.agents.runs.turn_journal import TurnJournal, recover_interrupted_work

    journal = TurnJournal(spaced_services.database)
    store = spaced_services.conversations
    chat = _carlegid_chat(spaced_services)["id"]
    for space, conversation in ((CarlEgid, chat), (None, store.create_conversation(title="p")["id"])):
        with chat_space(space):
            journal.begin(conversation, None, {}, request_text="go", request_seq=1)
    restarted = TurnJournal(spaced_services.database)              # the next start: nothing live in it
    recovered = recover_interrupted_work(spaced_services, restarted)
    assert {item.get("space") for item in recovered} == {CarlEgid, spaced_services.database.default_space}
    assert chat in restarted.interrupted_ids()


def test_without_the_router_nothing_changes(services):
    assert not space_routing.routed(services.database) and not interlocutors.enabled(services)
    chat = services.conversations.create_conversation(title="plain")
    assert interlocutors.annotate(services, chat) is chat
    assert interlocutors.space_for(services, chat["id"], None, "carlegid") is None
    assert space_routing.gather(services.database, lambda: 1) == [1]
    assert not services.database.query("SELECT 1 FROM chat_spaces")
