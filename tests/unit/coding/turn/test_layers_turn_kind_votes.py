"""
Optional thumbs up / down on the kind of a turn (engine/coding/turn/turn_kind_votes.py, conversation_detection.py,
GET/PUT /api/runs/{chat}/turn-kind-vote[s]):

  - a vote is a labelled example of the user (thumbs up = the kind shown, down = the other one); it can be changed
    and undone; each user has their own;
  - it weighs only on UNSURE messages: the same request takes the voted kind (nearest-example check), the user's
    examples join the embedding tie-break sets; a decision of the deterministic signals is never overturned;
  - ChatRunner, multi-turn: the kind and the run id are on the answer's statistics; after a thumbs down the same
    request is classified as voted in a new chat; "Redo as coding" regenerates a Conversation turn as coding;
  - the model never sees votes: the prompts are those of the same turn with the votes off;
  - routes: per user (a network user cannot read or vote on another user's turns), a run of another chat is not
    found, unknown votes are refused, the setting off refuses votes.
"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from engine.coding.turn import conversation_detection as cd
from engine.coding.turn import turn_kind_votes as votes
from engine.coding.turn.conversation_detection import CODING, CONVERSATION

UNSURE = "dimmi qualcosa di interessante su quello che stiamo facendo"
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def test_store_vote_change_undo_and_per_user(services):
    store = votes.TurnKindVotes(services.database)
    assert store.vote("u1", "c1", "r1", UNSURE, CODING, votes.DOWN) == votes.DOWN
    assert store.examples("u1") == [(UNSURE, CONVERSATION)] and store.examples("u2") == []
    assert store.vote("u1", "c1", "r1", UNSURE, CODING, votes.UP) == votes.UP          # changed: the latest wins
    assert store.examples("u1") == [(UNSURE, CODING)] and store.votes_for("u1", "c1") == {"r1": votes.UP}
    assert store.vote("u1", "c1", "r1", UNSURE, CODING, None) is None                    # undone
    assert store.examples("u1") == [] and store.votes_for("u1", "c1") == {}
    store.vote(None, "c2", "r2", "ciao", CONVERSATION, votes.UP)                          # the guest
    assert store.examples(None) == [("ciao", CONVERSATION)]
    assert votes.labelled_kind(CONVERSATION, votes.DOWN) == CODING


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #

def services_with(embed=None, examples=(), enabled=True, embedding_model="embed-model"):
    from types import SimpleNamespace

    settings = SimpleNamespace(agent=SimpleNamespace(conversation_detection=True, turn_kind_votes=enabled),
                               memory=SimpleNamespace(embedding_model=embedding_model))
    store = SimpleNamespace(examples=lambda user_id: list(examples))
    return SimpleNamespace(settings=settings, ollama=SimpleNamespace(embed=embed) if embed else None,
                           turn_kind_votes=store, database=None,
                           conversations=SimpleNamespace(list_messages=lambda cid: []))


def for_turn(services, text, project, previous=None, user_id="u1"):
    from types import SimpleNamespace

    task_store = SimpleNamespace(runs=lambda cid: [{"id": "r0", "status": "finished"}] if previous else [],
                                 state=lambda rid: {cd.PART: {"kind": previous}})
    request = SimpleNamespace(user_id=user_id, plan_approved=False, resume_request="", resume_state=None,
                              turn_kind=None)
    return asyncio.run(cd.for_turn(services, task_store, request, "c1", text, project, False))


def test_the_same_request_takes_the_voted_kind_only_when_unsure(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    plain = for_turn(services_with(embedding_model=""), UNSURE, project)
    assert plain.kind == CODING and plain.reason == cd.R_UNSURE
    voted = for_turn(services_with(examples=[(UNSURE.upper() + "?!", CONVERSATION)], embedding_model=""),
                     "  " + UNSURE + ".", project)
    assert voted.kind == CONVERSATION and voted.reason == cd.R_VOTED
    # The newest example of the same request wins
    newest = for_turn(services_with(examples=[(UNSURE, CODING), (UNSURE, CONVERSATION)], embedding_model=""),
                      UNSURE, project)
    assert newest.kind == CODING and newest.reason == cd.R_VOTED
    # Clear signals are never overturned by a vote: code words stay coding, everyday topics stay conversation
    code = "Fix the bug in calc.py"
    assert for_turn(services_with(examples=[(code, CONVERSATION)]), code, project).reason == cd.R_CODE
    weather = "che tempo fa domani a Roma?"
    assert for_turn(services_with(examples=[(weather, CODING)]), weather, project).kind == CONVERSATION
    # ...and neither is a follow-up of a coding turn
    assert for_turn(services_with(examples=[("sì, procedi", CONVERSATION)]), "sì, procedi", project,
                    previous=CODING).reason == cd.R_FOLLOW_UP
    # Setting off: the examples are not used
    off = for_turn(services_with(examples=[(UNSURE, CONVERSATION)], enabled=False, embedding_model=""), UNSURE, project)
    assert off.kind == CODING and off.reason == cd.R_UNSURE


def test_user_examples_join_the_embedding_tie_break(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    query = "parlami della cosa del giardino di oggi"

    async def embed(model, texts):
        # the built-in sets point one way each; the message (and the user's example of it) lies nearer to coding
        return [[1.0, 0.0] if text in cd.CODING_EXAMPLES else [0.0, 1.0] if text in cd.CONVERSATION_EXAMPLES
                else [0.75, 0.66] for text in texts]

    for examples, kind, reason in (([], CODING, cd.R_UNSURE),                       # no clear margin: coding
                                   ([("la cosa del giardino di ieri", CONVERSATION)], CONVERSATION, cd.R_EMBEDDING_VOTES),
                                   ([("la cosa del giardino di ieri", CODING)], CODING, cd.R_UNSURE)):
        cd._example_vectors.clear()
        cd._user_vectors.clear()
        decided = for_turn(services_with(embed, examples=examples), query, project)
        assert (decided.kind, decided.reason) == (kind, reason)
        assert ("your examples" in decided.signals) == bool(examples)
    cd._example_vectors.clear()
    cd._user_vectors.clear()


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path):
    from tests.unit.coding.turn.test_intent_conversation_detection import setup as i126_setup

    services.settings.memory.embedding_model = ""            # deterministic: no embedding tie-break
    return i126_setup(services, tmp_path)


def chat(services, project):
    from tests.unit.coding.turn.test_intent_conversation_detection import chat as i126_chat

    return i126_chat(services, project)


def turn(runner, fake, conversation, message, script, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off",
        **options))))
    return fake.calls[start:]


def last_kind(runner, conversation_id):
    run = runner.task_store.runs(conversation_id)[-1]
    decision = [e for e in runner.task_store.events(run["id"]) if e["kind"] == "decision" and e.get("type") == cd.PART]
    return decision[0]["turn_kind"], decision[0]["reason"]


def turn_stats(services, conversation_id):
    assistant = [m for m in services.conversations.list_messages(conversation_id) if m["role"] == "assistant"]
    return ((assistant[-1].get("stats") or {}).get("turn") or {}).get(cd.PART)


ANSWER = {"message": {"content": "Done."}, "done": True}


def test_vote_then_the_same_request_in_a_new_chat(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake, selected = setup(services, tmp_path)
    first_chat = chat(services, project)
    first = turn(runner, fake, first_chat, UNSURE, [ANSWER])
    assert last_kind(runner, first_chat["id"]) == (CODING, cd.R_UNSURE)
    shown = turn_stats(services, first_chat["id"])
    run_id = runner.task_store.runs(first_chat["id"])[-1]["id"]
    assert shown == {"kind": CODING, "reason": cd.R_UNSURE, "run_id": run_id, "votes": True}
    assert "## Coding mode" in system_text(first[0])
    # Thumbs down: "this was not coding"
    votes.store_for(services).vote(None, first_chat["id"], run_id, UNSURE, CODING, votes.DOWN)
    second_chat = chat(services, project)
    second = turn(runner, fake, second_chat, UNSURE.capitalize() + "?", [ANSWER])
    assert last_kind(runner, second_chat["id"]) == (CONVERSATION, cd.R_VOTED)
    assert "## Coding mode" not in system_text(second[0]) and cd.CONVERSATION_NOTE in system_text(second[0])
    # A code request in the same chat stays coding (the vote does not leak to other requests)
    turn(runner, fake, second_chat, "Fix the bug in calc.py", [ANSWER])
    assert last_kind(runner, second_chat["id"]) == (CODING, cd.R_CODE)
    # Undone: the request is unsure again, coding as before
    votes.store_for(services).vote(None, first_chat["id"], run_id, UNSURE, CODING, None)
    third_chat = chat(services, project)
    turn(runner, fake, third_chat, UNSURE, [ANSWER])
    assert last_kind(runner, third_chat["id"]) == (CODING, cd.R_UNSURE)


def test_the_model_never_sees_votes(services, tmp_path):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake, _ = setup(services, tmp_path)
    store = votes.store_for(services)
    for index, (text, kind) in enumerate([("Fix the bug in calc.py", CODING), (UNSURE, CODING),
                                          ("che tempo fa domani", CONVERSATION)]):
        store.vote(None, "elsewhere", f"r{index}", text, kind, votes.DOWN)
    message = "Fix the bug in calc.py: average() crashes"
    with_votes = chat(services, project)
    seen = turn(runner, fake, with_votes, message, [ANSWER])
    services.settings.agent.turn_kind_votes = False
    without_votes = chat(services, project)
    plain = turn(runner, fake, without_votes, message, [ANSWER])
    ids = (with_votes["id"], without_votes["id"])
    assert [stable(system_text(m), *ids) for m in seen] == [stable(system_text(m), *ids) for m in plain]
    everything = "\n".join(system_text(m) for m in seen).replace(str(tmp_path), "<tmp>").lower()
    assert "thumb" not in everything and "vote" not in everything and "che tempo fa domani" not in everything
    # The label on the answer says the thumbs are off
    assert turn_stats(services, without_votes["id"])["votes"] is False


def test_redo_as_coding_regenerates_a_conversation_turn_as_coding(services, tmp_path):
    from tests.unit.coding.turn.test_intent_conversation_detection import HARDWARE
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake, selected = setup(services, tmp_path)
    conversation = chat(services, project)
    first = turn(runner, fake, conversation, HARDWARE, [{"message": {"content": "Three laser printers."}, "done": True}])
    assert last_kind(runner, conversation["id"])[0] == CONVERSATION and "## Coding mode" not in system_text(first[0])
    redone = turn(runner, fake, conversation, "", [ANSWER], regenerate=True, turn_kind="coding")
    assert last_kind(runner, conversation["id"]) == (CODING, cd.R_FORCED)
    assert "## Coding mode" in system_text(redone[0]) and selected[-1].get("coding") is True
    users = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "user"]
    assert len(users) == 1                                       # the same message, answered again


# --------------------------------------------------------------------------- #
# Routes: per user
# --------------------------------------------------------------------------- #

def register(client, username, password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_routes_are_per_user(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as local:
        services = application.state.services
        mario, mario_auth = register(local, "mario")
        luigi, luigi_auth = register(local, "luigi")
        lan = TestClient(application, client=LAN)
        chat_of_mario = services.conversations.create_conversation(user_id=mario["id"])
        other_chat = services.conversations.create_conversation(user_id=mario["id"])
        run_id = services.task_store.begin_run(chat_of_mario["id"], mario["id"], request_text=UNSURE,
                                               parts={cd.PART: {"kind": CODING}})
        no_kind = services.task_store.begin_run(chat_of_mario["id"], mario["id"], request_text="x")
        url = f"/api/runs/{chat_of_mario['id']}/run/{run_id}/turn-kind-vote"
        # luigi (from the network) cannot read or vote on mario's turns
        assert lan.get(f"/api/runs/{chat_of_mario['id']}/turn-kind-votes", headers=luigi_auth).status_code == 404
        assert lan.put(url, json={"vote": "down"}, headers=luigi_auth).status_code == 404
        assert votes.store_for(services).examples(luigi["id"]) == [] and votes.store_for(services).examples(mario["id"]) == []
        # mario can, on his own chat
        reply = lan.put(url, json={"vote": "down"}, headers=mario_auth)
        assert reply.status_code == 200, reply.text
        assert reply.json() == {"vote": "down", "kind": CODING, "labelled_kind": CONVERSATION}
        listed = lan.get(f"/api/runs/{chat_of_mario['id']}/turn-kind-votes", headers=mario_auth).json()
        assert listed == {"enabled": True, "votes": {run_id: "down"}}
        assert votes.store_for(services).examples(mario["id"]) == [(UNSURE, CONVERSATION)]
        assert lan.put(url, json={"vote": "sideways"}, headers=mario_auth).status_code == 400
        assert lan.put(f"/api/runs/{other_chat['id']}/run/{run_id}/turn-kind-vote", json={"vote": "up"},
                       headers=mario_auth).status_code == 404                       # a run of another chat
        assert lan.put(f"/api/runs/{chat_of_mario['id']}/run/{no_kind}/turn-kind-vote", json={"vote": "up"},
                       headers=mario_auth).status_code == 400                       # a turn without a kind
        assert lan.put(url, json={"vote": None}, headers=mario_auth).json()["vote"] is None    # undone
        assert votes.store_for(services).examples(mario["id"]) == []
        services.settings.agent.turn_kind_votes = False
        assert lan.put(url, json={"vote": "up"}, headers=mario_auth).status_code == 409
        assert lan.get(f"/api/runs/{chat_of_mario['id']}/turn-kind-votes", headers=mario_auth).json()["enabled"] is False
