"""
Every personal tool (engine/tools/personal, plus the channels' schedule_reminder) against its trimmed schema:

  1. the calls real models make pass strict validation;
  2. a wrong shape is refused, and the refusal names the field;
  3. a value run() clamps, defaults or maps (TM-5) passes the schema AND run() really clamps it (fakes or the
     isolated `services` fixture: temp folders only, never real data, mail accounts or the network);
  4. the description lint finds nothing.
"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.integrations.channels.common import ScheduleReminderTool
from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.base import ToolContext
from engine.tools.personal import email as email_tools
from engine.tools.personal import knowledge as knowledge_tools
from engine.tools.personal.calendar import (
    CalendarAddEventTool, CalendarDeleteEventTool, CalendarExportTool, CalendarListEventsTool, ContactsFindTool,
    ContactsSaveTool,
)
from engine.tools.personal.chats import ListOpenChatsTool, SendToChatTool
from engine.tools.personal.email import ReadEmailTool, SendEmailTool
from engine.tools.personal.knowledge import AddKnowledgeSourceTool, ListKnowledgeSourcesTool, SearchDocumentsTool
from engine.tools.personal.location import LocateMeTool
from engine.tools.personal.memory import (
    ForgetTool, RecallTool, RememberTool, SearchConversationsTool, UpdateWorkingMemoryTool,
)
from engine.tools.personal.photo_memory import ITEM_CHARS, RecallWhereTool, RememberWhereTool, _clean
from engine.tools.personal.recall import HARD_MAX_TOKENS, RecallContextTool
from engine.tools.personal.scheduling import CancelScheduledTaskTool, ListScheduledTasksTool, ScheduleTaskTool
from engine.tools.personal.skills import RunSkillTool, SaveSkillTool, SearchSkillsTool
from engine.tools.personal.todos import UpdateTodosTool
from engine.tools.personal.user_actions import AddUserActionTool, ListUserActionsTool
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

ALL_TOOLS = [
    ScheduleTaskTool(), ScheduleReminderTool(), ListScheduledTasksTool(), CancelScheduledTaskTool(),
    CalendarAddEventTool(), CalendarListEventsTool(), CalendarDeleteEventTool(), CalendarExportTool(),
    ContactsSaveTool(), ContactsFindTool(), SendEmailTool(), ReadEmailTool(), SearchDocumentsTool(),
    AddKnowledgeSourceTool(), ListKnowledgeSourcesTool(), UpdateWorkingMemoryTool(), RememberTool(), RecallTool(),
    ForgetTool(), SearchConversationsTool(), RecallContextTool(), SaveSkillTool(), SearchSkillsTool(),
    RunSkillTool(["pdf-forms"]), UpdateTodosTool(), AddUserActionTool(), ListUserActionsTool(), LocateMeTool(),
    RememberWhereTool(), RecallWhereTool(), ListOpenChatsTool(), SendToChatTool(),
]


def check(tool, arguments):
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


def run(tool, arguments, context):
    """run() with the arguments as the loop hands them over: normalised by the strict check, which must pass."""
    checked = check(tool, arguments)
    assert not checked.violations, checked.violations
    return asyncio.run(tool.run(checked.arguments, context))


def fake_context(**services) -> SimpleNamespace:
    async def status(text):
        return None
    return SimpleNamespace(conversation_id="c1", user_id=None, restricted=False, learn=True, project_root=None,
                           services=SimpleNamespace(**services), status=status)


def real_context(services, conversation_id="c1") -> ToolContext:
    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture()
def scheduled(services):
    """The isolated services with a task store (the scheduler service itself is created at the engine's start-up)."""
    from engine.assistant.scheduler.task_store import TaskStore

    services.scheduler = SimpleNamespace(tasks=TaskStore(services.database))
    return services


def future(days=2, hour=10) -> str:
    return (datetime.now() + timedelta(days=days)).replace(hour=hour, minute=0).strftime("%Y-%m-%dT%H:%M")


# ---------------------------------------------------------------------------
# 4. The description lint
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ALL_TOOLS, ids=lambda tool: tool.name)
def test_every_personal_tool_passes_the_description_lint(tool):
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()


