"""
Turn-kind classifier, narrower code signals (engine/coding/turn/conversation_detection.py, turn_kind_votes.py):

  - the ambiguous software words (function, class, test, error, "non funziona"...) need two signals: one alone
    yields to an everyday topic ("la funzione del fegato", "first class flight", "non funziona la lavatrice");
  - a date is not a path (15/06/2026);
  - only code-like attachments are a code signal (a PDF or a DOCX is not);
  - a thumbs down on a coding turn decided by one ambiguous word alone marks it "not a code word" for that user
    (store, route, ChatRunner multi-turn), undone with the vote;
  - the real coding requests stay coding.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.coding.turn import conversation_detection as cd
from engine.coding.turn import turn_kind_votes as votes
from engine.coding.turn.conversation_detection import CODING, CONVERSATION, classify

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)

EVERYDAY = [
    "non funziona la lavatrice",
    "ho un test di matematica domani",
    "la funzione del fegato",
    "ho fatto un errore nel bonifico",
    "first class flight",
    "prenota un volo per il 15/06/2026",
]

STILL_CODING = [
    ("the function fails on empty lists", ""),
    ("il test fallisce", ""),
    ("non funziona il login", ""),
    ("aggiungi un test", ""),                          # one ambiguous word, no everyday topic: coding as before
    ("la classe Parser in parser.py non compila", ""),
    ("guarda src/app/main", ""),
    ("the python function returns None", ""),
    ("perché il test di calc.py fallisce dopo il bonifico del modulo?", ""),
    ("the tests fail after the last change", CONVERSATION),
    ("come funziona il login?", ""),
]


@pytest.mark.parametrize("message", EVERYDAY)
def test_everyday_messages_are_conversation(message):
    decided = classify(message)
    assert decided.kind == CONVERSATION, decided


@pytest.mark.parametrize("message,previous", STILL_CODING)
def test_real_coding_requests_stay_coding(message, previous):
    assert classify(message, previous_kind=previous).kind == CODING


def test_one_ambiguous_word_alone_is_recorded_as_such():
    decided = classify("non funziona il citofono")
    assert decided.kind == CODING and decided.reason == cd.R_CODE and decided.ambiguous_words == ("non funziona",)
    assert classify("Fix the bug in calc.py").ambiguous_words == ()
    assert classify("the function fails").ambiguous_words == ()          # two ambiguous words: a plain decision


def test_dates_are_not_paths_but_paths_are():
    assert not cd.has_path("prenota per il 15/06/2026 o il 1/2/26")
    assert cd.has_path("apri engine/llm/model_router") and cd.has_path("vedi ./run.sh")
    assert "file or path" not in cd.code_signals("il 15/06/2026 alle 10")


@pytest.mark.parametrize("attachment,code", [
    ({"name": "relazione.pdf", "mime": "application/pdf", "kind": "file"}, False),
    ({"name": "lettera.docx", "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "kind": "file"}, False),
    ({"name": "conti.xlsx", "kind": "file"}, False),
    ({"name": "foto.png", "kind": "image"}, False),
    ({"name": "note.txt", "mime": "text/plain", "kind": "text"}, False),
    ({"name": "calc.py", "mime": "text/x-python", "kind": "text"}, True),
    ({"name": "settings.yaml", "kind": "text"}, True),
    ({"name": "server.log", "kind": "text"}, True),
    ({"name": "Dockerfile", "kind": "file"}, True),
    ({"name": "fix.patch", "kind": "file"}, True),
    ({"name": "snippet", "mime": "text/x-python", "kind": "text"}, True),
    ({"name": "card", "kind": "card"}, False),
])
def test_only_code_like_attachments_count(attachment, code):
    assert cd.is_code_attachment(attachment) is code


def detection_services(attachments, store=None):
    settings = SimpleNamespace(agent=SimpleNamespace(conversation_detection=True, turn_kind_votes=True),
                               memory=SimpleNamespace(embedding_model=""))
    messages = [{"role": "user", "content": "x", "attachments": attachments}]
    return SimpleNamespace(settings=settings, ollama=None, database=None,
                           turn_kind_votes=store or SimpleNamespace(examples=lambda user_id: []),
                           conversations=SimpleNamespace(list_messages=lambda cid: messages))


def for_turn(services, text, project, previous=None, user_id="u1"):
    task_store = SimpleNamespace(runs=lambda cid: [{"id": "r0", "status": "finished"}] if previous else [],
                                 state=lambda rid: {cd.PART: {"kind": previous}})
    request = SimpleNamespace(user_id=user_id, plan_approved=False, resume_request="", resume_state=None,
                              turn_kind=None)
    return asyncio.run(cd.for_turn(services, task_store, request, "c1", text, project, False))


def test_a_pdf_or_docx_attachment_is_not_a_code_turn(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    text = "riassumimi questo documento per la riunione di domani"
    for attachment in ({"name": "verbale.pdf", "mime": "application/pdf", "kind": "file"},
                       {"name": "verbale.docx", "kind": "file"}):
        decided = for_turn(detection_services([attachment]), text, project, previous=CONVERSATION)
        assert decided.kind == CONVERSATION and decided.reason != cd.R_FILES
    decided = for_turn(detection_services([{"name": "calc.py", "kind": "text"}]), text, project,
                       previous=CONVERSATION)
    assert decided.kind == CODING and decided.reason == cd.R_FILES


# --------------------------------------------------------------------------- #
# "Not a code word"
# --------------------------------------------------------------------------- #

def test_store_marks_words_on_a_thumbs_down_and_undoes_them(services):
    store = votes.TurnKindVotes(services.database)
    store.vote("u1", "c1", "r1", "non funziona il citofono", CODING, votes.DOWN, ambiguous_words=["Non funziona"])
    assert store.not_code_words("u1") == {"non funziona"} and store.not_code_words("u2") == frozenset()
    store.vote("u1", "c1", "r1", "non funziona il citofono", CODING, votes.UP, ambiguous_words=["non funziona"])
    assert store.not_code_words("u1") == frozenset()                      # changed to up: no mark
    store.vote("u1", "c1", "r1", "non funziona il citofono", CODING, votes.DOWN, ambiguous_words=["non funziona"])
    store.vote("u1", "c1", "r1", "", CODING, None)
    assert store.not_code_words("u1") == frozenset()                      # undone
    store.vote("u1", "c1", "r2", "ciao", CONVERSATION, votes.DOWN, ambiguous_words=["test"])
    assert store.not_code_words("u1") == frozenset()                      # only a coding turn voted down


def test_classifier_ignores_the_users_not_code_words():
    assert classify("non funziona il campanello", previous_kind=CONVERSATION).kind == CODING
    decided = classify("non funziona il campanello", previous_kind=CONVERSATION, not_code_words={"non funziona"})
    assert decided.kind == CONVERSATION and decided.reason == cd.R_CONTINUES
    # Another signal still decides: the mark only removes the ambiguous word
    assert classify("non funziona calc.py", not_code_words={"non funziona"}).kind == CODING


def setup(services, tmp_path):
    from tests.unit.coding.turn.test_intent_conversation_detection import setup as i126_setup

    return i126_setup(services, tmp_path)


def chat(services, project):
    from tests.unit.coding.turn.test_intent_conversation_detection import chat as i126_chat

    return i126_chat(services, project)


def turn(runner, fake, conversation, message):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off"))))


def last_kind(runner, conversation_id):
    run = runner.task_store.runs(conversation_id)[-1]
    decision = [e for e in runner.task_store.events(run["id"]) if e["kind"] == "decision" and e.get("type") == cd.PART]
    return run["id"], decision[0]["turn_kind"], decision[0]["reason"]


def test_chat_runner_thumbs_down_records_a_not_code_word(services, tmp_path):
    """conversation -> "non funziona il citofono" (coding by one ambiguous word) -> thumbs down -> the next message
    with that word continues the conversation; undoing the vote brings the word back."""
    project, runner, fake, _ = setup(services, tmp_path)
    conversation = chat(services, project)
    turn(runner, fake, conversation, "che tempo fa domani a Londra?")
    assert last_kind(runner, conversation["id"])[1] == CONVERSATION
    turn(runner, fake, conversation, "non funziona il citofono")
    run_id, kind, reason = last_kind(runner, conversation["id"])
    assert (kind, reason) == (CODING, cd.R_CODE)
    part = runner.task_store.state(run_id)[cd.PART]
    assert part["ambiguous_words"] == ["non funziona"]
    store = votes.store_for(services)
    store.vote(None, conversation["id"], run_id, "non funziona il citofono", CODING, votes.DOWN,
               ambiguous_words=part["ambiguous_words"])
    turn(runner, fake, conversation, "che tempo fa domani a Londra?")
    turn(runner, fake, conversation, "non funziona neanche il campanello")
    assert last_kind(runner, conversation["id"])[1:] == (CONVERSATION, cd.R_CONTINUES)
    # Turns decided by clear signals keep no ambiguous words in their part
    turn(runner, fake, conversation, "Fix the bug in calc.py")
    fixed_run, kind, _ = last_kind(runner, conversation["id"])
    assert kind == CODING and "ambiguous_words" not in runner.task_store.state(fixed_run)[cd.PART]
    store.vote(None, conversation["id"], run_id, "", CODING, None)
    turn(runner, fake, conversation, "che tempo fa domani a Londra?")
    turn(runner, fake, conversation, "non funziona neanche il campanello")
    assert last_kind(runner, conversation["id"])[1:] == (CODING, cd.R_CODE)


def register(client, username, password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_route_marks_the_words_per_user(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as local:
        services = application.state.services
        mario, mario_auth = register(local, "mario")
        luigi, luigi_auth = register(local, "luigi")
        lan = TestClient(application, client=LAN)
        chat_of_mario = services.conversations.create_conversation(user_id=mario["id"])
        run_id = services.task_store.begin_run(
            chat_of_mario["id"], mario["id"], request_text="non funziona il citofono",
            parts={cd.PART: {"kind": CODING, "reason": cd.R_CODE, "ambiguous_words": ["non funziona"]}})
        url = f"/api/runs/{chat_of_mario['id']}/run/{run_id}/turn-kind-vote"
        assert lan.put(url, json={"vote": "down"}, headers=luigi_auth).status_code == 404
        assert lan.put(url, json={"vote": "down"}, headers=mario_auth).status_code == 200
        store = votes.store_for(services)
        assert store.not_code_words(mario["id"]) == {"non funziona"} and store.not_code_words(luigi["id"]) == frozenset()
        assert lan.put(url, json={"vote": None}, headers=mario_auth).status_code == 200
        assert store.not_code_words(mario["id"]) == frozenset()
