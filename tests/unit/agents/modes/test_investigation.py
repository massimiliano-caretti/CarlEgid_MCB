"""
Investigation mode (engine/agents/modes/investigation.py and its turn glue): the notebook's rules, the deterministic
next step, the bounded note, and whole turns through the real ChatRunner with a scripted model (no GPU, no model).
"""

from __future__ import annotations

import asyncio
import re

import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.modes.investigation import CATALOGUE, KINDS, RANKED, Notebook, Refused
from engine.agents.modes.investigation_turn import Watch
from engine.tools.personal.investigation import InvestigationTool
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

GOAL = "make the owner's USB meter work on Linux"
CHECK = "a Linux command prints a reading from the meter"


def _book() -> Notebook:
    book = Notebook()
    book.start(GOAL, CHECK)
    return book


def _turn(services, chat, message, scripts, language="en"):
    offline(services, scripts, [])
    runner = ChatRunner(services)

    async def main():
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=message, model=MODEL,
                                                              language=language, verification="light")))
    return asyncio.run(main()), services.ollama.chat_stream


def _sent(scripted) -> str:
    return "\n".join(str(message.get("content") or "") for call in scripted.calls for message in call)


def test_goal_and_check_come_first_then_the_best_ranked_source():
    empty = Notebook()
    assert "goal" in empty.propose().lower()
    only_goal = Notebook(goal=GOAL)
    assert only_goal.propose().startswith("Fix an executable success check")
    book = _book()
    assert book.next_key == RANKED[0].key == "people"


def test_ranking_is_information_over_cost_and_covers_every_kind():
    scores = [kind.information / kind.cost for kind in RANKED]
    assert scores == sorted(scores, reverse=True)
    assert {"docs", "source_code", "similar_projects", "vendor_app", "drivers", "protocol_traces", "logs"} <= set(KINDS)
    assert len(RANKED) == len(CATALOGUE)


def test_a_fact_needs_its_origin_and_kind():
    book = _book()
    with pytest.raises(Refused):
        book.add_fact("the meter speaks HID", "docs", "")
    with pytest.raises(Refused):
        book.add_fact("the meter speaks HID", "rumours", "a page")
    first = book.add_fact("the meter speaks HID", "docs", "https://example.org/a")
    assert book.add_fact("The meter speaks  HID", "docs", "elsewhere")["id"] == first["id"]
    assert len(book.facts) == 1 and "docs" in book.sources


def test_two_new_facts_ask_for_a_hypothesis_with_a_prediction():
    book = _book()
    book.add_fact("fact one", "docs", "a")
    book.add_fact("fact two", "logs", "b")
    assert "hypothesis" in book.next_step
    with pytest.raises(Refused):
        book.add_hypothesis("it is HID", "")
    entry = book.add_hypothesis("it is HID", "hidraw lists it")
    assert book.next_key == entry["id"] and "hidraw lists it" in book.next_step


def test_a_failure_says_what_is_missing_and_names_the_source_and_the_branch_stays_closed():
    book = _book()
    entry = book.add_hypothesis("the meter is a plain HID device", "hidraw shows reports")
    with pytest.raises(Refused):
        book.resolve(entry["id"], "disproven", "no reports")           # a failure must say what is missing
    book.resolve(entry["id"], "disproven", "no reports", missing="the USB command that starts streaming")
    assert book.next_key == "protocol_traces" and "the USB command" in book.next_step
    with pytest.raises(Refused, match="Closed branch"):
        book.add_hypothesis("The meter is a plain HID device", "something else")
    with pytest.raises(Refused, match="stay closed"):
        book.resolve(entry["id"], "proven", "changed my mind")
    assert any("plain HID" in line for line in book.closed_branches())


def test_closed_sources_are_skipped():
    book = _book()
    book.resolve("people", "closed", "no forum mentions it")
    assert book.next_key == "similar_projects"
    assert any("no forum" in line for line in book.closed_branches())


def test_an_ignored_proposal_closes_its_branch_and_the_catalogue_ends():
    book = _book()
    first = book.next_key
    book.stalled()
    assert book.next_key == first                                     # asked again once
    book.stalled()
    assert book.next_key != first and book.sources[first]["state"] == "closed"
    for _ in range(2 * len(CATALOGUE)):
        book.stalled()
    assert book.next_key == "end" and "ask the owner" in book.next_step


def test_a_stale_open_hypothesis_gives_way_to_the_catalogue():
    book = _book()
    entry = book.add_hypothesis("it is HID", "hidraw lists it")
    book.stalled()
    assert book.next_key == entry["id"]
    book.stalled()
    assert book.next_key == "people"
    assert book.hypotheses[0]["status"] == "open"


def test_same_notebook_same_step_and_json_round_trip():
    book = _book()
    book.add_fact("fact", "docs", "a")
    again = Notebook.from_json(book.to_json())
    assert again == book and again.propose() == book.propose()


def test_summary_is_bounded_and_keeps_goal_and_next_step():
    book = _book()
    for index in range(40):
        book.add_fact(f"a rather long fact number {index} about the device " * 2, "docs", f"https://a.org/{index}")
    text = book.summary(400)
    assert len(text) <= 440 and GOAL in text and "Next step" in text and "investigation show" in text


