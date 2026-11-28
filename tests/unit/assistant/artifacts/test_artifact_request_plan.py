"""
The hybrid edit of an open artifact on a real store (engine/assistant/artifacts/request_plan.py): the sure part of the
message published before the model, the note telling what is done and what is left, no publish tool when nothing is
left, the guessed part published only when the model's own change never came; a mistyped artifact id meaning the open
artifact; an artifact's own chat running with the self off; a deck's image uploads on.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import chat_turn, edit_fallback, request_plan, turn_intent
from engine.assistant.artifacts.chats import ArtifactChats, is_artifact_chat
from engine.assistant.artifacts.kinds import slides_model
from engine.assistant.artifacts.service import Viewer, artifact_service
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.base import ToolContext

DECK = "# Bike\nIntro\n\n---\n\n# Health\n- a\n\n---\n\n# Money\n- b\n\n---\n\n# Air\n- c\n"


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    tools = SimpleNamespace(get=lambda name: SimpleNamespace(name=name))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"),
                          conversations=ConversationStore(database), tools=tools)
    database.close()


def _deck(svc, kind="slides", content=DECK):
    record = artifact_service(svc).create(Viewer(user_id=None, local=True), "Deck", [{"path": "slides.md", "content": content}]
                                          if kind == "slides" else [{"path": "index.md", "content": content}], kind)
    return record["id"]


def _request(artifact_id, message, conversation_id=None):
    return SimpleNamespace(artifact_id=artifact_id, user_id=None, restricted=False, remote=False, artifact_selection=None,
                           artifact_action=None, message=message, language="it", conversation_id=conversation_id)


def _titles(svc, aid):
    text = artifact_service(svc).read(aid, Viewer(user_id=None, local=True), path="slides.md")["content"]
    return [slide.text("title") for slide in slides_model.read({"slides.md": text}).slides]


def _prepared(svc, aid, message):
    request = _request(aid, message)
    return request_plan.prepare(svc, request, chat_turn.for_turn(svc, request))


def test_a_sure_request_is_published_before_the_model_and_nothing_is_left(svc):
    aid = _deck(svc)
    context = _prepared(svc, aid, "Sposta la slide 4 subito dopo la prima.")
    assert _titles(svc, aid) == ["Bike", "Air", "Health", "Money"] and context["version"] == 2
    assert context["plan_complete"] is True and context["plan_card"]["version"] == 2
    note = chat_turn.turn_note(context)
    assert "CarlEgid already made this part" in note and "do not publish" in note and "Give ops=" not in note
    tools = [SimpleNamespace(name="web_search")]
    assert [tool.name for tool in chat_turn.with_tools(svc, tools, context)] == ["web_search"]   # no publish tool
    assert turn_intent.for_open("Sposta la slide 4 subito dopo la prima.", context) is None        # no reminder
    versions = artifact_service(svc).get(aid, Viewer(user_id=None, local=True))
    assert versions["current_version"] == 2


def test_a_compound_request_leaves_the_rest_to_the_model_with_the_new_numbers(svc):
    aid = _deck(svc)
    context = _prepared(svc, aid, "Sposta la slide 4 dopo la prima e aggiungi le note alla slide 3")
    note = chat_turn.turn_note(context)
    assert context["plan_complete"] is False and "Left for you" in note and "(now slide 4, «Money»)" in note
    assert "Give ops=" in note and "--- Slide 2 [content]\n<!-- layout: content -->\n# Air" in note
    names = [tool.name for tool in chat_turn.with_tools(svc, [], context)]
    assert "artifact_publish" in names


def test_nothing_understood_leaves_the_turn_as_before(svc):
    aid = _deck(svc)
    request = _request(aid, "Aggiungi le note del relatore alla slide 2.")
    context = chat_turn.for_turn(svc, request)
    assert request_plan.prepare(svc, request, context) is context and _titles(svc, aid)[3] == "Air"
    selected = SimpleNamespace(**{**vars(request), "artifact_selection": "Health"})
    picked = chat_turn.for_turn(svc, selected)
    assert request_plan.prepare(svc, selected, picked) is picked                 # a selection: the model edits it


def _turn(svc, aid, context, answer, conversation_id, tool_log=()):
    events = []

    async def emit(event):
        events.append(event)

    loop = SimpleNamespace(artifact_intent=turn_intent.for_open("mettila dopo la prima", context), tool_log=list(tool_log),
                           closed_by_system=False, trace=SimpleNamespace(event=lambda *a, **k: None))
    turn = SimpleNamespace(loop=loop, request=SimpleNamespace(user_id=None, restricted=False, language="it"),
                           final_text=answer, artifact_context=context, tool_context=SimpleNamespace(language="it"),
                           conversation_id=conversation_id, emit=emit)
    return turn, events


def test_the_guess_is_published_only_when_the_model_changed_nothing(svc):
    aid = _deck(svc)
    chat = svc.conversations.create_conversation(title="t", model="m")
    svc.conversations.add_message(chat["id"], "user", "la slide 3 non mi piace")
    svc.conversations.add_message(chat["id"], "assistant", "Ok.")
    svc.conversations.add_message(chat["id"], "user", "mettila dopo la prima")
    request = _request(aid, "mettila dopo la prima", chat["id"])
    context = request_plan.prepare(svc, request, chat_turn.for_turn(svc, request))
    assert "plan_done" not in context and context["plan_candidate"] and _titles(svc, aid)[1] == "Health"
    svc.conversations.add_message(chat["id"], "assistant", "Fatto.")
    turn, events = _turn(svc, aid, context, "Fatto.", chat["id"], tool_log=[("artifact_publish", True)])
    assert asyncio.run(edit_fallback.after_loop(svc, turn)) == "Fatto." and _titles(svc, aid)[1] == "Health"
    turn, events = _turn(svc, aid, context, "Fatto.", chat["id"], tool_log=[("artifact_publish", False)])
    text = asyncio.run(edit_fallback.after_loop(svc, turn))
    assert _titles(svc, aid) == ["Bike", "Money", "Health", "Air"] and text != "Fatto." and events


def test_a_document_title_and_contents_are_planned(svc):
    aid = _deck(svc, "document", "# Guide\n\nIntro.\n\n## Light\n\nx\n\n## Water\n\ny\n")
    context = _prepared(svc, aid, "Aggiungi un indice delle sezioni subito sotto il titolo.")
    assert context["plan_complete"] and "**Indice**" in context["source"] and "state" not in context


def test_a_mistyped_artifact_id_means_the_open_artifact(svc):
    aid = _deck(svc)

    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit)
    context.open_artifact_id = aid
    wrong = aid[:-2] + ("aa" if not aid.endswith("aa") else "bb")
    done = asyncio.run(ArtifactPublishTool().run({"artifact_id": wrong, "ops": [{"op": "delete", "at": 4}]}, context))
    assert done.ok and _titles(svc, aid) == ["Bike", "Health", "Money"]
    done = asyncio.run(ArtifactPublishTool().run({"ops": [{"op": "delete", "at": 3}]}, context))   # no id at all
    assert done.ok and _titles(svc, aid) == ["Bike", "Health"]
    context.open_artifact_id = ""
    refused = asyncio.run(ArtifactPublishTool().run({"artifact_id": wrong, "ops": [{"op": "delete", "at": 2}]}, context))
    assert not refused.ok


def test_an_artifacts_own_chat_runs_with_the_self_off_and_a_deck_takes_images(svc):
    aid = _deck(svc)
    opened = ArtifactChats(svc).open(aid, Viewer(user_id=None, local=True))
    other = svc.conversations.create_conversation(title="x", model="m")
    assert is_artifact_chat(svc, opened["chat_id"]) and not is_artifact_chat(svc, other["id"])
    assert not is_artifact_chat(svc, None)
    record = artifact_service(svc).get(aid, Viewer(user_id=None, local=True))
    assert record["capabilities"].get("files") is True                                   # declared at creation
    old = {**record, "capabilities": {}}
    assert artifact_service(svc).capabilities(old)["files"] is True                      # a deck made before too
