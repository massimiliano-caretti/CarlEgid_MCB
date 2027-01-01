"""
"Written for" (SG-10) through the real ChatRunner with a scripted model: the turn note when a piece is for others
(and none otherwise), the line the model wrote kept as it is, a forgotten line added by the code, a line put inside
an AppliCE's content or a file moved out of it, a correction of the audience for that piece and its revisions only
(no rule, no proposal), a standing correction proposed as a rule through the correction learner (never saved
silently), the switch off, and the prompt cache: the turn's requests extend each other.
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.intent.written_for import cues
from engine.memory import proposals
from engine.tools.files.files import WriteFileTool
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, assert_clean, call_chunk, drain, final_chunk, offline

ASK = "Scrivi una mail al mio capo per chiedere due giorni di ferie la prossima settimana"
BODY = "Oggetto: Richiesta di ferie\n\nGentile Marco,\nti chiedo due giorni di ferie lunedì e martedì.\n\nGrazie"
LINE = "Scritto per: il tuo capo."


class FakePublish(Tool):
    """An AppliCE published: records the content it received (the real store is not needed here)."""
    name = "artifact_publish"
    description = "Publishes an artifact"
    read_only = True
    input_schema = {"type": "object", "properties": {"title": {"type": "string"}, "files": {
        "type": "array", "items": {"type": "object", "properties": {"path": {"type": "string"},
                                                                    "content": {"type": "string"}}}}},
                    "required": ["files"]}

    def __init__(self):
        self.received: list[dict] = []

    async def run(self, arguments, context):
        self.received.append(arguments)
        return ToolResult(output="Published the artifact 'Ferie'.")


def _turn(runner, chat, text, **options):
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message=text, model=MODEL, language="it", verification="off", **options))))


def _answers(services, chat) -> list[str]:
    return [m["content"] for m in services.conversations.list_messages(chat["id"])
            if m["role"] == "assistant" and (m["content"] or "").strip()]


def _notes(calls) -> list[str]:
    """The "Written for" note of each request's own turn (the last user message: earlier turns keep theirs)."""
    found = []
    for messages in calls:
        own = [str(m.get("content") or "") for m in messages if m.get("role") == "user"][-1:]
        found += [text.split("[Written for]", 1)[1] for text in own if "[Written for]" in text]
    return found


def _runner(services, scripts, tools=()):
    services.settings.agent.domain_agents = False
    scripted = offline(services, scripts, tools)
    return ChatRunner(services), scripted


def test_the_line_the_model_wrote_is_kept_as_it_is_and_a_plain_chat_turn_gets_nothing(services):
    runner, scripted = _runner(services, [[final_chunk(f"{LINE}\n\n{BODY}")], [final_chunk("Domani sole a Roma.")]])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, ASK))
    assert _answers(services, chat) == [f"{LINE}\n\n{BODY}"]
    (note,) = set(_notes(scripted.calls))
    assert "an email or a letter" in note and "\"il tuo capo\"" in note and f"\"{LINE}\"" in note
    start = len(scripted.calls)
    assert_clean(_turn(runner, chat, "Che tempo fa domani a Roma?"))      # a second turn: no piece, no note, no line
    assert _notes(scripted.calls[start:]) == [] and _answers(services, chat)[-1] == "Domani sole a Roma."


def test_a_forgotten_line_is_added_by_the_code(services):
    runner, scripted = _runner(services, [[final_chunk(BODY)]])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, ASK))
    assert _answers(services, chat) == [f"{LINE}\n\n{BODY}"]


def test_the_line_inside_an_applice_is_moved_out_and_the_history_keeps_the_models_call(services):
    publish = FakePublish()
    content = f"<h1>Ferie</h1>\n<p>Scritto per: il mio responsabile.</p>\n<p>{BODY}</p>"
    runner, scripted = _runner(services, [[call_chunk("artifact_publish", {"title": "Ferie", "files": [
        {"path": "index.html", "content": content}]})], [final_chunk("Ho pubblicato la mail come AppliCE.")]],
                               [publish])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, ASK))
    (arguments,) = publish.received
    assert "Scritto per" not in arguments["files"][0]["content"] and BODY in arguments["files"][0]["content"]
    assert _answers(services, chat)[-1] == "Scritto per: il mio responsabile.\n\nHo pubblicato la mail come AppliCE."
    second = json.dumps(scripted.calls[1], ensure_ascii=False)
    assert "il mio responsabile" in second                 # the model's own call, as it wrote it (prompt cache)
    first, then = scripted.calls[0], scripted.calls[1]
    assert then[:len(first)] == first                      # the second request extends the first