# ---------------------------------------------------------------------------
# 1. Real calls pass
# ---------------------------------------------------------------------------

REAL_CALLS = [
    (ScheduleTaskTool(), {"title": "Dentist", "kind": "reminder", "prompt": "Go to the dentist",
                          "schedule_type": "once", "schedule": {"at": "2026-10-20T09:00"}}),
    (ScheduleTaskTool(), {"title": "Mail", "kind": "agent_task", "prompt": "summarise the emails",
                          "schedule_type": "daily", "schedule": {"time": "08:30"}}),
    (ScheduleTaskTool(), {"title": "Water", "kind": "reminder", "prompt": "drink", "schedule_type": "interval",
                          "schedule": {"every_minutes": 60}}),
    (ScheduleTaskTool(), {"title": "Gym", "kind": "reminder", "prompt": "gym", "schedule_type": "weekly",
                          "schedule": {"time": "18:00", "weekdays": [0, 2, 4]}}),
    (ScheduleTaskTool(), {"title": "PDF", "kind": "agent_task", "prompt": "file the PDF", "schedule_type": "event",
                          "schedule": {"event": "folder", "path": "~/Downloads", "pattern": "*.pdf"}}),
    (ScheduleTaskTool(), {"title": "Boss", "kind": "agent_task", "prompt": "tell me", "schedule_type": "event",
                          "schedule": {"event": "email", "from": "boss", "subject": "urgent"}}),
    (ScheduleTaskTool(), {"title": "Call", "kind": "callback", "prompt": "the result", "schedule_type": "once",
                          "schedule": {"at": "2026-10-15T18:00"}}),
    (ScheduleReminderTool(), {"title": "t", "prompt": "p", "schedule_type": "weekly",
                              "schedule": {"time": "09:00", "weekdays": [1]}}),
    (ListScheduledTasksTool(), {}),
    (CancelScheduledTaskTool(), {"task_id": "abc123"}),
    (CalendarAddEventTool(), {"title": "Dentist", "start": "2026-10-20T15:00", "end": "2026-10-20T16:00",
                              "location": "Via Roma 1", "notes": "bring the card", "remind_minutes_before": 30}),
    (CalendarAddEventTool(), {"title": "Holiday", "start": "2026-12-24"}),
    (CalendarListEventsTool(), {"start": "2026-10-15", "end": "2026-10-22"}),
    (CalendarDeleteEventTool(), {"event_id": "e1"}),
    (CalendarExportTool(), {}),
    (ContactsSaveTool(), {"name": "Anna Rossi", "email": "anna@example.org", "phone": "+39 333", "notes": "dentist"}),
    (ContactsFindTool(), {"query": "anna"}),
    (ContactsFindTool(), {}),
    (SendEmailTool(), {"to": ["a@example.org"], "subject": "Hi", "body": "Text", "attachments": ["report.pdf"]}),
    (ReadEmailTool(), {"count": 10, "search": "invoice"}),
    (SearchDocumentsTool(), {"query": "budget 2026", "queries": ["budget", "costs"], "collection": "work",
                             "max_results": 8, "date_from": "2026-01-01", "date_to": "2026-06-30",
                             "types": ["pdf", "docx"], "name": "reports", "author": "Rossi"}),
    (AddKnowledgeSourceTool(), {"path": "~/Documents"}),
    (ListKnowledgeSourcesTool(), {}),
    (UpdateWorkingMemoryTool(), {"content": "## Goal\nship it"}),
    (RememberTool(), {"name": "language-preference", "type": "user", "description": "Prefers Italian",
                      "content": "Answer in Italian"}),
    (RecallTool(), {"query": "language"}),
    (ForgetTool(), {"name": "language-preference"}),
    (SearchConversationsTool(), {"query": "docker compose", "max_results": 3}),
    (RecallContextTool(), {"id": 17, "query": "timeout", "max_tokens": 1000}),
    (SaveSkillTool(), {"name": "md_to_pdf", "description": "Markdown to PDF", "code": "print(1)"}),
    (SearchSkillsTool(), {"query": "markdown to pdf"}),
    (RunSkillTool(["pdf-forms"]), {"name": "pdf-forms", "task": "fill form.pdf"}),
    (UpdateTodosTool(), {"items": [{"id": "1", "text": "read", "status": "in_progress"},
                                   {"id": "2", "text": "test", "status": "pending"}]}),
    (AddUserActionTool(), {"title": "Install ffmpeg", "why": "video export", "command": "sudo apt install ffmpeg",
                           "details": "once", "priority": "high", "due": "2026-11-01"}),
    (ListUserActionsTool(), {}),
    (ListUserActionsTool(), {"id": "abc", "status": "dismissed"}),
    (LocateMeTool(), {}),
    (RememberWhereTool(), {"item": "the car keys", "note": "in the drawer"}),
    (RecallWhereTool(), {"item": "keys"}),
    (ListOpenChatsTool(), {}),
    (SendToChatTool(), {"chat": "Research", "message": "the data is ready"}),
]


