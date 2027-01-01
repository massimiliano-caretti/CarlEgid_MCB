"""
Intent Contract enforcement (wave 2: P5 / P17 / P15): a read-only request gets read-only tools only (fixed before the
first request) and cannot write; the next turn has its own contract; external tools ask even with full access
(agent.confirm_external_actions); automations keep their own permissions; the "intent" card of long tasks.
Multi-turn tests run through the real ChatRunner.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.intent import build_contract
from engine.agents.modes.intent_enforcement import (READ_ONLY_REFUSAL, READ_ONLY_TURN_NOTE, read_only_tools, read_only_turn,
                                              wants_intent_card)
from engine.security.permissions.permission_manager import EXTERNAL_TOOLS, PermissionManager
from engine.storage.temporary_chat import chat_folder


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Read-only decision (exactly the contract's read_only field)
# --------------------------------------------------------------------------- #

SETTINGS_ON = type("S", (), {"agent": type("A", (), {"intent_contract": True})()})()
SETTINGS_OFF = type("S", (), {"agent": type("A", (), {"intent_contract": False})()})()


@pytest.mark.parametrize("text", [
    "Explain how the cache layer works",
    "Don't change anything, just tell me why parse() is slow",
    "Non modificare nulla, dimmi solo perché fallisce il test",
    "Propose a fix first",
    "Fix the bug in parser.py",
    "Add a docstring to calc.py and don't change anything else",
    "ok, do it",
    "Send the report to Anna by email",
])
def test_read_only_turn_is_the_contract_read_only(text):
    expected = build_contract(text).read_only
    assert read_only_turn(SETTINGS_ON, text, plan_turn=False, plan_approved=False, has_tools=True) is expected


def test_read_only_turn_never_in_plan_approved_off_or_without_tools():
    text = "Explain how the cache layer works, don't change anything"
    assert read_only_turn(SETTINGS_ON, text, plan_turn=False, plan_approved=False, has_tools=True)
    assert not read_only_turn(SETTINGS_OFF, text, plan_turn=False, plan_approved=False, has_tools=True)
    assert not read_only_turn(SETTINGS_ON, text, plan_turn=True, plan_approved=False, has_tools=True)
    assert not read_only_turn(SETTINGS_ON, text, plan_turn=False, plan_approved=True, has_tools=True)
    assert not read_only_turn(SETTINGS_ON, text, plan_turn=False, plan_approved=False, has_tools=False)


def test_read_only_tools(services):
    selected = services.tools.select(["write_file", "read_file", "run_shell", "web_search"])
    coding = {t.name for t in read_only_tools(services, selected, True, coding=True)}
    assert {"read_file", "web_search", "search_code"} <= coding and not coding & {"write_file", "run_shell"}
    # Non-coding turn: only the read-only tools already chosen (fewer schemas, never more)
    plain = [t.name for t in read_only_tools(services, selected, True, coding=False)]
    assert plain == ["read_file", "web_search"]
    # Fixed / assistant tools: nothing outside them
    fixed = services.tools.select(["read_file", "write_file"])
    limited = read_only_tools(services, fixed, True, coding=True, allowed={"read_file", "write_file"})
    assert [t.name for t in limited] == ["read_file"]


# --------------------------------------------------------------------------- #
# External tools under full access
# --------------------------------------------------------------------------- #

def test_external_tool_set_is_registered():
    from engine.tools.framework.registry import ToolRegistry

    from engine.tools.orchestration.external_chats import ExternalChatSendTool, ExternalChatsTool

    names = {tool.name for tool in ToolRegistry().all()}
    names |= {ExternalChatsTool.name, ExternalChatSendTool.name}   # registered by the chat runner when agent_bridge is on
    assert {"send_email", "git_push", "forge_pr", "calendar_add_event", "calendar_delete_event",
            "schedule_task"} <= EXTERNAL_TOOLS
    assert EXTERNAL_TOOLS - {"schedule_reminder"} <= names        # schedule_reminder: tool of the remote channels


async def _request(manager, tool, decision=None, conversation="c1"):
    """Calls request(); answers the dialog with `decision` (None: there must be no dialog)."""
    events = []

    async def emit(event):
        events.append(event)
        if event.type == "permission_request":
            assert decision is not None, f"unexpected dialog for {tool}"
            manager.resolve(event.data["request_id"], decision)

    allowed = await manager.request(conversation, tool, {"to": "a@b.c"}, "summary", emit)
    return allowed, [e for e in events if e.type == "permission_request"]


def test_full_access_asks_for_external_tools_only():
    manager = PermissionManager({"send_email": "ask", "run_shell": "ask", "calendar_add_event": "auto",
                                 "write_file": "ask"})
    manager.set_full_access("c1", True)
    allowed, dialogs = run(_request(manager, "send_email", "allow_once"))
    assert allowed and len(dialogs) == 1                           # asked although "approve all" is on
    allowed, dialogs = run(_request(manager, "send_email", "deny"))
    assert not allowed and len(dialogs) == 1
    for tool in ("run_shell", "write_file"):                       # everything else: full access as before
        allowed, dialogs = run(_request(manager, tool))
        assert allowed and not dialogs
    # The user's own "auto" policy keeps working (inside and outside full access)
    allowed, dialogs = run(_request(manager, "calendar_add_event"))
    assert allowed and not dialogs
    # "Always allow" in this chat is an explicit grant: it keeps working
    allowed, _ = run(_request(manager, "send_email", "allow_always"))
    allowed, dialogs = run(_request(manager, "send_email"))
    assert allowed and not dialogs


def test_confirm_external_off_is_the_old_full_access():
    manager = PermissionManager({"send_email": "ask"}, confirm_external=False)
    manager.set_full_access("c1", True)
    allowed, dialogs = run(_request(manager, "send_email"))
    assert allowed and not dialogs


def test_without_full_access_nothing_changes():
    manager = PermissionManager({"send_email": "ask", "schedule_task": "auto"})
    allowed, dialogs = run(_request(manager, "send_email", "allow_once"))
    assert allowed and len(dialogs) == 1
    allowed, dialogs = run(_request(manager, "schedule_task"))
    assert allowed and not dialogs


def test_services_read_the_setting(services):
    assert services.settings.agent.confirm_external_actions is True
    assert services.permissions.confirm_external is True and services.permissions.is_external("send_email")


def test_full_access_send_email_in_the_agent_loop_asks(services):
    from tests.unit.agents.modes.test_plan_mode import make_loop

    loop, context = make_loop(services, ["send_email"], plan_mode=False)
    services.permissions.set_full_access(context.conversation_id, True)
    dialogs = []

    async def emit(event):
        if event.type == "permission_request":
            dialogs.append(event)
            services.permissions.resolve(event.data["request_id"], "deny")
    context.emit = emit
    result, denied = run(loop._run_tool_safely({"id": "1", "name": "send_email",
                                                "arguments": {"to": "a@b.c", "subject": "s", "body": "b"}}))
    assert dialogs and dialogs[0].data["tool"] == "send_email" and denied and not result.ok


def test_automation_keeps_its_allowed_tools(services):
    """Scheduled task created by the user to send emails: no full access, its dialog is answered by allowed_tools."""
    from engine.assistant.scheduler.scheduler_service import RunningJob, SchedulerService

    outcome = {}

    class Runner:
        async def stream_turn(self, request):
            outcome["request"] = request
            queue: asyncio.Queue = asyncio.Queue()

            async def emit(event):
                await queue.put(event)
            task = asyncio.ensure_future(services.permissions.request(
                request.conversation_id, "send_email", {"to": "me@x.y"}, "send", emit))
            event = await queue.get()
            yield event.to_sse()
            outcome["allowed"] = await task
            yield "data: " + json.dumps({"type": "token", "text": "sent"}) + "\n\n"
            yield "data: " + json.dumps({"type": "done"}) + "\n\n"           # the end every real stream has

    scheduler = SchedulerService(services, None)
    scheduler._runner = Runner()
    for allowed_tools, expected in ((["send_email"], True), ([], False)):
        run(scheduler.run_agent_task({"conversation_id": None, "title": "Mail", "user_id": None,
                                      "prompt": "Send me the daily summary by email",
                                      "allowed_tools": allowed_tools}, RunningJob("t1", "Mail", "agent", None)))
        assert outcome["request"].full_access is False and outcome["request"].autonomous
        assert outcome["allowed"] is expected


# --------------------------------------------------------------------------- #
# Intent card decision
# --------------------------------------------------------------------------- #

def test_card_only_for_long_tasks():
    from engine.agents.modes.requirements import Requirement, RequirementSet

    short = build_contract("Explain how the cache works")
    assert not wants_intent_card(None, "deep", "x")
    assert not wants_intent_card(short, "normal", "Explain how the cache works")
    assert wants_intent_card(short, "deep", "Explain how the cache works")
    assert wants_intent_card(short, "heavy", "x")
    assert wants_intent_card(short, "normal", "Update a.py, b.py and c/d.py to the new API")
    items = [Requirement(id=i, text=f"r{i}") for i in range(1, 5)]
    assert wants_intent_card(build_contract("x", requirements=RequirementSet(items=items)), "normal", "x")
    assert not wants_intent_card(build_contract("x", requirements=RequirementSet(items=items[:3])), "normal", "x")
    card = short.card("intent-1")
    assert card["kind"] == "intent" and "path" not in card and card["action"] == "explain"
    assert set(card) >= {"id", "goal", "action", "constraints", "assumptions", "unknowns", "format"}


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner
# --------------------------------------------------------------------------- #

READ_ONLY_REQUEST = ("Explain how the safe_div function in calc.py works and why it returns None for a zero divisor. "
                     "Don't change anything.")
DO_IT = "ok, do it: add a docstring to safe_div in calc.py explaining the None result"


def recording_runner(services):
    from tests.unit.agents.strategy.test_requirements_attempts import offline_runner

    runner, fake = offline_runner(services)
    fake.tool_lists = []
    plain = fake.chat_stream

    def chat_stream(model, messages, tools=None, think=None, options=None, **kwargs):
        fake.tool_lists.append([t["function"]["name"] for t in tools or []])
        return plain(model, messages, tools=tools, think=think, options=options)
    services.ollama.chat_stream = chat_stream
    return runner, fake


def all_text(calls):
    return "\n".join(str(m.get("content")) for messages in calls for m in messages)


def test_multi_turn_read_only_then_do_it(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, write_call
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = recording_runner(services)

    async def turn(conversation_id, message, script):
        fake.scripts = script
        before_calls, before_tools = len(fake.calls), len(fake.tool_lists)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                model=MODEL, language="en", verification="light")))
        return events, fake.calls[before_calls:], fake.tool_lists[before_tools:]

    async def scenario():
        events1, calls1, tools1 = await turn(None, READ_ONLY_REQUEST, [
            write_call("calc.py", "x = 1\n"),                       # a write attempt: refused
            {"message": {"content": "safe_div returns None when b is 0. I would add a docstring."}, "done": True}])
        conversation_id = events1[0]["conversation"]["id"]
        events2, calls2, tools2 = await turn(conversation_id, DO_IT, [
            write_call("calc.py", "def safe_div(a, b):\n    \"\"\"None when b is zero.\"\"\"\n"
                                  "    return None if b == 0 else a / b\n"),
            {"message": {"content": "Docstring added."}, "done": True}])
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, (events1, events2), (calls1, calls2), (tools1, tools2)

    conversation_id, events, calls, tools = run(scenario())
    for turn_events in events:
        assert turn_events[-1]["type"] == "done"
        assert not [e for e in turn_events if e["type"] == "error"]
    target = chat_folder(services.settings.paths.workspace_dir, conversation_id, "workspace") / "calc.py"
    # Turn 1: write tools never offered, the write attempt refused, the turn note says why
    assert tools[0] and all("write_file" not in names and "read_file" in names for names in tools[0])
    text1 = all_text(calls[0])
    assert READ_ONLY_TURN_NOTE in text1
    assert READ_ONLY_REFUSAL.format(name="write_file").split(":")[0] in text1
    # Turn 2: its own contract ("do it" is not read-only): write_file offered and the file written
    assert tools[1] and all("write_file" in names for names in tools[1])
    # Turn 1's note may be rendered with its own request; turn 2 adds no new one
    assert all_text([calls[1][-1]]).count(READ_ONLY_TURN_NOTE) <= all_text([calls[0][-1]]).count(READ_ONLY_TURN_NOTE)
    assert target.exists() and "None when b is zero" in target.read_text()


def test_multi_turn_contract_off_changes_nothing(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, write_call
    from engine.agents.chat.runner import ChatTurnRequest

    services.settings.agent.intent_contract = False
    runner, fake = recording_runner(services)

    async def scenario():
        fake.scripts = [write_call("calc.py", "x = 1\n"), {"message": {"content": "Done."}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message=READ_ONLY_REQUEST,
                                                                model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events[0]["conversation"]["id"]

    conversation_id = run(scenario())
    assert all("write_file" in names for names in fake.tool_lists)
    assert READ_ONLY_TURN_NOTE not in all_text(fake.calls)
    assert (chat_folder(services.settings.paths.workspace_dir, conversation_id, "workspace") / "calc.py").exists()


LONG_QUESTION = ("Tell me in two sentences, in Italian, why the sky is blue during the day and red at sunset, "
                 "with a simple explanation for a child please")


def test_multi_turn_intent_card_once_for_long_tasks(services):
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = recording_runner(services)

    async def turn(conversation_id, effort):
        fake.scripts = [{"message": {"content": "Il cielo è blu..."}, "done": True}]
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=LONG_QUESTION,
                                                              model=MODEL, language="en", effort=effort)))

    async def scenario():
        events1 = await turn(None, "deep")
        conversation_id = events1[0]["conversation"]["id"]
        events2 = await turn(conversation_id, "normal")
        events3 = await turn(conversation_id, "deep")
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, events3

    events = run(scenario())
    cards = [[e["file"] for e in turn_events if e["type"] == "attachment" and e["file"].get("kind") == "intent"]
             for turn_events in events]
    for turn_events in events:
        assert turn_events[-1]["type"] == "done" and not [e for e in turn_events if e["type"] == "error"]
    assert len(cards[0]) == 1 and len(cards[2]) == 1              # deep effort: once per turn
    assert cards[1] == []                                          # short, normal effort: no card
    card = cards[0][0]
    assert "path" not in card and card["format"] == "max_sentences:2" and card["goal"]
    assert set(card) >= {"id", "kind", "goal", "action", "constraints", "assumptions", "unknowns", "format"}
