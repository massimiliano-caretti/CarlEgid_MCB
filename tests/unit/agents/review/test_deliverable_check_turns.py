"""
EV-1 through the real ChatRunner (scripted model, a fake report tool, isolated services): the section 4 demonstration
as a chat. Turn 1 writes a report whose total shows 30 for data worth 35 -> the answer carries the "partial" line and
the delivery report card lists P1 failed; turn 2 writes the corrected report -> complete, no line; a plain chat turn
and a turn with the setting off cost nothing (no card, no line). Every value is made up.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

REQUEST = "From orders.csv write a report with the total and a separate note"


def _report(total: str) -> str:
    return ("# Sales report\n\n| item | qty | price |\n|---|---|---|\n| widget | 2 | 10 |\n| gadget | 3 | 5 |\n\n"
            f"**Total: {total}**\n\n## Note\nMade-up prices.\n")


def _chat(services, turns, setting=True):
    """Each turn: (message, total): a total makes the model publish the report as an AppliCE (a report is an
    artifact by default, interface.artifact_proactive), then answer; no total is a plain chat answer."""
    services.settings.agent.deliverable_checks = setting
    services.settings.agent.domain_agents = False
    scripts = []
    for message, total in turns:
        if total:
            scripts += [[call_chunk("artifact_publish", {"kind": "document", "title": "Sales report",
                                                         "content": _report(total)})],
                        [final_chunk(f"The report is ready: {total}.")]]
        else:
            scripts += [[final_chunk("Hello! How can I help?")]]
    offline(services, scripts, [])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)
    folder = services.files.conversation_dir(chat["id"])
    (folder / "orders.csv").write_text("item,quantity,price\nwidget,2,10\ngadget,3,5\n", encoding="utf-8")

    async def main():
        return [await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message=message, model=MODEL, effort="fast", language="en", full_access=True)))
            for message, _ in turns]

    events = asyncio.run(main())
    answers = [m["content"] for m in services.conversations.list_messages(chat["id"])
               if m["role"] == "assistant" and not m.get("tool_calls")]
    return events, answers


def _properties(events):
    cards = [event for event in events if "delivery_report" in str(event)]
    for event in cards:
        for card in _cards(event):
            if card.get("kind") == "delivery_report":
                return card["goal"]
    return None


def _cards(value):
    if isinstance(value, dict):
        if value.get("kind") == "delivery_report":
            yield value
        for item in value.values():
            yield from _cards(item)
    elif isinstance(value, list):
        for item in value:
            yield from _cards(item)


def test_a_wrong_total_is_partial_and_the_corrected_report_is_complete(services):
    events, answers = _chat(services, [(REQUEST, "30"), (REQUEST, "35"), ("hi there", "")])
    first, second, plain = (_properties(turn) for turn in events)
    assert first["outcome"] == "partial"
    assert [(row["id"], row["status"]) for row in first["properties"]] == [("P1", "failed"), ("P2", "passed")]
    assert first["properties"][0]["reason"] == "Sales report: found 30, expected 35 (2 x 10 + 3 x 5, orders.csv)"
    assert answers[0].endswith("The report is ready: 30.\n\nPartial result, not complete: P1 \"total\" (Sales report: "
                               "found 30, expected 35 (2 x 10 + 3 x 5, orders.csv)).")
    assert second["outcome"] == "complete" and answers[1].endswith("The report is ready: 35.")
    assert plain is None and answers[2] == "Hello! How can I help?"


def test_with_the_setting_off_nothing_changes(services):
    events, answers = _chat(services, [(REQUEST, "30")], setting=False)
    assert _properties(events[0]) is None and answers[0].endswith("The report is ready: 30.")