@pytest.mark.parametrize("tool, arguments", REAL_CALLS, ids=lambda value: getattr(value, "name", ""))
def test_real_calls_pass_strict_validation(tool, arguments):
    assert not check(tool, arguments).violations


def test_every_tool_has_a_real_call():
    assert {tool.name for tool, _ in REAL_CALLS} == {tool.name for tool in ALL_TOOLS}


# ---------------------------------------------------------------------------
# 2. Wrong shapes are refused, naming the field
# ---------------------------------------------------------------------------

WRONG_CALLS = [
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "once"}, "schedule"),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "once",
                          "schedule": {"time": "08:30"}}, "schedule.at"),
    (ScheduleTaskTool(), {"title": "t", "kind": "alarm", "prompt": "p", "schedule_type": "once",
                          "schedule": {"at": "2026-10-20T09:00"}}, "kind"),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "hourly",
                          "schedule": {}}, "schedule_type"),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "weekly",
                          "schedule": {"time": "09:00"}}, "schedule.weekdays"),
    (ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "event",
                          "schedule": {"event": "tv"}}, "schedule.event"),
    (ScheduleReminderTool(), {"title": "t", "prompt": "p", "schedule_type": "daily", "schedule": {}}, "schedule.time"),
    (CancelScheduledTaskTool(), {}, "task_id"),
    (CalendarAddEventTool(), {"title": "x"}, "start"),
    (CalendarAddEventTool(), {"title": "x", "start": "2026-10-20T15:00", "remind_minutes_before": "soon"},
     "remind_minutes_before"),
    (CalendarListEventsTool(), {"start": ["2026-10-15"]}, "start"),
    (CalendarDeleteEventTool(), {}, "event_id"),
    (ContactsSaveTool(), {"email": "a@example.org"}, "name"),
    (ContactsFindTool(), {"query": {"name": "anna"}}, "query"),
    (SendEmailTool(), {"to": ["a@example.org"], "body": "b"}, "subject"),
    (ReadEmailTool(), {"count": "many"}, "count"),
    (SearchDocumentsTool(), {"max_results": 3}, "query"),
    (SearchDocumentsTool(), {"query": "q", "types": {"pdf": True}}, "types"),
    (AddKnowledgeSourceTool(), {}, "path"),
    (UpdateWorkingMemoryTool(), {"section": "Plan"}, "content"),
    (RememberTool(), {"description": "d"}, "content"),
    (RecallTool(), {}, "query"),
    (ForgetTool(), {}, "name"),
    (SearchConversationsTool(), {"query": "q", "max_results": "lots"}, "max_results"),
    (RecallContextTool(), {"query": "q", "max_tokens": "all"}, "max_tokens"),
    (SaveSkillTool(), {"name": "n", "description": "d"}, "code"),
    (SearchSkillsTool(), {}, "query"),
    (RunSkillTool(["pdf-forms"]), {"name": "other", "task": "t"}, "name"),
    (UpdateTodosTool(), {}, "items"),
    (AddUserActionTool(), {"title": "Install ffmpeg"}, "why"),
    (ListUserActionsTool(), {"id": "a", "status": "open"}, "status"),
    (RememberWhereTool(), {"note": "drawer"}, "item"),
    (RecallWhereTool(), {}, "item"),
    (SendToChatTool(), {"chat": "Research"}, "message"),
]


