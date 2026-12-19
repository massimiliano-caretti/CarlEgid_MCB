"""
PC-4.3: shared knowledge bases with group permissions (engine/knowledge/index_collection_groups.py). anna owns the
collection "Handbook" (one folder, personal.md left out); the group Sales may read it (sara), the group Editors may
write it (luca); marco is in no granted group. Every way into the collection's content answers sara and luca and
gives marco nothing: the listing, the chat's search_documents and automatic document context, read_document, the
citation link (document_path_for), the inspector and its query test, list_knowledge_sources. Writers rename it and
choose its folders, never delete it; a membership change (the sign-in's group sync) applies at once; the groups'
limit on shared collections (FEAT-19) applies to a group's grant as to a member; the migration is idempotent and an
older engine still reads the collections.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.security.auth import user_groups
from tests.unit.knowledge.test_document_rag import FakeClient, make_index, write
from tests.unit.knowledge.test_mcp_share_check import CLEAN, PERSONAL

QUERY = "Mario Rossi contacts IBAN recipes flour"


@pytest.fixture()
def shared(services, tmp_path):
    knowledge = services.knowledge
    knowledge._client = FakeClient()
    knowledge.options.reranker = "off"
    services.settings.knowledge.query_decomposition = "off"
    if knowledge.collection_gate is None:                                  # wired by the engine's services
        knowledge.collection_gate = user_groups.collection_gate(services)
    users = {name: services.users.register(name, "password123-test-passphrase")["id"] for name in ("anna", "sara", "luca", "marco")}
    folder = tmp_path / "anna_docs"
    personal = write(folder, "personal.md", PERSONAL)
    clean = write(folder, "clean.md", CLEAN)
    source = knowledge.add_source(str(folder), users["anna"])
    asyncio.run(knowledge.index_source(source["id"]))
    collection = knowledge.create_collection("Handbook", users["anna"])
    knowledge.set_collection_sources(collection["id"], [source["id"]], users["anna"])
    knowledge.set_collection_exclusions(collection["id"], [str(personal)], users["anna"])
    sales = user_groups.create(services, "Sales")
    editors = user_groups.create(services, "Editors")
    user_groups.update(services, sales["id"], members=[users["sara"]])
    user_groups.update(services, editors["id"], members=[users["luca"]])
    knowledge.set_collection_groups(collection["id"], None, {sales["id"]: "read", editors["id"]: "write"})
    chats = {}
    for name, user_id in users.items():
        chat = services.conversations.create_conversation(title="docs", user_id=user_id)
        services.conversations.update_conversation(chat["id"], knowledge_collection=collection["id"])
        chats[name] = services.conversations.get_conversation(chat["id"])
    return SimpleNamespace(services=services, knowledge=knowledge, users=users, chats=chats, collection=collection,
                           source=source, clean=clean, personal=personal, sales=sales, editors=editors)


def _run_tool(s, name, user, arguments, conversation=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = s.chats[user] if conversation is None else conversation
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=s.services, emit=emit,
                          user_id=s.users[user], restricted=True)
    return asyncio.run(s.services.tools.get(name).run(arguments, context))


def test_access_levels_and_the_listing(shared):
    s, cid = shared, shared.collection["id"]
    access = {name: s.knowledge.collection_access(cid, user_id) for name, user_id in s.users.items()}
    assert access == {"anna": "owner", "sara": "read", "luca": "write", "marco": None}
    listed = {name: s.knowledge.list_collections(user_id) for name, user_id in s.users.items()}
    assert listed["marco"] == []                                           # outside the groups: nothing at all
    assert [(c["name"], c["access"], c["via_groups"]) for c in listed["sara"]] == [("Handbook", "read", ["Sales"])]
    assert [(c["access"], c["shared_by"]) for c in listed["luca"]] == [("write", s.users["anna"])]
    assert listed["anna"][0]["access"] == "owner" and listed["anna"][0]["shared_groups"] == 2
    assert s.knowledge.collection_for_user(cid, s.users["marco"]) is None
    assert s.knowledge.collection_source_ids(cid, s.users["marco"]) is None          # searches only his own
    assert s.knowledge.collection_for_user(cid, s.users["sara"])["name"] == "Handbook"
    assert [row["name"] for row in s.knowledge.shared_collections()] == ["Handbook"]  # the FEAT-19 groups can limit it


def test_search_documents_answers_the_groups_and_nobody_else(shared):
    s = shared
    sara = _run_tool(s, "search_documents", "sara", {"query": QUERY}).output
    assert "clean.md" in sara and "personal.md" not in sara                # the left-out file stays hidden
    marco = _run_tool(s, "search_documents", "marco", {"query": QUERY})
    assert "clean.md" not in marco.output and "anna_docs" not in marco.output
    by_name = _run_tool(s, "search_documents", "marco", {"query": QUERY, "collection": "Handbook"})
    assert not by_name.ok and "no collection named 'Handbook'" in by_name.output
    # A chat without a collection: the collection named in the call, shared through the group, is searched
    plain = s.services.conversations.create_conversation(title="plain", user_id=s.users["sara"])
    named = _run_tool(s, "search_documents", "sara", {"query": QUERY, "collection": "handbook"}, plain).output
    assert "clean.md" in named and "personal.md" not in named


def test_automatic_document_context_and_read_document(shared):
    from engine.agents.chat.runner import ChatRunner
    import engine.agents.chat.turn_context as turn_context

    s = shared
    runner = ChatRunner(s.services)

    def hits(name):
        return [hit.path.rsplit("/", 1)[-1] for hit in asyncio.run(
            runner._relevant_document_hits(QUERY, s.users[name], s.chats[name]))]

    original = turn_context.DOCUMENT_RELEVANCE_THRESHOLD
    turn_context.DOCUMENT_RELEVANCE_THRESHOLD = -1.0          # fake embeddings: every excerpt counts as relevant
    try:
        assert "clean.md" in hits("luca") and "personal.md" not in hits("luca")
        assert hits("marco") == []
    finally:
        turn_context.DOCUMENT_RELEVANCE_THRESHOLD = original
    assert "Mix flour" in _run_tool(s, "read_document", "sara", {"name": "clean.md"}).output
    assert not _run_tool(s, "read_document", "sara", {"name": "personal.md"}).ok
    marco = _run_tool(s, "read_document", "marco", {"name": "clean.md"})
    assert not marco.ok and "Mix flour" not in marco.output


def test_the_citation_link_opens_only_what_the_search_shows(shared):
    s = shared
    clean, personal = str(s.clean), str(s.personal)
    assert s.knowledge.document_path_for(clean, s.users["sara"]) is not None
    assert s.knowledge.document_path_for(clean, s.users["luca"]) is not None
    assert s.knowledge.document_path_for(clean, s.users["marco"]) is None            # outside the groups
    assert s.knowledge.document_path_for(personal, s.users["sara"]) is None          # left out of the collection
    assert s.knowledge.document_path_for(personal, s.users["anna"]) is not None      # its owner


def test_inspector_and_query_test(shared):
    from engine.knowledge.inspector import inspect_file, query_test

    s = shared
    source_id = s.source["id"]
    assert inspect_file(s.knowledge, source_id, str(s.clean), s.users["sara"])["indexed"]
    assert inspect_file(s.knowledge, source_id, str(s.personal), s.users["sara"]) is None
    assert inspect_file(s.knowledge, source_id, str(s.clean), s.users["marco"]) is None
    result = asyncio.run(query_test(s.knowledge, QUERY, s.users["sara"], s.collection["id"], rerank=False))
    assert result is not None and all(not hit["path"].endswith("personal.md") for hit in result["hits"])
    assert asyncio.run(query_test(s.knowledge, QUERY, s.users["marco"], s.collection["id"], rerank=False)) is None
    assert asyncio.run(query_test(s.knowledge, QUERY, s.users["marco"], None, source_id, rerank=False)) is None


def test_list_knowledge_sources_tool(shared):
    s = shared
    sara = _run_tool(s, "list_knowledge_sources", "sara", {}).output
    assert "Handbook: shared with you (read), 1 folders" in sara and "anna_docs" not in sara
    assert _run_tool(s, "list_knowledge_sources", "marco", {}).output == "No indexed folders."


def test_writers_rename_and_choose_folders_but_never_delete(shared):
    s, cid = shared, shared.collection["id"]
    luca, sara = s.users["luca"], s.users["sara"]
    assert s.knowledge.rename_collection(cid, "Team handbook", luca)["name"] == "Team handbook"
    assert s.knowledge.rename_collection(cid, "Mine now", sara) is None              # read only
    assert s.knowledge.update_collection(cid, luca, description="For the team")["description"] == "For the team"
    assert s.knowledge.update_collection(cid, sara, description="x") is None
    folders = s.knowledge.collection_folders(cid, luca)
    assert [(f["id"], f["in_collection"]) for f in folders] == [(s.source["id"], True)]
    assert s.knowledge.collection_folders(cid, sara) is None
    assert s.knowledge.set_collection_sources(cid, [], luca)["source_ids"] == []
    chosen = s.knowledge.set_collection_sources(cid, [s.source["id"], "not-annas"], luca)
    assert chosen["source_ids"] == [s.source["id"]]                                  # only anna's folders
    assert s.knowledge.set_collection_exclusions(cid, [], luca) is None              # left-out files: the owner's
    assert s.knowledge.delete_collection(cid, luca) is False
    s.knowledge.set_collection_groups(cid, s.sales["id"], {s.sales["id"]: "read"})  # the owning group wins: write
    assert s.knowledge.collection_access(cid, sara) == "write"
    assert s.knowledge.collection_access(cid, luca) is None                          # Editors no longer listed
    assert s.knowledge.delete_collection(cid, s.users["anna"]) is True
    assert s.knowledge.list_collections(sara) == []
    assert not s.knowledge._db.query("SELECT 1 FROM knowledge_collection_groups WHERE collection_id = ?", (cid,))


def test_membership_changes_apply_at_once(shared):
    """The sign-in's group sync (sso_groups.py) goes through change_membership: the next check follows it."""
    s, cid = shared, shared.collection["id"]
    user_groups.change_membership(s.services, s.users["sara"], remove=[s.sales["id"]])
    user_groups.change_membership(s.services, s.users["marco"], add=[s.sales["id"]])
    assert s.knowledge.collection_access(cid, s.users["sara"]) is None
    assert s.knowledge.document_path_for(str(s.clean), s.users["sara"]) is None
    assert s.knowledge.collection_access(cid, s.users["marco"]) == "read"
    user_groups.delete(s.services, s.editors["id"])                                   # its grants go with it
    assert s.knowledge.collection_access(cid, s.users["luca"]) is None
    assert {g["name"] for g in s.knowledge.collection_groups(cid)["groups"]} == {"Sales"}


