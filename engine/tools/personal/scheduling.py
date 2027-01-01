"""
Scheduling tools: reminders and recurring tasks for the agent.

  - schedule_task           creates a reminder or a scheduled task
  - list_scheduled_tasks    lists the user's scheduled tasks
  - cancel_scheduled_task   deletes a task
"""

from __future__ import annotations

from engine.assistant.scheduler import callbacks
from engine.assistant.scheduler.event_triggers import MIN_CHECK_MINUTES, MODEL_EVENT_KINDS, OWNER_ONLY_EVENTS
from engine.assistant.scheduler.schedule_rules import MIN_INTERVAL_MINUTES, SCHEDULE_TYPES, ScheduleError
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import scheduled_task
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import Scheduling

# The keys of `schedule` per schedule_type: an operation catalogue keyed by schedule_type (operations.py), so the
# model-facing `schedule` stays one short object and validation checks the keys of the type chosen (find_tools shows
# them on demand). schedule_rules.validate_schedule / event_triggers.validate_event check them again: unknown keys
# are dropped there, weekdays outside 0-6 ignored, a check_minutes below MIN_CHECK_MINUTES raised.
AT = {"type": "string", "description": "Local date and time YYYY-MM-DDTHH:MM, in the future"}
TIME = {"type": "string", "description": "Local time of day HH:MM"}
SCHEDULE_OPERATIONS = {
    "once": OperationSpec("Once, at a local date and time", args={
        "type": "object", "properties": {"at": AT}, "required": ["at"]}),
    "interval": OperationSpec("Every N minutes", args={"type": "object", "properties": {
        "every_minutes": {"type": "integer", "minimum": MIN_INTERVAL_MINUTES,
                          "description": f"Minutes between runs (at least {MIN_INTERVAL_MINUTES})"}},
        "required": ["every_minutes"]}),
    "daily": OperationSpec("Every day at a local time", args={
        "type": "object", "properties": {"time": TIME}, "required": ["time"]}),
    "weekly": OperationSpec("On some days of the week at a local time", args={"type": "object", "properties": {
        "time": TIME,
        "weekdays": {"type": "array", "items": {"type": "integer"},
                     "description": "Days, 0 = Monday ... 6 = Sunday (values outside 0-6 are ignored; at least one "
                                    "valid day)"}},
        "required": ["time", "weekdays"]}),
    "event": OperationSpec("When something happens (checked every few minutes)", args={"type": "object", "properties": {
        "event": {"type": "string", "enum": list(MODEL_EVENT_KINDS),
                  "description": "webpage = the page changes (and contains 'contains'); folder = a file matching "
                                 "'pattern' appears or changes in 'path'; email = an email arrives (filters 'from', "
                                 "'subject'); feed = a new item in an RSS/Atom feed. folder and email: owner only"},
        "url": {"type": "string", "description": "webpage / feed: http(s) address"},
        "contains": {"type": "string", "description": "webpage / feed: only when this text is present (optional)"},
        "path": {"type": "string", "description": "folder: an existing folder of this computer, e.g. '~/Downloads'"},
        "pattern": {"type": "string", "description": "Glob of the names to watch in 'path', e.g. '*.pdf'; when "
                                                     "omitted: every file"},
        "from": {"type": "string", "description": "email: text of the sender (optional)"},
        "subject": {"type": "string", "description": "email: text of the subject (optional)"},
        "check_minutes": {"type": "integer",
                          "description": f"Minutes between two checks; when omitted: 5 (folder), 10 (email), 30 "
                                         f"(webpage, feed); a value below {MIN_CHECK_MINUTES} is raised to "
                                         f"{MIN_CHECK_MINUTES}"}},
        "required": ["event"]}),
}


def schedule_property(event: bool) -> dict:
    """The model-facing `schedule` object: its keys per schedule_type are in SCHEDULE_OPERATIONS."""
    return {"type": "object", "description": (
        f"LOCAL time: once {{at: 'YYYY-MM-DDTHH:MM'}} | interval {{every_minutes: >= {MIN_INTERVAL_MINUTES}}} | "
        "daily {time: 'HH:MM'} | weekly {time, weekdays: [0=Mon..6]}"
        + (" | event {event: webpage|feed (url, contains), folder (path, pattern), email (from, subject)}"
           if event else ""))}