@pytest.mark.parametrize("tool, arguments, field", WRONG_CALLS, ids=lambda value: getattr(value, "name", None))
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    found = check(tool, arguments).violations
    assert found and any(f"`{field}" in text for text in found), found


def test_the_refusal_of_a_schedule_carries_the_shape_of_its_type():
    # The catalogue keyed by schedule_type: a wrong schedule is answered with the keys that type expects
    checked = check(ScheduleTaskTool(), {"title": "t", "kind": "reminder", "prompt": "p", "schedule_type": "interval",
                                         "schedule": {"minutes": 60}})
    assert "every_minutes" in checked.expected


# ---------------------------------------------------------------------------
# 3. Clamped, defaulted and mapped values pass, and run() applies them
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("given, used", [(200, 50), (0, 5), (-3, 1), (None, 5), (7, 7)])
def test_read_email_count_is_clamped_by_run(monkeypatch, given, used):
    seen = {}

    def read_inbox(settings, count, search):
        seen.update(count=count, search=search)
        return "no emails"
    monkeypatch.setattr(email_tools, "read_inbox_sync", read_inbox)
    context = fake_context(settings=SimpleNamespace(email=None, agent=SimpleNamespace(max_tool_output_chars=4000)))
    arguments = {"search": 'in"voice\nx'} | ({} if given is None else {"count": given})
    assert run(ReadEmailTool(), arguments, context).ok
    assert seen == {"count": used, "search": "invoice x"}


class FakeKnowledge:
    def __init__(self):
        self.calls = []
        self.evidence = None

    def has_sources(self, owner):
        return True

    async def search(self, query, owner, **kwargs):
        self.calls.append({"query": query, **kwargs})
        return []


def search_documents_context(monkeypatch) -> tuple[SimpleNamespace, FakeKnowledge]:
    knowledge = FakeKnowledge()
    monkeypatch.setattr(knowledge_tools, "chat_search_scope", lambda services, conversation, user: (user, None, None))
    monkeypatch.setattr(knowledge_tools, "record_search", lambda *args, **kwargs: None)

    async def no_proposal(*args, **kwargs):
        return False
    monkeypatch.setattr(knowledge_tools, "propose_reranker", no_proposal)
    settings = SimpleNamespace(knowledge=SimpleNamespace(query_decomposition="off", neighbour_chunks=1),
                               agent=SimpleNamespace(max_tool_output_chars=4000))
    context = fake_context(knowledge=knowledge, settings=settings,
                           conversations=SimpleNamespace(get_conversation=lambda cid: None))
    return context, knowledge


@pytest.mark.parametrize("given, used", [(99, 15), (0, 6), (-4, 1), (None, 6), (9, 9)])
def test_search_documents_max_results_is_clamped_by_run(monkeypatch, given, used):
    context, knowledge = search_documents_context(monkeypatch)
    arguments = {"query": "budget"} | ({} if given is None else {"max_results": given})
    assert run(SearchDocumentsTool(), arguments, context).ok
    assert knowledge.calls[0]["top_k"] == used


