"""
Trust in document answers (To-do list 2, block 4, T1-T7):

  T1 evidence card per answer: queries, sub-questions, excerpts with their ranks (dense / BM25 / exact / fused /
     reranked), reranker, grounding result, the automatic document context;
  T2 citations: the [n] numbers map to file, position and page; the engine serves an indexed document to its owner;
  T3 "Documents only" switch per chat: turn note, not-found enforced, inferences apart;
  T4 grounding: the card carries the flagged sentences (marked inline by the interface); optional regeneration;
  T5 versions: excerpts from dated versions of the same document are grouped, the newest named;
  T6 collections: description, instructions, preferred model, sharing with other users of the computer;
  T7 per-source sync on/off and refresh interval.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from tests.unit.knowledge.test_document_rag import (
    MODEL,
    ScriptedModel,
    call_chunk,
    drain,
    make_index,
    offline,
    text_chunk,
    write,
)


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# T1 / T2 / T5: evidence bookkeeping
# --------------------------------------------------------------------------- #

def test_evidence_entries_versions_and_citations():
    from engine.knowledge.evidence import (KIND_AUTOMATIC, KIND_TOOL, EvidenceRegistry, SearchRecord, citations,
                                           evidence_card, hit_entry, page_of, record_search, version_note, versions)
    from engine.knowledge.knowledge_index import SearchHit

    assert page_of("page 3") == 3 and page_of("page 12 (OCR)") == 12 and page_of("slide 2") is None and page_of("") is None
    hit = SearchHit("Price per ream 4.55 EUR", "/w/contract_nordic_2025.pdf", "page 1", 0.81, "Supply contract 2025", "c2",
                    date="2025-01-10", author="Nordic", title="Supply contract Nordic Paper 2025")
    trace = {"ranks": {"c2": {"dense": 1, "bm25": 2, "fused": 1}}, "reranker": "local:bge-reranker-v2-m3"}
    entry = hit_entry(2, hit, trace)
    assert entry["n"] == 2 and entry["name"] == "contract_nordic_2025.pdf" and entry["page"] == 1 and entry["ranks"] == {"dense": 1, "bm25": 2, "fused": 1}
    older = hit_entry(1, SearchHit("Price per ream 4.20 EUR", "/w/contract_nordic_2024.pdf", "page 1", 0.7, "", "c1",
                                   date="2024-01-10", title="Supply contract Nordic Paper 2024"))
    other = hit_entry(3, SearchHit("Rent 950", "/h/lease.md", "lines 1-3", 0.5, "", "c3", date="2025-06-01", title="Lease"))
    groups = versions([older, entry, other])
    assert len(groups) == 1 and [item["n"] for item in groups[0]["items"]] == [1, 2] and groups[0]["newest"] == 2
    assert version_note(groups) == "Note: [1] (2024-01-10), [2] (2025-01-10) look like versions of the same document; the newest is [2]."
    assert versions([older, other]) == [] and version_note([]) == ""
    registry = EvidenceRegistry()
    record_search(registry, "chat1", KIND_AUTOMATIC, "rent of the flat", [], [SearchHit("Rent 950", "/h/lease.md", "lines 1-3", 0.6)], None)
    record_search(registry, "chat1", KIND_TOOL, "contract price", ["price 2024", "price 2025"], [hit, SearchHit("x", "/h/lease.md", "lines 1-3", 0.4)],
                  trace, {"types": [".pdf"]}, 0.012)
    registry.record(None, SearchRecord(KIND_TOOL, "ignored"))                 # no chat: not recorded
    records = registry.take("chat1")
    assert [r.kind for r in records] == [KIND_AUTOMATIC, KIND_TOOL] and registry.take("chat1") == []
    cited = citations(records)
    assert [c["n"] for c in cited] == [1, 2] and cited[0]["path"] == hit.path          # the last tool search numbers the [n]
    assert citations(records[:1])[0]["path"] == "/h/lease.md"                            # else the automatic excerpts
    card = evidence_card(records, {"checked": 3, "unsupported": ["The deposit is 3000 euros."], "documents_only": False}, False)
    assert card["kind"] == "evidence" and card["excerpts"] == 3 and card["documents"] == 2 and card["versions"] == []
    assert card["searches"][1]["reranker"] == "local:bge-reranker-v2-m3" and card["searches"][1]["filters"] == {"types": [".pdf"]}
    assert card["grounding"]["unsupported"] == ["The deposit is 3000 euros."] and evidence_card([]) is None


def test_search_trace_and_title(tmp_path):
    index, _, _ = make_index(tmp_path)
    write(tmp_path / "docs", "lease.md", "# Lease of the flat\n\nThe monthly rent is 950 euros, due on the 5th.\n")
    write(tmp_path / "docs", "garden.md", "# Garden\n\nThe roses are planted in March.\n")
    run(index.index_source(index.add_source(str(tmp_path / "docs"), None)["id"]))
    trace: dict = {}
    hits = run(index.search("monthly rent 950", None, top_k=2, trace=trace))
    assert hits[0].title == "Lease of the flat" and trace["queries"] == ["monthly rent 950"]
    ranks = trace["ranks"][hits[0].chunk_id]
    assert ranks["fused"] == 1 and ranks.get("dense") == 1 and ranks.get("bm25") == 1 and trace["reranker"] == ""


def test_search_tool_records_evidence_and_notes_versions(services, tmp_path, monkeypatch):
    from tests.unit.knowledge.test_document_rag import FakeClient

    from engine.knowledge.evidence import KIND_TOOL
    from engine.tools.personal.knowledge import SearchDocumentsTool

    services.knowledge._client = FakeClient()
    folder = tmp_path / "work"
    old = write(folder, "contract_nordic_2024.md", "# Supply contract Nordic Paper 2024\n\nPrice per ream: 4.20 EUR.\n")
    new = write(folder, "contract_nordic_2025.md", "# Supply contract Nordic Paper 2025\n\nPrice per ream: 4.55 EUR.\n")
    os.utime(old, (1_705_000_000, 1_705_000_000))
    os.utime(new, (1_736_500_000, 1_736_500_000))
    run(services.knowledge.index_source(services.knowledge.add_source(str(folder), None)["id"]))
    from tests.unit.knowledge.test_document_quality import tool_context
    context = tool_context(services)
    result = run(SearchDocumentsTool().run({"query": "Nordic Paper price per ream"}, context))
    assert "look like versions of the same document; the newest is" in result.output
    records = services.knowledge.evidence.take(context.conversation_id)
    assert len(records) == 1 and records[0].kind == KIND_TOOL and [h["n"] for h in records[0].hits] == [1, 2]
    assert {h["date"] for h in records[0].hits} == {"2024-01-11", "2025-01-10"}


# --------------------------------------------------------------------------- #
# T3: documents only
# --------------------------------------------------------------------------- #

def test_documents_only_notes_and_not_found_detection():
    from engine.agents.modes.documents_only import (DOCUMENTS_ONLY_NOTE, DOCUMENTS_ONLY_OFF_NOTE, DOCUMENTS_ONLY_REMINDER,
                                              documents_only_turn_note, says_not_found, update_documents_only)

    assert documents_only_turn_note(False, True) == DOCUMENTS_ONLY_NOTE and documents_only_turn_note(True, True) == DOCUMENTS_ONLY_REMINDER
    assert documents_only_turn_note(True, False) == DOCUMENTS_ONLY_OFF_NOTE and documents_only_turn_note(False, False) == ""
    assert says_not_found("This is not found in your documents.") and says_not_found("Non ho trovato nulla nei documenti.")
    assert says_not_found("Je n'ai pas trouvé cette information.") and not says_not_found("The rent is 950 euros [1].")
    updates = []
    conversations = SimpleNamespace(update_conversation=lambda cid, **fields: updates.append((cid, fields)))
    assert update_documents_only(conversations, {"id": "c1", "documents_only": 0}, True) == DOCUMENTS_ONLY_NOTE
    assert updates == [("c1", {"documents_only": True})]
    assert update_documents_only(conversations, {"id": "c1", "documents_only": 1}, True) == DOCUMENTS_ONLY_REMINDER
    assert len(updates) == 1


def document_services(services, monkeypatch, tmp_path, recorder):
    knowledge = services.knowledge
    knowledge.options.reranker = "off"
    write(tmp_path / "home", "lease.txt", "Lease of the flat: the monthly rent is 850 euros, due on the 5th.")
    home = knowledge.add_source(str(tmp_path / "home"), None)
    offline(services, monkeypatch, recorder)
    run(knowledge.index_source(home["id"]))
    return home


def test_documents_only_turns_carry_the_note_and_enforce_the_documents(services, monkeypatch, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.agents.modes.documents_only import DOCUMENTS_ONLY_NOTE, DOCUMENTS_ONLY_REMINDER

    recorder = ScriptedModel([
        call_chunk("search_documents", {"query": "monthly rent of the lease"}),
        text_chunk("The monthly rent is 850 euros, due on the 5th [1]. Inference: the yearly cost is 10200 euros."),
        text_chunk("The capital of France is Paris."),                       # no search, no excerpt: not from the documents
        text_chunk("That is not found in your documents."),
    ])
    document_services(services, monkeypatch, tmp_path, recorder)
    runner = ChatRunner(services)

    def turn(cid, text, documents_only=True):
        return ChatTurnRequest(conversation_id=cid, message=text, model=MODEL, language="en", documents_only=documents_only)

    async def scenario():
        first = await drain(runner.stream_turn(turn(None, "What is the monthly rent in my lease?")))
        cid = first[0]["conversation"]["id"]
        second = await drain(runner.stream_turn(turn(cid, "What is the capital of France?")))
        third = await drain(runner.stream_turn(turn(cid, "And the deposit?")))
        return cid, first, second, third

    cid, first, second, third = run(scenario())
    for events in (first, second, third):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert services.conversations.get_conversation(cid)["documents_only"] == 1
    requests = [r for r in recorder.requests if r["main"]]
    assert DOCUMENTS_ONLY_NOTE in requests[0]["messages"][-1]["content"]
    assert DOCUMENTS_ONLY_REMINDER in requests[2]["messages"][-1]["content"]   # a later turn: the reminder only
    messages = services.conversations.list_messages(cid)
    assistant = [m["content"] for m in messages if m["role"] == "assistant" and m["content"]]
    notes = [text for text in assistant if text.startswith("> **Documents only**")]
    assert len(notes) == 1 and "not based on your documents" in notes[0]       # turn 2 only; turn 3 said "not found"
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "evidence"]
    assert len(cards) == 1 and cards[0]["documents_only"] and cards[0]["citations"][0]["n"] == 1
    assert cards[0]["citations"][0]["path"].endswith("lease.txt") and cards[0]["grounding"]["checked"] >= 1
    assert any(e["type"] == "attachment" and '"kind": "evidence"' in json.dumps(e) for e in first)   # streamed to the interface


def test_evidence_card_follows_a_normal_document_turn_and_regeneration_is_optional(services, monkeypatch, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    recorder = ScriptedModel([
        call_chunk("search_documents", {"query": "monthly rent of the lease"}),
        text_chunk("The monthly rent is 850 euros, due on the 5th [1]. The deposit is 3000 euros."),
    ])
    document_services(services, monkeypatch, tmp_path, recorder)
    revised = []

    async def chat(model, messages, tools=None, think=None, options=None, format=None):
        revised.append(messages[-1]["content"])
        return {"content": "The monthly rent is 850 euros, due on the 5th [1]. The deposit is not found in your documents."}

    services.ollama.chat = chat                                  # offline() bound the recorder's methods already
    services.settings.knowledge.grounding_regenerate = True
    runner = ChatRunner(services)
    events = run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="What is the monthly rent in my lease?",
                                                          model=MODEL, language="en"))))
    cid = events[0]["conversation"]["id"]
    assert events[-1]["type"] == "done"
    messages = services.conversations.list_messages(cid)
    assistant = [m["content"] for m in messages if m["role"] == "assistant" and m["content"]]
    assert any(text.startswith("> **Document check**") for text in assistant)
    assert assistant[-1].startswith("> **Revised answer**") and "not found in your documents" in assistant[-1]
    assert len(revised) == 1 and "The deposit is 3000 euros." in revised[0]
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "evidence"]
    assert len(cards) == 1 and cards[0]["grounding"]["unsupported"] == ["The deposit is 3000 euros."]
    tool_search = next(search for search in cards[0]["searches"] if search["kind"] == "tool")   # after the automatic one
    assert tool_search["hits"][0]["ranks"] and tool_search["query"] == "monthly rent of the lease"


# --------------------------------------------------------------------------- #
# T2 / T6 / T7: serving documents, collections, per-source sync (index and API)
# --------------------------------------------------------------------------- #

def test_document_path_is_served_only_to_its_owner(tmp_path):
    index, _, _ = make_index(tmp_path)
    inside = write(tmp_path / "docs", "lease.md", "# Lease\n\nRent 950.\n")
    outside = write(tmp_path / "elsewhere", "secret.md", "# Secret\n")
    index.add_source(str(tmp_path / "docs"), "anna")
    assert index.document_path_for(str(inside), "anna") == inside.resolve()
    assert index.document_path_for(str(outside), "anna") is None
    assert index.document_path_for(str(inside), "marco") is None and index.document_path_for(str(inside), None) is None
    assert index.document_path_for(str(tmp_path / "docs" / "missing.md"), "anna") is None


def test_collections_carry_description_instructions_model_and_sharing(tmp_path):
    index, _, _ = make_index(tmp_path)
    write(tmp_path / "docs", "lease.md", "# Lease\n\nThe monthly rent of the flat is 950 euros, due on the 5th of each month.\n")
    source = index.add_source(str(tmp_path / "docs"), "anna")
    run(index.index_source(source["id"]))
    collection = index.create_collection("Home", "anna")
    index.set_collection_sources(collection["id"], [source["id"]], "anna")
    updated = index.update_collection(collection["id"], "anna", description="House papers", instructions="Answer in Italian.",
                                      model="qwen3:8b")
    assert updated["description"] == "House papers" and updated["instructions"] == "Answer in Italian." and updated["model"] == "qwen3:8b"
    assert index.update_collection(collection["id"], "marco", description="x") is None
    assert index.add_collection_member(collection["id"], "marco", "anna") and index.collection_members(collection["id"]) == ["marco"]
    assert not index.add_collection_member(collection["id"], "marco", "marco")            # only the owner shares
    shared = [c for c in index.list_collections("marco") if c["id"] == collection["id"]]
    assert len(shared) == 1 and shared[0]["shared_by"] == "anna" and shared[0]["instructions"] == "Answer in Italian."
    own = next(c for c in index.list_collections("anna") if c["id"] == collection["id"])
    assert own["members"] == ["marco"] and "shared_by" not in own
    resolved = index.collection_for_user(collection["id"], "marco")
    assert resolved and resolved["user_id"] == "anna"
    assert index.collection_source_ids(collection["id"], "marco") == {source["id"]}
    hits = run(index.search("monthly rent", "anna", top_k=1, collection_id=collection["id"]))
    assert hits and hits[0].path.endswith("lease.md")
    assert index.remove_collection_member(collection["id"], "marco", "anna") and index.collection_members(collection["id"]) == []
    assert index.collection_for_user(collection["id"], "marco") is None


def test_chat_search_scope_uses_the_owner_of_a_shared_collection(services, tmp_path):
    from engine.knowledge.knowledge_index import chat_search_scope

    knowledge = services.knowledge
    source = knowledge.add_source(str(tmp_path), "anna")
    collection = knowledge.create_collection("Shared", "anna")
    knowledge.set_collection_sources(collection["id"], [source["id"]], "anna")
    knowledge.add_collection_member(collection["id"], "marco", "anna")
    assert chat_search_scope(services, {"knowledge_collection": collection["id"]}, "marco") == ("anna", None, collection["id"])
    assert chat_search_scope(services, {"knowledge_collection": collection["id"]}, "anna") == ("anna", None, collection["id"])
    assert chat_search_scope(services, {"knowledge_collection": collection["id"]}, "luca") == ("luca", None, collection["id"])


def test_sources_sync_settings_and_due_sources(tmp_path):
    index, _, _ = make_index(tmp_path)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = index.add_source(str(tmp_path / "a"), None)
    second = index.add_source(str(tmp_path / "b"), None)
    run(index.index_source(first["id"]))
    run(index.index_source(second["id"]))
    now = time.time()
    assert index.due_sources(now=now) == []                                   # just indexed: nothing due at 6 h
    assert [s["id"] for s in index.due_sources(now=now + 7 * 3600)] == [first["id"], second["id"]]
    assert index.update_source(first["id"], None, sync_enabled=False)["sync_enabled"] == 0
    assert index.update_source(second["id"], None, refresh_hours=1)["refresh_hours"] == 1.0
    assert [s["id"] for s in index.due_sources(now=now + 2 * 3600)] == [second["id"]]       # 1 h interval, first off
    assert index.update_source(first["id"], "someone", sync_enabled=True) is None
    listed = {s["id"]: s for s in index.list_sources(None)}
    assert listed[first["id"]]["sync_enabled"] == 0 and listed[second["id"]]["refresh_hours"] == 1.0


def test_trust_api_routes(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    (tmp_path / "papers").mkdir()
    document = write(tmp_path / "papers", "note.md", "# Note\n\nHello.\n")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        source = services.knowledge.add_source(str(tmp_path / "papers"), None)
        assert client.get(f"/api/knowledge/open?path={document}").status_code == 200
        assert client.get(f"/api/knowledge/open?path={tmp_path / 'other.md'}").status_code == 404
        patched = client.patch(f"/api/knowledge/sources/{source['id']}", json={"sync_enabled": False, "refresh_hours": 24}).json()
        assert patched["sync_enabled"] == 0 and patched["refresh_hours"] == 24.0
        assert client.patch("/api/knowledge/sources/nope", json={"sync_enabled": True}).status_code == 404
        created = client.post("/api/knowledge/collections", json={"name": "Papers"}).json()
        edited = client.patch(f"/api/knowledge/collections/{created['id']}",
                              json={"description": "Reading notes", "instructions": "Cite pages.", "model": "qwen3:8b"}).json()
        assert edited["description"] == "Reading notes" and edited["model"] == "qwen3:8b" and edited["name"] == "Papers"
        assert client.patch(f"/api/knowledge/collections/{created['id']}", json={"name": "Research"}).json()["name"] == "Research"
        assert client.get(f"/api/knowledge/collections/{created['id']}/members").json() == []
        services.users.register("marco", "password-123-test-passphrase")
        assert client.post(f"/api/knowledge/collections/{created['id']}/members", json={"username": "marco"}).status_code == 200
        assert client.post(f"/api/knowledge/collections/{created['id']}/members", json={"username": "nobody"}).status_code == 404
        members = client.get(f"/api/knowledge/collections/{created['id']}/members").json()
        assert [m["username"] for m in members] == ["marco"]
        assert client.delete(f"/api/knowledge/collections/{created['id']}/members/{members[0]['id']}").json() == {"removed": True}
        chat = client.post("/api/conversations", json={}).json()
        assert client.patch(f"/api/conversations/{chat['id']}", json={"documents_only": True}).json()["documents_only"] == 1


def test_interface_wires_the_evidence_card_and_the_switches():
    root = Path(__file__).resolve().parents[3] / "interface" / "js"
    views = (root / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert 'file.kind === "evidence"' in views and "renderEvidenceCard" in views and "markUnsupported" in views
    card = (root / "components" / "evidence_card.js").read_text(encoding="utf-8")
    assert "/api/knowledge/open?path=" in card and "#page=" in card and "mark.unsupported-claim" in card
    toolbar = (root / "components" / "toolbar.js").read_text(encoding="utf-8")
    assert 'key: "documentsOnly"' in toolbar
    controller = (root / "chat_controller.js").read_text(encoding="utf-8")
    assert "documents_only: Boolean(preferences.documentsOnly)" in controller and 'appState.setPreference("documentsOnly"' in controller
    state = (root / "state" / "app_state.js").read_text(encoding="utf-8")
    assert '"documentsOnly"' in state
    panel = (root / "components" / "documents_panel.js").read_text(encoding="utf-8")
    assert "updateKnowledgeSource" in panel and "updateKnowledgeCollection" in panel and "addKnowledgeCollectionMember" in panel
    client = (root / "api" / "engine_client.js").read_text(encoding="utf-8")
    assert "/members" in client and "updateKnowledgeSource(" in client