def test_the_groups_limit_on_shared_collections_applies_to_group_grants(shared):
    s, cid = shared, shared.collection["id"]
    other = s.knowledge.create_collection("Other", s.users["anna"])
    limit = user_groups.create(s.services, "Limited")
    user_groups.update(s.services, limit["id"], members=[s.users["sara"]], grants={"collection": [other["id"]]})
    assert s.knowledge.collection_access(cid, s.users["sara"]) is None               # her groups list another one
    assert s.knowledge.document_path_for(str(s.clean), s.users["sara"]) is None
    view = s.knowledge.collection_groups(cid)
    sales = next(g for g in view["groups"] if g["name"] == "Sales")
    assert (sales["access"], sales["members"], sales["reach"], sales["limited"]) == ("read", 1, 0, 1)
    assert view["people"] == 1                                                         # luca only
    user_groups.update(s.services, limit["id"], grants={"collection": [other["id"], cid]})
    assert s.knowledge.collection_access(cid, s.users["sara"]) == "read"


def test_the_groups_view_and_its_checks(shared):
    s, cid = shared, shared.collection["id"]
    view = s.knowledge.collection_groups(cid)
    assert view["owner_group"] is None and view["people"] == 2 and view["member_accounts"] == 0
    assert [(g["name"], g["access"], g["reach"]) for g in view["groups"]] == [("Editors", "write", 1),
                                                                               ("Sales", "read", 1)]
    with pytest.raises(ValueError):
        s.knowledge.set_collection_groups(cid, None, {"no-such-group": "read"})
    with pytest.raises(ValueError):
        s.knowledge.set_collection_groups(cid, None, {s.sales["id"]: "admin"})
    with pytest.raises(ValueError):
        s.knowledge.set_collection_groups(cid, "no-such-group", {})
    assert s.knowledge.collection_access(cid, s.users["sara"]) == "read"              # a refused change: unchanged
    cleared = s.knowledge.set_collection_groups(cid, None, {s.sales["id"]: ""})
    assert cleared["people"] == 0 and s.knowledge.list_collections(s.users["sara"]) == []
    assert s.knowledge.set_collection_groups("nope", None, {}) is None
    s.knowledge.add_collection_member(cid, s.users["marco"], s.users["anna"])        # per-account sharing: unchanged
    assert s.knowledge.collection_access(cid, s.users["marco"]) == "read"
    assert s.knowledge.collection_groups(cid)["people"] == 1