def test_report_separates_proven_disproven_and_open():
    book = _book()
    proven = book.add_hypothesis("the vendor id is 1234", "lsusb shows 1234")
    book.resolve(proven["id"], "proven", "lsusb shows 1234:5678")
    failed = book.add_hypothesis("it is a serial port", "/dev/ttyUSB0 appears")
    book.resolve(failed["id"], "disproven", "no tty", missing="the protocol")
    book.add_hypothesis("it needs a control transfer", "a reply comes back")
    report = book.report()
    head, disproven = report.split("**Disproven**")
    disproven, still_open = disproven.split("**Open**")
    assert "1234:5678" in head.split("**Proven**")[1] and "no tty" in disproven and "control transfer" in still_open


def test_only_the_owner_opens_an_investigation(services):
    chat = services.conversations.create_conversation(model=MODEL)
    context = type("C", (), {"services": services, "conversation_id": chat["id"]})()
    result = asyncio.run(InvestigationTool().run({"operation": "start", "text": "guess"}, context))
    assert not result.ok and "/investigate" in result.output
    assert services.investigations.get(chat["id"]) is None


def test_the_watch_proposes_after_two_steps_with_no_new_fact(services):
    chat = services.conversations.create_conversation(model=MODEL)
    book = _book()
    services.investigations.save(chat["id"], book)
    notes: list[str] = []
    loop = type("L", (), {"add_note": staticmethod(notes.append)})()
    watch = Watch(services, chat["id"], book)
    watch.on_step(loop, 0)
    watch.on_step(loop, 1)
    assert notes == []
    watch.on_step(loop, 2)
    assert len(notes) == 1 and "who already does this" in notes[0]
    stored = services.investigations.get(chat["id"])
    stored.add_fact("new", "people", "a forum")
    services.investigations.save(chat["id"], stored)
    watch.on_step(loop, 3)
    watch.on_step(loop, 4)
    assert len(notes) == 1                                            # a fact reset the count


def test_a_chat_without_the_command_is_untouched(services):
    chat = services.conversations.create_conversation(model=MODEL)
    _, scripted = _turn(services, chat, "how does a hash map work?", [[final_chunk("Buckets.")]])
    assert "Investigation mode" not in _sent(scripted)
    assert services.investigations.get(chat["id"]) is None


def test_setting_off_leaves_the_command_as_plain_text(services):
    services.settings.agent.investigation = False
    chat = services.conversations.create_conversation(model=MODEL)
    _, scripted = _turn(services, chat, f"/investigate {GOAL}", [[final_chunk("Well.")]])
    assert "Investigation mode" not in _sent(scripted)
    assert services.investigations.get(chat["id"]) is None


def test_whole_investigation_across_turns_with_a_scripted_model(services):
    chat = services.conversations.create_conversation(model=MODEL)
    first = [
        [call_chunk("investigation", {"operation": "start", "check": CHECK})],
        [call_chunk("investigation", {"operation": "add_fact", "text": "the meter is VID 1234", "source": "logs",
                                      "where": "lsusb"})],
        [call_chunk("investigation", {"operation": "add_hypothesis", "text": "it is HID", "prediction": "hidraw"})],
        [call_chunk("investigation", {"operation": "resolve", "id": "H1", "outcome": "disproven", "text": "no hidraw",
                                      "missing": "the USB command set"})],
        [final_chunk("H1 is disproven; the protocol is what is missing.")],
    ]
    events, scripted = _turn(services, chat, f"/investigate {GOAL}", first)
    results = [event for event in events if event["type"] == "tool_result"]
    assert [event["ok"] for event in results] == [True] * 4
    assert "Investigation mode: ON" in _sent(scripted)
    assert re.search(r"Next source: protocol traces", _sent(scripted))
    book = services.investigations.get(chat["id"])
    assert book.goal == GOAL and book.hypotheses[0]["status"] == "disproven" and book.next_key == "protocol_traces"

    # The next turn, days later in the working memory's terms: the notebook is still in the note
    _, scripted = _turn(services, chat, "ok, go on with the meter on Linux", [[final_chunk("Going on.")]])
    assert "Closed, do not retry: H1 it is HID" in _sent(scripted)

    _, scripted = _turn(services, chat, "go on", [
        [call_chunk("investigation", {"operation": "resolve", "id": "goal", "outcome": "proven",
                                      "text": "the command prints 12.3 V"})],
        [final_chunk("It works.")]])
    messages = services.conversations.list_messages(chat["id"])
    assert "**Proven**" in messages[-1]["content"] and "12.3 V" in messages[-1]["content"]
    assert "**Disproven**" in messages[-1]["content"] and not services.investigations.get(chat["id"]).active