def test_search_documents_keeps_the_first_subquestions_and_takes_one_type_as_a_list(monkeypatch):
    from engine.knowledge.retrieval import MAX_SUBQUESTIONS

    context, knowledge = search_documents_context(monkeypatch)
    queries = [f"part {n}" for n in range(MAX_SUBQUESTIONS + 3)]
    assert run(SearchDocumentsTool(), {"query": "q", "queries": queries, "types": "PDF"}, context).ok
    assert knowledge.calls[0]["subqueries"] == queries[:MAX_SUBQUESTIONS]
    assert knowledge.calls[0]["filters"] == {"types": [".pdf"]}


@pytest.mark.parametrize("given, used", [(50, 10), (0, 5), (-2, 1), (None, 5), (3, 3)])
def test_search_conversations_max_results_is_clamped_by_run(given, used):
    seen = {}

    async def search(query, user_id, top_k, exclude_conversation_id=None):
        seen.update(top_k=top_k, excluded=exclude_conversation_id)
        return []
    context = fake_context(recall=SimpleNamespace(search=search))
    arguments = {"query": "docker"} | ({} if given is None else {"max_results": given})
    assert run(SearchConversationsTool(), arguments, context).ok
    assert seen == {"top_k": used, "excluded": "c1"}


class FakeArchive:
    def __init__(self, text):
        self.text = text

    def item(self, cid, number):
        return SimpleNamespace(text=self.text) if number == 17 else None


@pytest.mark.parametrize("given, shown", [(50000, int(HARD_MAX_TOKENS * 3.5)), (10, 350), (None, 7000)])
def test_recall_context_max_tokens_is_clamped_by_run(monkeypatch, given, shown):
    from engine.agents import virtual_context
    from engine.tools.files import files

    archive = FakeArchive("x" * 100_000)
    vc = SimpleNamespace(archive=archive, config=SimpleNamespace(recall_max_tokens=2000))
    monkeypatch.setattr(virtual_context, "of", lambda services: vc)
    monkeypatch.setattr(virtual_context, "describe_item", lambda item: "a tool result")
    monkeypatch.setattr(files, "planned_context_tokens", lambda context: 0)
    arguments = {"id": "#17"} | ({} if given is None else {"max_tokens": given})
    result = run(RecallContextTool(), arguments, fake_context())
    assert result.ok and f"shown {shown} of 100000 characters" in result.output


def test_recall_context_takes_the_id_as_a_number_or_as_text(monkeypatch):
    from engine.agents import virtual_context

    vc = SimpleNamespace(archive=FakeArchive("the archived text"), config=SimpleNamespace(recall_max_tokens=2000))
    monkeypatch.setattr(virtual_context, "of", lambda services: vc)
    monkeypatch.setattr(virtual_context, "describe_item", lambda item: "a tool result")
    for value in (17, "17", "#17"):
        result = run(RecallContextTool(), {"id": value}, fake_context())
        assert result.ok and "the archived text" in result.output


@pytest.mark.parametrize("given, stored", [("Feedback", "feedback"), ("preference", "user"), (None, "user")])
def test_remember_maps_any_type(services, given, stored):
    async def no_embedding(*args, **kwargs):
        return None
    services.long_term_memory._embed = no_embedding
    arguments = {"description": "Prefers Italian", "content": "Answer in Italian"} | (
        {} if given is None else {"type": given})
    result = run(RememberTool(), arguments, real_context(services))
    assert result.ok and result.output.endswith(f"[{stored}]")


def test_update_todos_maps_statuses_and_takes_plain_strings():
    result = run(UpdateTodosTool(), {"items": [{"text": "read", "status": "completed"}, "write the test",
                                               {"text": "ship", "status": "someday"}, {"text": ""}]},
                 fake_context())
    assert result.ok
    assert "1 done, 0 in progress, 2 pending" in result.output
    assert "unknown status 'someday', set to pending" in result.output and "item 4 ignored" in result.output


