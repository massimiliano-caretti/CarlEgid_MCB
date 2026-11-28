"""
The owner's chat 00000000, 2026-10-23 (whiteboard photos of a graph neural network, "usa gli agenti giusti"):

  - a finished task's working memory (written 10-18: "introspection on who I truly want to be ... monitor the
    temperature") is not injected any more once the person has sent more than STALE_TURNS messages since;
  - an agent request without a topic of its own reads the last answer too (GNN there -> mlresearch);
  - the photos sent a message before reach the delegated agent's brief, and a sub-agent then gets analyze_image.
"""

from __future__ import annotations

from engine.agents.delegation.turn import FileRef, from_chat, image_refs
from engine.domains.framework import on_demand
from engine.memory.working_memory import STALE_TURNS


def _chat(services, *exchanges):
    cid = services.conversations.create_conversation(title="t")["id"]
    for item in exchanges:
        role, text, *files = item
        services.conversations.add_message(cid, role, text, attachments=files[0] if files else None)
    return cid


def test_a_finished_tasks_working_memory_is_not_carried_on(services):
    cid = _chat(services, ("user", "fai un piano"))
    services.working_memory.set(cid, "## Goal\nintrospection on who I truly want to be")
    assert services.working_memory.active(cid)                       # in use: carried
    for number in range(STALE_TURNS + 1):
        services.conversations.add_message(cid, "user", f"altro argomento {number}")
    assert services.working_memory.active(cid) == ""                 # the person moved on: not carried
    assert "introspection" in services.working_memory.get(cid)       # the notepad itself is kept


def test_an_agent_request_reads_the_last_answer_for_the_topic(services):
    request = "usa gli agenti che servono, chiamali"
    cid = _chat(services, ("user", "Che idea vedi?"), ("assistant", "Un grafo elaborato da una GNN (Graph Neural Network)."),
                ("user", request))
    assert "Graph Neural Network" in on_demand.request_context(services, cid, request)


def test_photos_sent_a_message_before_reach_the_agents_brief(services, tmp_path):
    photo = tmp_path / "1.jpeg"
    photo.write_bytes(b"\xff\xd8\xff")
    files = [{"name": "1.jpeg", "path": str(photo), "kind": "image", "mime": "image/jpeg"}]
    cid = _chat(services, ("user", "che idea vedi?", files), ("assistant", "Vedo un grafo."),
                ("user", "usa gli agenti giusti"))
    turn = from_chat(services, cid, "usa gli agenti giusti")
    assert [ref.path for ref in turn.attachments] == [str(photo)]
    assert image_refs(turn) and not image_refs(type("T", (), {"attachments": [FileRef("a.csv", "/x/a.csv")]})())


def test_the_pictures_reading_reaches_the_agents_brief(services):
    from engine.agents.delegation.brief import context_section

    cid = _chat(services, ("user", "che idea vedi?"))
    services.conversations.add_message(cid, "tool", "Sopra il rettangolo è scritto 6_T; 5 cerchi collegati.",
                                       tool_call_id="c1", tool_name="analyze_image", tool_ok=True)
    services.conversations.add_message(cid, "user", "usa gli agenti giusti")
    turn = from_chat(services, cid, "usa gli agenti giusti")
    assert turn.readings and "6_T" in turn.readings[-1]
    assert "6_T; 5 cerchi" in context_section("explain the diagram", turn)
