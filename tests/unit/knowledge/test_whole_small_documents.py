"""
FEAT-6: a collection's "whole small documents" switch (off by default): the documents of the collection up to its
limit in characters go whole into the automatic document context of the turn, in place of their passages
(engine/knowledge/whole_document.py small_documents, engine/agents/chat/turn_context.py), within a total for all of
them and then the turn's context budget. Scope: only the collection's own folders, never a file the collection leaves
out for its members. The switch and the limit are saved per collection (PATCH /api/knowledge/collections/{id}).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from engine.knowledge import whole_document
from tests.unit.knowledge.test_document_rag import FakeClient, write

SHORT = "Opening hours of the lab: Monday to Friday, 8 to 18. The badge is collected at the front desk."
CONTRACT = "The rent is due on the fifth day of each month. The deposit is three months of rent. " * 8
LONG = "\n\n".join(f"Chapter {n}. " + " ".join(f"word{n}_{k}" for k in range(60)) for n in range(40))


@pytest.fixture()
def home(services, tmp_path):
    """A collection over one folder (two short documents and a long one); a second folder outside it."""
    knowledge = services.knowledge
    knowledge._client = FakeClient()
    knowledge.options.reranker = "off"
    services.settings.knowledge.query_decomposition = "off"
    folder, other = tmp_path / "home_docs", tmp_path / "other_docs"
    write(folder, "lab.md", SHORT)
    write(folder, "contract.md", CONTRACT)
    write(folder, "book.md", LONG)
    write(other, "outside.md", "A short note in a folder outside the collection.")
    sources = []
    for path in (folder, other):
        source = knowledge.add_source(str(path), None)
        asyncio.run(knowledge.index_source(source["id"]))
        sources.append(source)
    collection = knowledge.create_collection("Home", None)
    knowledge.set_collection_sources(collection["id"], [sources[0]["id"]], None)
    return knowledge, knowledge.get_collection(collection["id"], None), folder


def _names(hits) -> list[str]:
    return [Path(hit.path).name for hit in hits]


def test_the_switch_and_its_limit_are_saved_per_collection(home):
    knowledge, collection, _ = home
    assert collection["whole_small_documents"] == 0 and collection["whole_document_limit"] is None    # off by default
    saved = knowledge.update_collection(collection["id"], None, whole_small_documents=True, whole_document_limit=10)
    assert saved["whole_small_documents"] == 1 and saved["whole_document_limit"] == 500          # clamped
    saved = knowledge.update_collection(collection["id"], None, whole_document_limit=10 ** 9)
    assert saved["whole_document_limit"] == 100_000 and saved["whole_small_documents"] == 1
    saved = knowledge.update_collection(collection["id"], None, whole_document_limit=0, whole_small_documents=False)
    assert saved["whole_small_documents"] == 0 and saved["whole_document_limit"] is None          # 0 = the setting
    assert knowledge.update_collection(collection["id"], "someone else", whole_small_documents=True) is None


def test_off_nothing_on_the_small_documents_of_the_scope_whole(home):
    knowledge, collection, _ = home
    assert whole_document.small_documents(knowledge, collection, True, 6000, 24000) == []
    collection = knowledge.update_collection(collection["id"], None, whole_small_documents=True)
    hits = whole_document.small_documents(knowledge, collection, True, 6000, 24000, floor=0.62)
    assert _names(hits) == ["lab.md", "contract.md"]                 # shortest first; the book and outside.md never
    assert hits[0].text == SHORT and " ".join(hits[1].text.split()) == " ".join(CONTRACT.split())
    assert all(hit.whole and hit.location == whole_document.WHOLE_LOCATION and hit.score == 0.62 for hit in hits)


def test_the_limit_and_the_total(home):
    knowledge, collection, _ = home
    collection = knowledge.update_collection(collection["id"], None, whole_small_documents=True,
                                             whole_document_limit=500)
    assert _names(whole_document.small_documents(knowledge, collection, True, 6000, 24000)) == ["lab.md"]
    collection = knowledge.update_collection(collection["id"], None, whole_document_limit=0)      # the setting's 6000
    assert _names(whole_document.small_documents(knowledge, collection, True, 6000, 24000)) == ["lab.md", "contract.md"]
    assert _names(whole_document.small_documents(knowledge, collection, True, 100_000, 24000)) == ["lab.md", "contract.md"]
    assert _names(whole_document.small_documents(knowledge, collection, True, 100_000, 10 ** 6)) == ["lab.md", "contract.md",
                                                                                                     "book.md"]
    assert _names(whole_document.small_documents(knowledge, collection, True, 6000, len(CONTRACT))) == ["lab.md"]
    found = {str(home[2] / "contract.md"): 0.81}                       # the turn's search found the contract: first
    hits = whole_document.small_documents(knowledge, collection, True, 6000, len(CONTRACT) + 10, found, 0.62)
    assert _names(hits) == ["contract.md"] and hits[0].score == 0.81


def test_a_member_never_gets_a_file_the_collection_leaves_out(services, home):
    knowledge, collection, folder = home
    owner = services.users.register("owner_user", "password123-test-passphrase")
    member = services.users.register("member_user", "password123-test-passphrase")
    source = knowledge.add_source(str(folder), owner["id"])
    asyncio.run(knowledge.index_source(source["id"]))
    shared = knowledge.create_collection("Shared", owner["id"])
    knowledge.set_collection_sources(shared["id"], [source["id"]], owner["id"])
    knowledge.set_collection_exclusions(shared["id"], [str(folder / "lab.md")], owner["id"])
    knowledge.add_collection_member(shared["id"], member["id"], owner["id"])
    shared = knowledge.update_collection(shared["id"], owner["id"], whole_small_documents=True)
    assert "lab.md" in _names(whole_document.small_documents(knowledge, shared, True, 6000, 24000))
    as_member = knowledge.collection_for_user(shared["id"], member["id"])
    assert _names(whole_document.small_documents(knowledge, as_member, False, 6000, 24000)) == ["contract.md"]


def test_the_turn_sends_them_whole_in_place_of_their_passages_within_the_budget(services, home):
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.chat.turn_context import documents_section
    from engine.llm.catalogue.model_registry import ModelInfo

    knowledge, collection, _ = home
    chat = services.conversations.create_conversation(title="docs")
    services.conversations.update_conversation(chat["id"], knowledge_collection=collection["id"])
    chat = services.conversations.get_conversation(chat["id"])
    runner = ChatRunner(services)
    question = "When is the rent due and how much is the deposit of the contract?"
    before = asyncio.run(runner._relevant_document_hits(question, None, chat))
    assert not any(hit.whole for hit in before)                         # off: the passages as before
    assert asyncio.run(runner._relevant_document_hits("thanks", None, chat)) == []
    knowledge.update_collection(collection["id"], None, whole_small_documents=True)
    hits = asyncio.run(runner._relevant_document_hits(question, None, chat))
    whole = [hit for hit in hits if hit.whole]
    assert _names(whole)[:2] == ["lab.md", "contract.md"] or _names(whole)[0] == "contract.md"
    assert not any(not hit.whole and Path(hit.path).name in ("lab.md", "contract.md") for hit in hits)
    assert [hit.whole for hit in hits] == sorted((hit.whole for hit in hits), reverse=True)     # whole ones first
    short = asyncio.run(runner._relevant_document_hits("thanks", None, chat))
    assert _names(short) == ["lab.md", "contract.md"]                  # a short message: no search, still whole
    section = documents_section(short)
    assert SHORT in section and "whole documents" in section and "(whole document)" in section

    model = ModelInfo(name="m", capabilities=["tools"], context_length=4096, parameter_size="8.0B")
    services.settings.agent.context_budget_share = 0.25
    roomy = runner._budget_context(model, "conversation", [], [], short, "", [])
    assert SHORT in roomy.documents and " ".join(CONTRACT.split()) in " ".join(roomy.documents.split())   # never cut at 900
    big = [replace(short[0], text=f"Part {n}. " + "word " * 1200, path=f"/docs/part{n}.md") for n in range(2)]
    tight = runner._budget_context(model, "conversation", [], [], big, "", [])
    assert len(tight.documents) < len(documents_section(big))           # the turn's budget still decides
    assert "whole document, shortened" in tight.documents or "part1.md" not in tight.documents


def test_the_collection_route_saves_the_switch_and_lists_it(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        body = api.post("/api/auth/register", json={"username": "owner_user", "password": "secret1234-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        created = api.post("/api/knowledge/collections", json={"name": "Home"}, headers=headers).json()
        assert created["whole_small_documents"] == 0
        url = f"/api/knowledge/collections/{created['id']}"
        saved = api.patch(url, json={"whole_small_documents": True, "whole_document_limit": 3000}, headers=headers)
        assert saved.status_code == 200, saved.text
        assert saved.json()["whole_small_documents"] == 1 and saved.json()["whole_document_limit"] == 3000
        kept = api.patch(url, json={"description": "short notes"}, headers=headers).json()   # untouched by other fields
        assert kept["whole_small_documents"] == 1 and kept["whole_document_limit"] == 3000
        listed = api.get("/api/knowledge/collections", headers=headers).json()
        assert listed[0]["whole_small_documents"] == 1
        off = api.patch(url, json={"whole_small_documents": False, "whole_document_limit": 0}, headers=headers).json()
        assert off["whole_small_documents"] == 0 and off["whole_document_limit"] is None