def test_update_todos_keeps_the_first_items_and_cuts_long_texts():
    from engine.agents.review.todos import MAX_ITEMS, MAX_TEXT_CHARS, TODO_STORE

    items = [{"text": "x" * (MAX_TEXT_CHARS + 50)} for _ in range(MAX_ITEMS + 5)]
    context = fake_context()
    context.conversation_id = "clamps-todos"
    result = run(UpdateTodosTool(), {"items": items}, context)
    board = TODO_STORE.board("clamps-todos")
    assert result.ok and f"only the first {MAX_ITEMS} items are kept" in result.output
    assert len(board.items) == MAX_ITEMS and len(board.items[0].text) == MAX_TEXT_CHARS


@pytest.mark.parametrize("given, stored", [("urgent", "high"), ("Medium", "normal"), ("whatever", "normal"),
                                           (None, "normal"), ("low", "low")])
def test_add_user_action_maps_any_priority(services, given, stored):
    from engine.memory.user_actions import user_action_store

    arguments = {"title": f"Install ffmpeg {given}", "why": "video export"} | (
        {} if given is None else {"priority": given})
    result = run(AddUserActionTool(), arguments, real_context(services))
    assert result.ok and f"priority {stored}" in result.output
    assert [item["priority"] for item in user_action_store(services).list(None)] == [stored]


def test_add_user_action_refuses_a_due_date_it_cannot_read(services):
    result = run(AddUserActionTool(), {"title": "t", "why": "w", "due": "next week"}, real_context(services))
    assert not result.ok and "due date" in result.output


def test_list_user_actions_closes_an_item_with_a_status_in_any_case(services):
    from engine.memory.user_actions import user_action_store

    context = real_context(services)
    created = run(AddUserActionTool(), {"title": "Sign in", "why": "sync"}, context)
    item_id = created.output.split("(id ")[1].split(",")[0]
    result = run(ListUserActionsTool(), {"id": item_id, "status": "Done"}, context)
    assert result.ok and "marked done" in result.output
    assert user_action_store(services).get(item_id)["status"] == "done"


def test_schedule_task_raises_a_short_check_interval_and_ignores_bad_weekdays(scheduled):
    services = scheduled
    context = real_context(services)
    event = run(ScheduleTaskTool(), {"title": "Page", "kind": "reminder", "prompt": "p", "schedule_type": "event",
                                     "schedule": {"event": "webpage", "url": "https://example.org",
                                                  "check_minutes": 1}}, context)
    weekly = run(ScheduleTaskTool(), {"title": "Gym", "kind": "reminder", "prompt": "p", "schedule_type": "weekly",
                                      "schedule": {"time": "09:00", "weekdays": ["0", 4, 9]}}, context)
    assert event.ok and weekly.ok
    tasks = {task["title"]: task for task in services.scheduler.tasks.list(None)}
    assert tasks["Page"]["schedule"]["check_minutes"] == 5
    assert tasks["Gym"]["schedule"]["weekdays"] == [0, 4]


def test_schedule_task_keeps_the_first_120_characters_of_the_title_and_cancel_deletes_it(scheduled):
    services = scheduled
    context = real_context(services)
    assert run(ScheduleTaskTool(), {"title": "t" * 300, "kind": "reminder", "prompt": "p", "schedule_type": "daily",
                                    "schedule": {"time": "08:30"}}, context).ok
    listed = run(ListScheduledTasksTool(), {}, context)
    task_id = listed.output.split("[")[1].split("]")[0]
    assert ("t" * 120 + " (") in listed.output
    assert run(CancelScheduledTaskTool(), {"task_id": task_id}, context).ok
    assert not run(CancelScheduledTaskTool(), {"task_id": task_id}, context).ok


