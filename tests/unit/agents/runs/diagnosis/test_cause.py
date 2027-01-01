"""
From a diagnosis to a regression case (EV-2, engine/agents/runs/diagnosis/cause.py) on real-shaped records
(tests/support/diagnosis_fixture.py):

  - four fixture failures get their four cause classes (tool failure, stale context, capability unavailable, wrong
    answer), each "supported"; a turn with no finding is "unknown" and "uncertain"; the invisible subject, with evidence
    of several classes, names the first and stays "uncertain";
  - diagnose_turn puts the offer on a card (the model's text unchanged, the schema unchanged) and pins NOTHING: the
    lab's ledger is untouched until the user's click, which pins the diagnosed turn through SG-4's pin with EV-9's set;
    a temporary chat's turn is never offered.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.runs.diagnosis import diagnose
from engine.agents.runs.diagnosis import cause as C
from engine.agents.runs.diagnosis.divergence import Finding
from engine.tools.personal.diagnose import DiagnoseTurnTool
from tests.support.diagnosis_fixture import DiagnosisFixture, noon_yesterday
from tests.unit.agents.runs.diagnosis.test_digest import TOOLS, lost_subject_turn
from tests.unit.tools.personal.test_diagnose_turn import context

WHY = "perché è venuto male?"


@pytest.fixture()
def fx(tmp_path):
    return DiagnosisFixture(tmp_path)


def failed(fx, request, calls, answer="", **turn):
    """A chat whose first turn is the given failure and whose second asks why: the diagnosis of the first."""
    chat, base = fx.chat(request[:20]), noon_yesterday()
    first = fx.turn(chat["id"], request, calls, answer, at=base, **turn)
    fx.turn(chat["id"], WHY, [], "", at=base + 600, seconds=5)
    return chat, first, diagnose(fx.sources(tool_lookup=TOOLS.get), None, chat["id"])


FAILURES = {
    C.TOOL_FAILURE: ("Send the weekly report by e-mail", [
        {"name": "send_email", "arguments": {"to": "team@example.invalid", "subject": "Report"},
         "output": "SMTP connection timed out", "ok": False}], {}),
    C.STALE_CONTEXT: ("Summarise what we decided about the budget", [], {"model_calls": [
        {"model": "qwen3.5:9b", "prompt_tokens": 16100, "eval_tokens": 300, "duration_s": 9.0, "num_ctx": 16384,
         "done_reason": "stop"}]}),
    C.CAPABILITY_UNAVAILABLE: ("Draw a picture of a lighthouse at dusk", [
        {"name": "generate_image", "arguments": {"prompt": "a lighthouse at dusk"},
         "output": "Image generation is not available: ComfyUI is not installed", "ok": False}], {}),
    C.WRONG_ANSWER: ("Fammi un video 3D di 20 secondi di un faro", [
        {"name": "create_3d_scene", "arguments": {"seconds": 10, "objects": [{"name": "lighthouse"}]},
         "output": "3D video made: faro.mp4, 10 s, 240 frames."}], {}),
}


@pytest.mark.parametrize("expected", list(FAILURES))
def test_four_fixture_failures_get_their_four_classes(fx, expected):
    request, calls, extra = FAILURES[expected]
    _, first, found = failed(fx, request, calls, "Here it is.", **extra)
    assert found.ok and found.turn == 1 and found.message_id == first["user"]["id"]
    assert (found.cause.cause, found.cause.causation) == (expected, C.SUPPORTED), found.cause
    assert found.cause.evidence and found.cause.also == []


def test_no_finding_is_unknown_and_several_classes_are_uncertain(fx):
    _, _, quiet = failed(fx, "Tell me a fact about lighthouses", [], "Lighthouses guide ships.")
    assert (quiet.cause.cause, quiet.cause.causation, quiet.cause.evidence) == (C.UNKNOWN, C.UNCERTAIN, [])
    chat, base = fx.chat(), noon_yesterday()
    lost_subject_turn(fx, chat["id"], base)
    fx.turn(chat["id"], WHY, [], "", at=base + 3600, seconds=5)
    fx.log(chat["id"], base)
    lost = diagnose(fx.sources(tool_lookup=TOOLS.get), None, chat["id"]).cause
    assert lost.cause == C.CAPABILITY_UNAVAILABLE and lost.causation == C.UNCERTAIN       # the asset was missing
    assert C.WRONG_ANSWER in lost.also and "Not loaded in Blender" in " ".join(lost.evidence)


def test_class_of_single_findings():
    assert C.class_of(Finding("length", "asked 20 s; x (the file lasts 20.0 s: corrected later)")) is None
    assert C.class_of(Finding("refused, fixed on retry", "x")) is None
    assert C.class_of(Finding("loop", "edit_claim: the answer claims an edit")) == C.WRONG_ANSWER
    assert C.class_of(Finding("loop", "context_almost_full: 95%")) == C.STALE_CONTEXT
    assert C.class_of(Finding("model", "model call 1 error: model 'qwen9' not found")) == C.CAPABILITY_UNAVAILABLE
    assert C.class_of(Finding("model", "model call 2 was cut at its output limit")) is None
    assert C.class_of(Finding("not loaded / missing", "a.mp4 is not on disk any more")) is None
    assert C.class_of(Finding("not loaded / missing", 'note to the model: "`notes.txt`: not found"')) is None
    assert C.class_of(Finding("error", "read_file: the file changed since it was read")) == C.STALE_CONTEXT


def run_tool(fx, chat_id):
    return asyncio.run(DiagnoseTurnTool().run({}, context(fx, chat_id)))


def test_nothing_is_pinned_without_the_click_and_the_click_pins_the_diagnosed_turn(fx):
    from engine.agents.replay import suite
    from engine.agents.replay.records import ReplayFiles

    request, calls, _ = FAILURES[C.TOOL_FAILURE]
    chat, first, found = failed(fx, request, calls, "I could not send it.")
    result = run_tool(fx, chat["id"])
    assert result.ok and result.output == found.text and "CAUSE" not in result.output    # the model's text unchanged
    card, = result.cards
    assert card["kind"] == C.CARD_KIND and card["cause"] == C.TOOL_FAILURE and card["causation"] == C.SUPPORTED
    assert (card["chat_id"], card["message_id"], card["turn"]) == (chat["id"], first["user"]["id"], 1)
    assert "SMTP connection timed out" in card["evidence"][0]
    files = ReplayFiles(fx.settings.paths.data_dir, None)
    assert not files.cases_file.exists() and not (fx.data_dir / "lab").exists()            # nothing without the click

    # The click: the card's body to SG-4's pin (replay_card_diagnosis.js), the diagnosed turn becomes a ledger case
    services = SimpleNamespace(conversations=fx.chats, task_store=fx.tasks, settings=fx.settings, database=fx.db)
    case = suite.pin(services, card["chat_id"], card["message_id"], None, "better",
                     "Diagnosed: Tool failure (supported)", "regression")
    assert case is not None and case["source"]["message_id"] == first["user"]["id"]
    saved = [json.loads(line) for line in files.cases_file.read_text(encoding="utf-8").splitlines()]
    assert [(c["expect"], c["set"], c["note"]) for c in saved] == [("better", "regression",
                                                                    "Diagnosed: Tool failure (supported)")]


def test_a_temporary_chat_is_never_offered_and_the_schema_is_unchanged(fx):
    request, calls, _ = FAILURES[C.CAPABILITY_UNAVAILABLE]
    chat, base = fx.chats.create_conversation(temporary=True), noon_yesterday()
    fx.turn(chat["id"], request, calls, "", at=base)
    fx.turn(chat["id"], WHY, [], "", at=base + 600, seconds=5)
    result = run_tool(fx, chat["id"])
    assert result.ok and not result.cards
    assert set(DiagnoseTurnTool.input_schema["properties"]) == {"about", "turns_back", "chat"}


def test_the_card_is_masked_and_needs_a_message():
    cause = C.CauseClass(C.TOOL_FAILURE, C.SUPPORTED, ["- failed, not fixed: token ghp_" + "a" * 36])
    assert C.offer_card("chat", "", 1, "x", cause) is None
    card = C.offer_card("chat", "m1", 1, "x" * 400, cause)
    assert len(card["request"]) == C.REQUEST_CHARS and "ghp_" + "a" * 36 not in card["evidence"][0]


def test_through_the_chat_runner_the_card_is_saved_and_the_next_turn_works(services, tmp_path):
    """A failed turn, a turn that diagnoses it (the scripted model calls diagnose_turn: the card is saved on its tool
    message, nothing is pinned), then an ordinary turn of the same chat."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "diagnose_turn")]

    services.tool_selector.select = select
    services.permissions.set_policy("diagnose_turn", "auto")

    async def scenario():
        chat = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(chat["id"], code_folder=str(project))
        for message, script in (
                ("Read notes.txt and tell me the plan", [call("read_file", path="notes.txt"),
                                                         {"message": {"content": "I could not read it."}, "done": True}]),
                ("Why did it come out wrong?", [call("diagnose_turn", turns_back=1),
                                                {"message": {"content": "The file was missing."}, "done": True}]),
                ("Thanks, all clear now", [{"message": {"content": "You're welcome."}, "done": True}])):
            fake.scripts = list(script)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=message, model=MODEL,
                                                           language="en")))
        return chat

    chat = asyncio.run(scenario())
    messages = services.conversations.list_messages(chat["id"])
    cards = [a for m in messages for a in m.get("attachments") or [] if a.get("kind") == C.CARD_KIND]
    assert len(cards) == 1 and cards[0]["chat_id"] == chat["id"] and cards[0]["turn"] == 1, cards
    first_request = next(m for m in messages if m["role"] == "user")
    assert cards[0]["message_id"] == first_request["id"] and cards[0]["cause"] == C.TOOL_FAILURE    # a missing file
    assert [m["content"] for m in messages if m["role"] == "assistant" and m["content"]][-1] == "You're welcome."
    from engine.agents.replay.records import ReplayFiles
    assert not ReplayFiles(services.settings.paths.data_dir, None).cases_file.exists()      # no click, no case
