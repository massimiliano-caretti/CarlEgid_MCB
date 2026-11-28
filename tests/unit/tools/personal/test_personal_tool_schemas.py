"""
Input schemas of the personal tools (engine/tools/personal, plus the channels' schedule_reminder) as the real contract
under strict validation: the calls real models make still pass, what run() refuses is refused before it runs, and
update_working_memory can no longer wipe the notepad with an empty call (found live).
"""

import asyncio
from types import SimpleNamespace

import pytest

from engine.integrations.channels.common import ScheduleReminderTool
from engine.tools.framework.arguments import check_arguments
from engine.tools.personal.calendar import CalendarAddEventTool, CalendarListEventsTool
from engine.tools.personal.chats import ListOpenChatsTool, SendToChatTool
from engine.tools.personal.email import ReadEmailTool, SendEmailTool
from engine.tools.personal.knowledge import SearchDocumentsTool
from engine.tools.personal.memory import RememberTool, SearchConversationsTool, UpdateWorkingMemoryTool
from engine.tools.personal.photo_memory import RecallWhereTool, RememberWhereTool
from engine.tools.personal.recall import RecallContextTool
from engine.tools.personal.scheduling import ScheduleTaskTool
from engine.tools.personal.skills import RunSkillTool
from engine.tools.personal.todos import UpdateTodosTool
from engine.tools.personal.user_actions import AddUserActionTool, ListUserActionsTool
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of


def violations(tool, arguments) -> list[str]:
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool).violations


# ---------------------------------------------------------------------------
# update_working_memory: an empty call never blanks the notepad
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("arguments", [{}, {"content": None}])
def test_empty_working_memory_update_is_refused_by_the_schema(arguments):
    assert violations(UpdateWorkingMemoryTool(), arguments)


@pytest.mark.parametrize("arguments", [{}, {"content": ""}, {"content": "   \n"}, {"content": None}])
def test_empty_working_memory_update_is_refused_by_run_and_keeps_the_notepad(arguments):
    store = {"c1": "## Goal\nship it"}
    memory = SimpleNamespace(get=lambda cid: store.get(cid), set=lambda cid, text: store.__setitem__(cid, text) or text)
    context = SimpleNamespace(conversation_id="c1", services=SimpleNamespace(working_memory=memory))
    result = asyncio.run(UpdateWorkingMemoryTool().run(arguments, context))
    assert not result.ok
    assert store["c1"] == "## Goal\nship it"


def test_empty_content_with_a_section_empties_only_that_section():
    # The other protection (main): empty content is allowed together with 'section' and clears that section only
    store = {"c1": "## Goal\nship it\n## Plan\n- [ ] old step"}
    memory = SimpleNamespace(get=lambda cid: store.get(cid), set=lambda cid, text: store.__setitem__(cid, text) or text)
    context = SimpleNamespace(conversation_id="c1", services=SimpleNamespace(working_memory=memory))
    assert not violations(UpdateWorkingMemoryTool(), {"content": "", "section": "Plan"})
    assert asyncio.run(UpdateWorkingMemoryTool().run({"content": "", "section": "Plan"}, context)).ok
    assert "ship it" in store["c1"] and "old step" not in store["c1"]


def test_working_memory_update_with_content_still_validates():
    assert not violations(UpdateWorkingMemoryTool(), {"content": "## Plan\n- [ ] step", "section": "Plan"})


# ---------------------------------------------------------------------------
# Calls real models make (and values run() clamps or maps) must pass
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool, arguments", [
    (RememberTool(), {"description": "Prefers Italian", "content": "The user prefers answers in Italian"}),
    (RememberTool(), {"type": "Feedback", "description": "d", "content": "c", "name": "x"}),
    (SearchConversationsTool(), {"query": "docker", "max_results": 50}),
    (SearchConversationsTool(), {"query": "docker", "max_results": "0"}),
    (ReadEmailTool(), {"count": 200}),
    (ReadEmailTool(), {}),
    (SendEmailTool(), {"to": "a@example.org", "subject": "Hi", "body": "Text"}),
    (SearchDocumentsTool(), {"query": "budget", "max_results": 99, "types": "pdf", "date_from": "2026-01-01"}),
    (SearchDocumentsTool(), {"query": "budget", "queries": ["a", "b", "c", "d", "e", "f"], "max_results": 0}),
    (RecallContextTool(), {"id": "#17"}),
    (RecallContextTool(), {"id": 17, "max_tokens": 50000}),
    (RecallContextTool(), {"query": "timeout_ms", "max_tokens": 10}),
    (UpdateTodosTool(), {"items": ["read the code", "write the test"]}),
    (UpdateTodosTool(), {"items": [{"id": "1", "text": "read", "status": "completed"}, {"text": "test"}]}),
    (UpdateTodosTool(), {"items": '[{"id": "1", "text": "read", "status": "in_progress"}]'}),
    (AddUserActionTool(), {"title": "Install ffmpeg", "why": "video export", "priority": "urgent",
                           "due": "2026-11-01T09:00"}),
    (ListUserActionsTool(), {"id": "abc", "status": "Done"}),
    (CalendarAddEventTool(), {"title": "Dentist", "start": "2026-10-15T15:00", "remind_minutes_before": 0}),
    (CalendarAddEventTool(), {"title": "Dentist", "start": "2026-10-15T15:00", "remind_minutes_before": "30"}),
    (CalendarListEventsTool(), {}),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "once",
                          "schedule": '{"at": "2026-10-15T09:00"}'}),
    (ScheduleTaskTool(), {"title": "t", "kind": "agent_task", "prompt": "p", "schedule_type": "weekly",
                          "schedule": {"time": "09:00", "weekdays": ["0", 4, 9]}}),
    (ScheduleTaskTool(), {"title": "t", "kind": "agent_task", "prompt": "p", "schedule_type": "event",
                          "schedule": {"event": "webpage", "url": "https://example.org", "check_minutes": 1}}),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "interval",
                          "schedule": {"every_minutes": "60", "note": "extra keys are dropped by the code"}}),
    (ScheduleReminderTool(), {"title": "t", "prompt": "p", "schedule_type": "daily", "schedule": {"time": "08:30"}}),
])
def test_real_calls_still_validate(tool, arguments):
    assert not violations(tool, arguments)


@pytest.mark.parametrize("tool, arguments", [
    (CalendarAddEventTool(), {"title": "x", "start": "2026-10-15T15:00", "remind_minutes_before": -5}),
    (CalendarAddEventTool(), {"title": "x", "start": "2026-10-15T15:00", "remind_minutes_before": 10 ** 7}),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "interval",
                          "schedule": {"every_minutes": 2}}),
    (ScheduleReminderTool(), {"title": "t", "prompt": "p", "schedule_type": "event", "schedule": {"event": "feed"}}),
    (SendEmailTool(), {"to": [], "subject": "s", "body": "b"}),
])
def test_values_run_refuses_are_refused_before_it_runs(tool, arguments):
    assert violations(tool, arguments)


# ---------------------------------------------------------------------------
# Tools outside the default registry: same lint as the registered ones
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool", [ScheduleReminderTool(), RememberWhereTool(), RecallWhereTool(), ListOpenChatsTool(),
                                  SendToChatTool(), RunSkillTool(["pdf-forms"])])
def test_unregistered_personal_tools_pass_the_description_lint(tool):
    # schedule_reminder's `schedule` is the args object of its schedule_type catalogue: exempt as for registered tools
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()