def test_schedule_reminder_is_a_reminder_and_refuses_events(scheduled):
    services = scheduled
    context = real_context(services)
    assert run(ScheduleReminderTool(), {"title": "Pills", "prompt": "take them", "schedule_type": "daily",
                                        "schedule": {"time": "08:00"}}, context).ok
    assert [task["kind"] for task in services.scheduler.tasks.list(None)] == ["reminder"]
    refused = check(ScheduleReminderTool(), {"title": "t", "prompt": "p", "schedule_type": "event",
                                             "schedule": {"event": "feed", "url": "https://example.org/rss"}})
    assert any("`schedule_type`" in text for text in refused.violations)


def test_calendar_add_event_reminder_zero_is_none_and_a_number_text_is_read(scheduled):
    services = scheduled
    context = real_context(services)
    assert run(CalendarAddEventTool(), {"title": "A", "start": future(), "remind_minutes_before": 0}, context).ok
    assert services.scheduler.tasks.list(None) == []
    result = run(CalendarAddEventTool(), {"title": "B", "start": future(), "remind_minutes_before": "30"}, context)
    assert result.ok and "Reminder 30 minutes before." in result.output
    assert [task["title"] for task in services.scheduler.tasks.list(None)] == ["B in 30 minutes"]


def test_calendar_add_event_keeps_the_first_200_characters_and_a_date_alone_is_midnight(services):
    context = real_context(services)
    day = future()[:10]
    assert run(CalendarAddEventTool(), {"title": "x" * 300, "start": day}, context).ok
    event, = services.calendar.list_events(None, datetime.fromisoformat(day).astimezone(),
                                           datetime.fromisoformat(day).astimezone() + timedelta(days=1))
    assert len(event["title"]) == 200 and event["start_at"].startswith(f"{day}T00:00")


def test_calendar_list_events_ranges(services):
    context = real_context(services)
    day = future(days=1)[:10]
    assert run(CalendarAddEventTool(), {"title": "Late", "start": f"{day}T23:00"}, context).ok
    # No range: the next 7 days; a date-only end includes that whole day
    assert "Late" in run(CalendarListEventsTool(), {}, context).output
    assert "Late" in run(CalendarListEventsTool(), {"start": day, "end": day}, context).output
    event_id = run(CalendarListEventsTool(), {}, context).output.split("[")[1].split("]")[0]
    assert run(CalendarDeleteEventTool(), {"event_id": event_id}, context).ok
    assert "No appointments" in run(CalendarListEventsTool(), {}, context).output


def test_calendar_export_writes_a_new_file_each_time(services):
    context = real_context(services)
    first = run(CalendarExportTool(), {}, context)
    second = run(CalendarExportTool(), {}, context)
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert all(path.suffix == ".ics" and path.is_file() for path in (*first.files, *second.files))


def test_contacts_save_updates_by_name_and_keeps_omitted_fields(services):
    context = real_context(services)
    assert run(ContactsSaveTool(), {"name": "Anna Rossi", "email": "anna@example.org", "phone": "1"}, context).ok
    assert run(ContactsSaveTool(), {"name": "anna rossi", "phone": "2", "email": ""}, context).ok
    found = run(ContactsFindTool(), {}, context).output
    assert found.count("Anna Rossi") == 1 and "<anna@example.org> 2" in found
    assert "No contacts found." == run(ContactsFindTool(), {"query": "nobody"}, context).output


def test_send_email_refuses_missing_attachments_before_sending(tmp_path):
    context = fake_context(settings=SimpleNamespace(email=None))
    context.project_root = context.code_root = tmp_path
    result = run(SendEmailTool(), {"to": "a@example.org", "subject": "s", "body": "b",
                                   "attachments": ["missing.pdf"]}, context)
    assert not result.ok and "missing.pdf" in result.output


