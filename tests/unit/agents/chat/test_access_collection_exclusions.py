"""
D17: the files left out of a shared collection are hidden ONLY from its members. The owner's own chats that use the
collection (search_documents, the automatic document context, the Documents search and the inspector) keep finding
them; a member can neither find nor open them.
"""

from __future__ import annotations

import asyncio

import pytest
from tests.unit.knowledge.test_document_rag import FakeClient, write
from tests.unit.knowledge.test_mcp_share_check import CLEAN, PERSONAL, _shared_index

QUERY = "Mario Rossi contacts IBAN"


def _paths(hits):
    return [hit.path.rsplit("/", 1)[-1] for hit in hits]


def test_index_search_owner_view_keeps_the_excluded_files(tmp_path):
    index, collection, paths = _shared_index(tmp_path)
    index.set_collection_exclusions(collection["id"], [str(paths["personal"])], "anna")
    member_view = asyncio.run(index.search(QUERY, "anna", collection_id=collection["id"], rerank=False))
    owner_view = asyncio.run(index.search(QUERY, "anna", collection_id=collection["id"], rerank=False, owner_view=True))
    assert "personal.md" not in _paths(member_view)            # default: hidden (the safe side)
    assert "personal.md" in _paths(owner_view)


@pytest.fixture()
def shared(services, tmp_path):
    """anna owns a collection with a left-out file and shares it with marco; one chat each selects it."""
    knowledge = services.knowledge
    knowledge._client = FakeClient()
    knowledge.options.reranker = "off"
    services.settings.knowledge.query_decomposition = "off"
    anna = services.users.register("anna", "password123-test-passphrase")
    marco = services.users.register("marco", "password123-test-passphrase")
    folder = tmp_path / "anna_docs"
    personal = write(folder, "personal.md", PERSONAL)
    write(folder, "clean.md", CLEAN)
    source = knowledge.add_source(str(folder), anna["id"])
    asyncio.run(knowledge.index_source(source["id"]))
    collection = knowledge.create_collection("Home", anna["id"])
    knowledge.set_collection_sources(collection["id"], [source["id"]], anna["id"])
    knowledge.set_collection_exclusions(collection["id"], [str(personal)], anna["id"])
    knowledge.add_collection_member(collection["id"], marco["id"], anna["id"])
    chats = {}
    for user in (anna, marco):
        chat = services.conversations.create_conversation(title="docs", user_id=user["id"])
        services.conversations.update_conversation(chat["id"], knowledge_collection=collection["id"])
        chats[user["username"]] = (user["id"], services.conversations.get_conversation(chat["id"]))
    return chats, personal, collection


def _tool_search(services, user_id, conversation):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          user_id=user_id, restricted=user_id is not None)
    return asyncio.run(services.tools.get("search_documents").run({"query": QUERY}, context)).output


def test_search_documents_owner_sees_member_does_not(services, shared):
    chats, _, _ = shared
    owner_output = _tool_search(services, *chats["anna"])
    member_output = _tool_search(services, *chats["marco"])
    assert "personal.md" in owner_output
    assert "personal.md" not in member_output and "clean.md" in member_output


def test_automatic_document_context_owner_sees_member_does_not(services, shared):
    from engine.agents.chat.runner import ChatRunner

    chats, _, _ = shared
    runner = ChatRunner(services)

    def hits(name):
        user_id, conversation = chats[name]
        return _paths(asyncio.run(runner._relevant_document_hits(QUERY + " phone", user_id, conversation)))

    import engine.agents.chat.turn_context as turn_context
    original = turn_context.DOCUMENT_RELEVANCE_THRESHOLD
    turn_context.DOCUMENT_RELEVANCE_THRESHOLD = -1.0          # fake embeddings: every excerpt counts as relevant
    try:
        assert "personal.md" in hits("anna")
        assert "personal.md" not in hits("marco")
    finally:
        turn_context.DOCUMENT_RELEVANCE_THRESHOLD = original


def test_member_still_cannot_open_the_excluded_file(services, shared):
    chats, personal, _ = shared
    knowledge = services.knowledge
    assert knowledge.document_path_for(str(personal), chats["marco"][0]) is None
    assert knowledge.document_path_for(str(personal), chats["anna"][0]) is not None


def test_dialog_text_says_members_only():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[4] / "interface" / "js" / "components" / "documents_panel.js").read_text()
    assert "also for your own chats" not in source
    assert "Checked files are hidden from the members of the collection" in source


def test_a_member_whose_groups_leave_the_collection_out_cannot_open_its_files(services, shared):
    """The citation link (/api/knowledge/open) applies the same group limit as the search (FEAT-19): a shared
    collection the member's groups do not list opens nothing, and opens again when a group lists it."""
    from engine.security.auth import user_groups

    chats, personal, collection = shared
    knowledge = services.knowledge
    clean = str(personal.with_name("clean.md"))
    marco = chats["marco"][0]
    if knowledge.collection_gate is None:                                  # wired by the engine's services
        knowledge.collection_gate = user_groups.collection_gate(services)
    assert knowledge.document_path_for(clean, marco) is not None          # no group: every share opens
    other = knowledge.create_collection("Other", chats["anna"][0])
    group = user_groups.create(services, "Readers")
    user_groups.update(services, group["id"], members=[marco], grants={"collection": [other["id"]]})
    assert knowledge.document_path_for(clean, marco) is None              # the group lists another collection only
    assert knowledge.document_path_for(clean, chats["anna"][0]) is not None   # the owner: never limited
    user_groups.update(services, group["id"], grants={"collection": [other["id"], collection["id"]]})
    assert knowledge.document_path_for(clean, marco) is not None