def test_the_migration_is_idempotent_and_an_older_engine_reads_the_collections(tmp_path):
    from engine.knowledge.knowledge_index import KNOWLEDGE_STEPS, KnowledgeIndex
    from engine.storage.migrations import meta_version, migrate

    index, client, database = make_index(tmp_path)
    collection = index.create_collection("Papers", "anna")
    group = user_groups.create(SimpleNamespace(database=database), "Lab")
    index.set_collection_groups(collection["id"], group["id"], {})
    read, write_version = meta_version("knowledge_index")
    with database.lock:
        assert read(database._connection) == len(KNOWLEDGE_STEPS) >= 3
        # An older engine (two steps) opens the database as it is and reads its collections unchanged
        assert migrate(database._connection, KNOWLEDGE_STEPS[:2], "knowledge_index", read=read,
                       write=write_version) == len(KNOWLEDGE_STEPS)
    rows = database.query("SELECT * FROM knowledge_collections WHERE user_id IS ?", ("anna",))
    assert [row["name"] for row in rows] == ["Papers"]
    # Applied again (a restore, a second start): nothing changes, the grants stay
    KnowledgeIndex(database, client, "fake-embed", [], options=index.options)
    KNOWLEDGE_STEPS[2].apply(database._connection)
    assert index.collection_groups(collection["id"])["owner_group"] == group["id"]