class ScheduleTaskTool(Tool):
    name = "schedule_task"
    group = "scheduler"
    # A folder event's schedule.path is the folder watched (event_triggers.py): the permission checks see it like a
    # read, resolved as the scheduler resolves it (from the engine's folder) (engine/tools/framework/call_paths.py)
    path_objects = ("schedule",)
    paths_from_process_cwd = True
    operations = SCHEDULE_OPERATIONS
    operation_key = "schedule_type"
    operation_args = "schedule"
    description = (
        "Schedules a REMINDER (the user gets a notification with the prompt), a TASK you run unattended at that time "
        "(agent_task, e.g. 'summarise the emails') or a CALLBACK (the person asked you to write to them again in THIS "
        "chat, e.g. 'call me back in ten minutes'; owner's chat only, once, at most 24 h ahead, replaces the pending "
        "one). Only this tool makes a later message happen: never promise one without calling it. Runs at a time or "
        "on an event. Convert 'tomorrow', 'in 2 hours' into absolute LOCAL times. Appointments: calendar_add_event."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short title"},
            "kind": {"type": "string", "enum": ["reminder", "agent_task", "callback"], "description": "What runs"},
            "prompt": {"type": "string", "description": "Reminder text, task, or what the callback is about"},
            "schedule_type": {"type": "string", "enum": list(SCHEDULE_TYPES), "description": "When it runs"},
            "schedule": schedule_property(event=True),
        },
        "required": ["title", "kind", "prompt", "schedule_type", "schedule"],
    }
    annotations = ToolAnnotations(idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            schedule = arguments.get("schedule") or {}
            if not isinstance(schedule, dict):
                return ToolResult.failure("schedule must be an object, e.g. {'time': '08:30'} (see the description)")
            if context.restricted and schedule.get("event") in OWNER_ONLY_EVENTS:
                return ToolResult.failure("this kind of event (folders, email) is available only to the owner")
            kind, schedule_type = str(arguments.get("kind", "")), str(arguments.get("schedule_type", ""))
            conversation_id = None
            if kind == callbacks.CALLBACK:
                problem = callbacks.check(context, schedule_type, schedule)
                if problem:
                    return ToolResult.failure(problem)
                conversation_id = context.conversation_id
                callbacks.replace_pending(context.services, context.user_id, conversation_id)
            services: Scheduling = context.services
            task = services.scheduler.tasks.create(
                context.user_id, str(arguments.get("title", "")), kind,
                str(arguments.get("prompt", "")), schedule_type, schedule, conversation_id=conversation_id,
            )
        except (ScheduleError, ValueError, KeyError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Scheduled '{task['title']}' ({task['kind']}): {task['description']}. "
                          f"Next run: {task['next_run_at']} (UTC). Id: {task['id']}", receipts=[scheduled_task(task["id"])])


class ListScheduledTasksTool(Tool):
    name = "list_scheduled_tasks"
    read_only = True
    group = "scheduler"
    description = "Lists the user's reminders and scheduled tasks (id, next run)."
    input_schema = {"type": "object", "properties": {}, "required": []}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Scheduling = context.services
        tasks = services.scheduler.tasks.list(context.user_id)
        if not tasks:
            return ToolResult("No scheduled tasks.")
        return ToolResult("\n".join(
            f"- [{t['id']}] {t['title']} ({t['kind']}, {t['description']}) next: {t['next_run_at'] or 'none'}"
            f"{'' if t['enabled'] else ' [disabled]'}" for t in tasks
        ))


class CancelScheduledTaskTool(Tool):
    name = "cancel_scheduled_task"
    group = "scheduler"
    description = "Deletes a scheduled task or reminder."
    input_schema = {"type": "object", "properties": {"task_id": {"type": "string", "description": "Task id"}},
        "required": ["task_id"]}
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Scheduling = context.services
        task_id = str(arguments.get("task_id", ""))
        deleted = services.scheduler.tasks.delete(task_id, context.user_id)
        return ToolResult("Task deleted." if deleted else "Task not found.", ok=deleted,
                          receipts=[scheduled_task(task_id, present=False)])