def test_owner_stop_closes_and_reports_a_new_goal_keeps_the_earlier_report(services):
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(services, chat, f"/investigate {GOAL}", [[final_chunk("Started.")]])
    _, scripted = _turn(services, chat, "/investigate stop", [[final_chunk("Stopped.")]])
    assert "Investigation closed" in _sent(scripted)
    assert "**Open**" in services.conversations.list_messages(chat["id"])[-1]["content"]
    _turn(services, chat, "/investigate another goal", [[final_chunk("Started.")]])
    book = services.investigations.get(chat["id"])
    assert book.goal == "another goal" and book.active and GOAL in book.earlier[0]


def test_a_new_goal_never_replaces_an_open_investigation(services):
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(services, chat, f"/investigate {GOAL}", [[final_chunk("Started.")]])
    _, scripted = _turn(services, chat, "/investigate something else", [[final_chunk("It is open.")]])
    assert services.investigations.get(chat["id"]).goal == GOAL and "still open" in _sent(scripted)


def test_a_turn_about_something_else_gets_no_note(services):
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(services, chat, f"/investigate {GOAL}", [[final_chunk("Started.")]])
    _, scripted = _turn(services, chat, "qual è la ricetta della carbonara romana tradizionale",
                        [[final_chunk("Uova.")]])
    assert "Success check:" not in str(scripted.calls[-1][-1].get("content"))


@pytest.mark.parametrize("reason,shown", [("step_limit", True), ("stuck", True), ("strategy_stop", True),
                                          ("finished", False)])
def test_after_turn_suggests_only_at_a_wall_and_once(services, reason, shown):
    from types import SimpleNamespace

    from engine.agents.modes.investigation_turn import after_turn

    chat = services.conversations.create_conversation(model=MODEL)
    written: list[str] = []

    async def finish(text):
        written.append(text)

    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True), stop_reason=reason, _finish_with=finish)
    turn = SimpleNamespace(loop=loop, conversation_id=chat["id"], investigation=None, plan_turn=False,
                           user_text="fix the driver", request=SimpleNamespace(language="en", autonomous=False))
    asyncio.run(after_turn(services, turn))
    asyncio.run(after_turn(services, turn))
    assert len(written) == (1 if shown else 0)
    if shown:
        assert "/investigate fix the driver" in written[0]
    assert services.investigations.get(chat["id"]) is None            # suggested, never opened


def test_a_greeting_at_a_wall_gets_no_suggestion(services):
    from types import SimpleNamespace

    from engine.agents.modes.investigation_turn import after_turn

    chat = services.conversations.create_conversation(model=MODEL)
    written: list[str] = []

    async def finish(text):
        written.append(text)

    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True), stop_reason="step_limit", _finish_with=finish)
    for said in ("Buongiorno MainProfile", "come stai?", "ok"):
        turn = SimpleNamespace(loop=loop, conversation_id=chat["id"], investigation=None, plan_turn=False,
                               user_text=said, request=SimpleNamespace(language="it", autonomous=False))
        asyncio.run(after_turn(services, turn))
    assert written == []


def test_suggestion_setting_off(services):
    from types import SimpleNamespace

    from engine.agents.modes.investigation_turn import after_turn

    services.settings.agent.investigation_suggest = False
    chat = services.conversations.create_conversation(model=MODEL)
    written: list[str] = []

    async def finish(text):
        written.append(text)

    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True), stop_reason="stuck", _finish_with=finish)
    turn = SimpleNamespace(loop=loop, conversation_id=chat["id"], investigation=None, plan_turn=False, user_text="x",
                           request=SimpleNamespace(language="en", autonomous=False))
    asyncio.run(after_turn(services, turn))
    assert written == []


def test_the_vendor_app_step_stays_on_inspection():
    how = KINDS["vendor_app"].how
    assert "sandbox" in how and "Never run" in how and "ask the owner first, with its size" in how


def test_a_program_task_or_a_delivered_reply_gets_no_second_message(services):
    """Live 2026-11-25 15:56: a failing mountain script hit the step limit, the honest closing reply went out, then
    "/investigate voglio un immagine di una montagna innevata ..." as a second reply to the same message."""
    from types import SimpleNamespace

    from engine.agents.modes.investigation_turn import after_turn

    chat = services.conversations.create_conversation(model=MODEL)
    written: list[str] = []

    async def finish(text):
        written.append(text)

    def turn(**loop_fields):
        loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True), stop_reason="step_limit",
                               _finish_with=finish, _services=services, **loop_fields)
        return SimpleNamespace(loop=loop, conversation_id=chat["id"], investigation=None, plan_turn=False,
                               user_text="voglio un immagine di una montagna innevata fatta in python",
                               request=SimpleNamespace(language="it", autonomous=False))

    asyncio.run(after_turn(services, turn(tool_log=[("run_python", False)])))     # it ran a failing script
    program = turn()
    program.program_request = True
    asyncio.run(after_turn(services, program))                                    # a program request
    services.settings.agent.single_reply = True
    asyncio.run(after_turn(services, turn(closed_by_system=True)))                # its closing reply went out
    assert written == []
    services.settings.agent.single_reply = False
    asyncio.run(after_turn(services, turn(closed_by_system=True)))                # one reply not asked: as before
    assert len(written) == 1