def test_the_line_inside_a_file_is_moved_out(services, tmp_path):
    project = tmp_path / "work"
    project.mkdir()
    runner, scripted = _runner(services, [[call_chunk("write_file", {"path": "ferie.md", "content": f"{LINE}\n\n{BODY}"})],
                                          [final_chunk("Ho salvato la mail in ferie.md.")]], [WriteFileTool()])
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    assert_clean(_turn(runner, chat, f"{ASK} e salvala in ferie.md"))
    assert (project / "ferie.md").read_text(encoding="utf-8") == BODY
    assert _answers(services, chat)[-1] == f"{LINE}\n\nHo salvato la mail in ferie.md."


def test_a_correction_holds_for_that_piece_and_its_revisions_only(services):
    team = "Scritto per: il team.\n\nCiao a tutti, il lancio è giovedì."
    runner, scripted = _runner(services, [[final_chunk(team)], [final_chunk("Gentili clienti, il lancio è giovedì.")],
                                          [final_chunk("Gentili clienti: lancio giovedì.")],
                                          [final_chunk("Scritto per: LinkedIn.\n\nLancio giovedì!")]])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, "Scrivi un annuncio per il team sul lancio di giovedì"))
    start = len(scripted.calls)
    assert_clean(_turn(runner, chat, "è per i clienti, non per il team"))
    (note,) = set(_notes(scripted.calls[start:]))
    assert "corrects the audience" in note and "\"i clienti\"" in note and "do not save it yourself" not in note
    assert _answers(services, chat)[-1] == "Scritto per: i clienti.\n\nGentili clienti, il lancio è giovedì."
    start = len(scripted.calls)
    assert_clean(_turn(runner, chat, "accorciala"))                                     # a revision keeps it
    assert "\"i clienti\"" in set(_notes(scripted.calls[start:])).pop()
    assert _answers(services, chat)[-1] == "Scritto per: i clienti.\n\nGentili clienti: lancio giovedì."
    start = len(scripted.calls)
    assert_clean(_turn(runner, chat, "Ora prepara un post su LinkedIn per il lancio"))     # a new piece: its own
    assert "\"LinkedIn\"" in set(_notes(scripted.calls[start:])).pop()
    assert proposals.proposal_store(services).list(None) == []                          # never a rule
    assert [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"] == []


def test_a_standing_correction_is_proposed_as_a_rule_never_saved_silently(services):
    team = "Scritto per: il team.\n\nCiao a tutti, il lancio è giovedì."
    runner, scripted = _runner(services, [[final_chunk(team)],
                                          [final_chunk("Scritto per: i clienti.\n\nGentili clienti, ...")]])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, "Scrivi un annuncio per il team sul lancio di giovedì"))
    start = len(scripted.calls)
    events = _turn(runner, chat, "No, è per i clienti, non per il team. D'ora in poi sempre per i clienti.")
    assert_clean(events)
    asyncio.run(asyncio.sleep(0))
    assert "do not save it yourself" in set(_notes(scripted.calls[start:])).pop()
    (proposal,) = proposals.proposal_store(services).list(None)
    assert proposal["text"].startswith("Quando scrivi qualcosa per altre persone") and "i clienti" in proposal["text"]
    assert [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"] == []
    assert not any(e["type"] == "memory_learned" for e in events)


def test_the_switch_off_leaves_the_turn_as_before(services):
    services.settings.agent.written_for = False
    runner, scripted = _runner(services, [[final_chunk(BODY)]])
    chat = services.conversations.create_conversation(model=MODEL)
    assert_clean(_turn(runner, chat, ASK))
    assert _notes(scripted.calls) == [] and _answers(services, chat) == [BODY]
    assert cues.LINE == "Written for: {audience}."