def test_knowledge_sources_tools(tmp_path):
    started = []

    def add_source(path, user_id):
        if not path.startswith(str(tmp_path)):
            raise ValueError("not a folder")
        return {"id": "s1", "path": path}
    knowledge = SimpleNamespace(add_source=add_source, list_sources=lambda user_id: [],
                                list_collections=lambda user_id: [])
    scheduler = SimpleNamespace(start_background_job=lambda *args: started.append(args[0]))
    context = fake_context(knowledge=knowledge, scheduler=scheduler)
    assert run(AddKnowledgeSourceTool(), {"path": str(tmp_path)}, context).ok and len(started) == 1
    assert not run(AddKnowledgeSourceTool(), {"path": "/nowhere"}, context).ok
    assert run(ListKnowledgeSourcesTool(), {}, context).output == "No indexed folders."


def test_memory_tools_in_a_temporary_chat_change_nothing():
    context = fake_context()
    context.learn = False
    assert "Not saved" in run(RememberTool(), {"description": "d", "content": "c"}, context).output
    assert "Not saved" in run(SaveSkillTool(), {"name": "n", "description": "d", "code": "c"}, context).output
    assert not run(ForgetTool(), {"name": "n"}, context).ok
    assert "Not saved" in run(RememberWhereTool(), {"item": "keys"}, context).output


def test_recall_and_search_skills_use_their_fixed_limits(monkeypatch):
    from engine.memory import agent_skills

    seen = {}

    async def memories(query, top_k, min_similarity, user_id):
        seen["recall"] = top_k
        return []

    async def skills(query, user_id, top_k, min_similarity):
        seen["skills"] = top_k
        return []

    async def folders(*args, top_k, min_similarity):
        seen["folders"] = top_k
        return []
    monkeypatch.setattr(agent_skills, "search", folders)
    context = fake_context(long_term_memory=SimpleNamespace(search=memories), skills=SimpleNamespace(search=skills))
    assert run(RecallTool(), {"query": "language"}, context).output == "No relevant memories."
    assert run(SearchSkillsTool(), {"query": "pdf"}, context).output == "No relevant skills."
    assert seen == {"recall": 10, "skills": 5, "folders": 5}


def test_photo_memory_item_is_cut_to_its_limit_and_an_empty_one_is_refused():
    assert _clean("  the   car\nkeys " + "k" * 200, ITEM_CHARS) == ("the car keys " + "k" * 200)[:ITEM_CHARS]
    assert not run(RememberWhereTool(), {"item": "   "}, fake_context()).ok


def test_locate_me_for_a_network_user_gives_only_the_place():
    async def current(force, include_wifi):
        assert include_wifi is False
        return SimpleNamespace(short=lambda: "Milan, Italy", system_timezone="Europe/Rome")
    context = fake_context(location=SimpleNamespace(current=current))
    context.restricted = True
    assert run(LocateMeTool(), {}, context).output.startswith("Estimated position of the computer: Milan, Italy")


def test_chat_tools_with_messaging_off():
    context = fake_context(chat_links=None)
    assert not run(ListOpenChatsTool(), {}, context).ok
    assert not run(SendToChatTool(), {"chat": "Research", "message": "hi"}, context).ok


def test_a_day_with_a_daylight_saving_change_keeps_its_last_hour(services, monkeypatch):
    """25/10/2026 (Europe: summer time ends): "+1 day" from midnight +01:00 ended at 22:59:59 local, so an event at
    23:00 of that day was missing from its own day's list."""
    import time as clock

    monkeypatch.setenv("TZ", "Europe/London")
    clock.tzset()
    try:
        context = real_context(services)
        assert run(CalendarAddEventTool(), {"title": "Late", "start": "2026-10-25T23:00"}, context).ok
        assert "Late" in run(CalendarListEventsTool(), {"start": "2026-10-25", "end": "2026-10-25"}, context).output
        assert "Late" in run(CalendarListEventsTool(), {"start": "2026-10-19"}, context).output   # 7 days
    finally:
        monkeypatch.undo()
        clock.tzset()
