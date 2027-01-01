"""
Receipts (SG-2) on real tools with the isolated services (temporary folders and database, no network, no model):
each tool declares what it did, the loop's check (engine/agents/loop/receipt_check.py) finds it there; the same
receipt after the effect was undone behind the tool's back turns the result into a failure with the evidence.
"""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.agents.loop import receipt_check
from engine.tools.framework.base import ToolContext
from engine.tools.framework.receipts import CALENDAR_EVENT, FILE_WRITTEN, GIT_COMMITTED, MESSAGE_SENT, SCHEDULED_TASK


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def chat(services, tmp_path):
    from engine.assistant.scheduler.task_store import TaskStore

    if getattr(services, "scheduler", None) is None:
        services.scheduler = SimpleNamespace(tasks=TaskStore(services.database))

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()["id"]
    project = tmp_path / "project"
    project.mkdir()
    context = ToolContext(conversation_id=conversation, model_name="m", services=services, emit=emit,
                          project_root=project)
    return SimpleNamespace(context=context, project=project, services=services)


def checked(chat, tool, result):
    """The loop's check of one call of `tool` (a loop with only what receipt_check reads)."""
    loop = SimpleNamespace(_tools={tool.name: tool}, _hidden_tools={}, _ctx=chat.context,
                           _services=chat.services, _trace=SimpleNamespace(event=lambda *a, **k: None))
    run(receipt_check.after_call(loop, {"id": "c", "name": tool.name, "arguments": {}}, result))
    return result


def test_edit_file_declares_its_new_text_and_a_reverted_edit_fails(chat):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    source = chat.project / "app.py"
    source.write_text("def answer():\n    return 1\n")
    assert run(ReadFileTool().run({"path": "app.py"}, chat.context)).ok
    tool = EditFileTool()
    arguments = {"path": "app.py", "old_text": "return 1", "new_text": "return 42"}
    result = run(tool.run(arguments, chat.context))
    assert result.ok and [item.kind for item in result.receipts] == [FILE_WRITTEN]
    assert checked(chat, tool, result).ok
    again = run(tool.run({"path": "app.py", "old_text": "return 42", "new_text": "return 43"}, chat.context))
    source.write_text("def answer():\n    return 1\n")      # undone by something else before the check
    assert not checked(chat, tool, again).ok and "does not hold the new text ('return 43')" in again.output


def test_an_appointment_and_its_reminder_are_read_back_from_their_stores(chat):
    from engine.tools.personal.calendar import CalendarAddEventTool, CalendarDeleteEventTool

    start = (datetime.now() + timedelta(days=2)).replace(hour=10, minute=0).strftime("%Y-%m-%dT%H:%M")
    tool = CalendarAddEventTool()
    result = run(tool.run({"title": "Dentist", "start": start, "remind_minutes_before": 30}, chat.context))
    assert result.ok and [item.kind for item in result.receipts] == [CALENDAR_EVENT, SCHEDULED_TASK]
    assert checked(chat, tool, result).ok and "Not verified" not in result.output
    event_id = result.receipts[0].target
    second = run(tool.run({"title": "Dentist again", "start": start}, chat.context))
    chat.services.calendar.delete_event(second.receipts[0].target, None)    # gone before the check
    assert not checked(chat, tool, second).ok and "no appointment" in second.output
    deleted = run(CalendarDeleteEventTool().run({"event_id": event_id}, chat.context))
    assert checked(chat, CalendarDeleteEventTool(), deleted).ok


def test_a_scheduled_and_a_cancelled_task(chat):
    from engine.tools.personal.scheduling import CancelScheduledTaskTool, ScheduleTaskTool

    tool = ScheduleTaskTool()
    result = run(tool.run({"title": "Water", "kind": "reminder", "prompt": "drink", "schedule_type": "interval",
                           "schedule": {"every_minutes": 60}}, chat.context))
    assert result.ok and checked(chat, tool, result).ok
    task_id = result.receipts[0].target
    cancelled = run(CancelScheduledTaskTool().run({"task_id": task_id}, chat.context))
    assert cancelled.ok and checked(chat, CancelScheduledTaskTool(), cancelled).ok


def test_an_email_with_a_refused_recipient_is_not_sent(chat, monkeypatch):
    from engine.tools.personal import email as email_tools

    class Server:
        def send_message(self, message):
            return {"b@example.org": (550, b"5.1.1 user unknown")}

    monkeypatch.setattr(email_tools, "mail_login", lambda settings, secrets_dir=None: SimpleNamespace(smtp=lambda s: None))
    monkeypatch.setattr(email_tools, "smtp_connection", lambda settings, login: contextlib.nullcontext(Server()))
    tool = email_tools.SendEmailTool()
    result = run(tool.run({"to": ["a@example.org", "b@example.org"], "subject": "Hi", "body": "Hello"}, chat.context))
    assert result.ok and result.receipts[0].kind == MESSAGE_SENT          # the tool's own words: "Email sent to ..."
    assert not checked(chat, tool, result).ok
    assert "refused 1 recipient(s) (b@example.org: (550, b'5.1.1 user unknown'))" in result.output


def test_a_commit_names_the_head_it_made(chat):
    from engine.tools.git.git.git_commit import GitCommitTool

    repo = chat.project
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.org"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "a.txt").write_text("one\n")
    tool = GitCommitTool()
    result = run(tool.run({"message": "first", "add_all": True}, chat.context))
    assert result.ok and result.receipts[0].kind == GIT_COMMITTED
    assert checked(chat, tool, result).ok
