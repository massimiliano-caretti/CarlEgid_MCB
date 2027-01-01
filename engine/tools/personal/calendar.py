"""
Calendar and contacts tools.

  calendar_add_event     adds an appointment (with an optional reminder)
  calendar_list_events   lists the appointments in a range
  calendar_delete_event  deletes an appointment
  calendar_export        exports the calendar to .ics
  contacts_save          saves or updates a contact
  contacts_find          searches the address book
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlsplit

from engine.core.i18n import msg
from engine.core.awareness.time_awareness import compact_timestamp
from engine.assistant.personal.calendar_store import CalendarError
from engine.assistant.scheduler.schedule_rules import ScheduleError, parse_local_datetime
from engine.tools.framework.base import Tool, ToolContext, ToolResult, delivery_stem
from engine.tools.framework.receipts import calendar_event, scheduled_task
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import Scheduling


def _format_event(event: dict) -> str:
    start = parse_local_datetime(event["start_at"]) if event.get("start_at") else None
    when = compact_timestamp(start) if start else "?"
    place = f" @ {event['location']}" if event.get("location") else ""
    return f"- [{event['id']}] {when} {event['title']}{place}"


MAX_REMIND_MINUTES = 366 * 24 * 60           # a reminder at most a year before the appointment


class CalendarAddEventTool(Tool):
    name = "calendar_add_event"
    group = "calendar"
    # The store keeps the first 200 characters of title and location and 2000 of the notes; a date alone is 00:00
    description = (
        "Adds a calendar appointment (also to the owner's CalDAV if set), LOCAL time YYYY-MM-DDTHH:MM."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Title"},
            "start": {"type": "string", "description": "Start"},
            "end": {"type": "string", "description": "End (omitted: +1h)"},
            "location": {"type": "string", "description": "Place"},
            "notes": {"type": "string", "description": "Notes"},
            "remind_minutes_before": {"type": "integer", "minimum": 0, "maximum": MAX_REMIND_MINUTES,
                                      "description": "Reminder (0 = none)"},
        },
        "required": ["title", "start"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        """The owner's CalDAV server, when one is configured: the event (title, place, notes) is uploaded there."""
        if context.restricted:
            return ""                                  # network users' events stay local (sync_external=False)
        calendar = getattr(context.services, "calendar", None)
        url = str(getattr(calendar, "caldav_url", "") or "")
        return f"CalDAV {urlsplit(url).hostname or url}" if url else ""

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Scheduling = context.services
        minutes = arguments.get("remind_minutes_before")
        if minutes not in (None, "", 0):          # validated BEFORE the event exists (no event left without its reminder)
            try:
                if isinstance(minutes, bool) or float(minutes) != int(float(minutes)):
                    raise ValueError
                minutes = int(float(minutes))
            except (TypeError, ValueError, OverflowError):
                return ToolResult.failure("remind_minutes_before must be a whole number of minutes, e.g. 30")
            if not 0 <= minutes <= MAX_REMIND_MINUTES:
                return ToolResult.failure(f"remind_minutes_before must be between 0 and {MAX_REMIND_MINUTES} minutes")
        try:
            event = await services.calendar.add_event_async(
                context.user_id, str(arguments["title"]), str(arguments["start"]), arguments.get("end"),
                str(arguments.get("location") or ""), str(arguments.get("notes") or ""), sync_external=not context.restricted)
        except (CalendarError, ScheduleError, KeyError) as exc:
            return ToolResult.failure(str(exc))
        note, receipts = "", [calendar_event(event["id"])]        # both read back from their stores (SG-2)
        if minutes:
            remind_at = parse_local_datetime(event["start_at"]) - timedelta(minutes=minutes)
            if remind_at > datetime.now().astimezone():
                task = services.scheduler.tasks.create(
                    context.user_id, f"{event['title']} in {minutes} minutes", "reminder",
                    f"{event['title']} at {parse_local_datetime(event['start_at']):%H:%M}"
                    + (f" ({event['location']})" if event["location"] else ""),
                    "once", {"at": remind_at.strftime("%Y-%m-%dT%H:%M")},
                )
                note = f" Reminder {minutes} minutes before."
                receipts.append(scheduled_task(task["id"]))
        return ToolResult(f"Appointment added:\n{_format_event(event)}{note}", receipts=receipts)


class CalendarListEventsTool(Tool):
    name = "calendar_list_events"
    read_only = True
    group = "calendar"
    # A date-only end includes that whole day; no range: 7 days from today at 00:00
    description = "Lists appointments between local dates YYYY-MM-DD[THH:MM]."
    input_schema = {
        "type": "object",
        "properties": {
            "start": {"type": "string", "description": "From"},
            "end": {"type": "string", "description": "To"},
        },
        "required": [],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        now = datetime.now().astimezone()
        try:
            start = parse_local_datetime(arguments["start"]) if arguments.get("start") else now.replace(hour=0, minute=0)
            # Wall-clock arithmetic, then the offset of THAT moment: across a daylight saving change (25/10/2026) an
            # aware "+1 day" kept the old offset and left the last hour of the day out (an event at 23:00 vanished)
            end = (parse_local_datetime(arguments["end"]) if arguments.get("end")
                   else (start.replace(tzinfo=None) + timedelta(days=7)).astimezone())
            if arguments.get("end") and "T" not in str(arguments["end"]) and " " not in str(arguments["end"]).strip():
                end = parse_local_datetime(f"{str(arguments['end']).strip()}T23:59:59")   # date-only: the whole day
        except ScheduleError as exc:
            return ToolResult.failure(str(exc))
        # The CalDAV calendar is the owner's: network users only see their own local events
        services: Scheduling = context.services
        events = await services.calendar.list_events_async(context.user_id, start, end,
                                                                   include_remote=not context.restricted)
        if not events:
            return ToolResult(f"No appointments between {start:%d/%m} and {end:%d/%m}.")
        return ToolResult("\n".join(_format_event(e) for e in sorted(events, key=lambda e: e["start_at"])))


class CalendarDeleteEventTool(Tool):
    name = "calendar_delete_event"
    group = "calendar"
    # Events read from the CalDAV server (ids 'caldav:...') are not deleted: "not found"
    description = "Deletes an appointment."
    input_schema = {"type": "object", "properties": {"event_id": {"type": "string", "description": "Event id"}},
                    "required": ["event_id"]}
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Delete the appointment {event_id}", event_id=arguments.get("event_id"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Scheduling = context.services
        event_id = str(arguments.get("event_id", ""))
        deleted = services.calendar.delete_event(event_id, context.user_id)
        return ToolResult("Appointment deleted." if deleted else "Appointment not found.", ok=deleted,
                          receipts=[calendar_event(event_id, present=False)])


class CalendarExportTool(Tool):
    name = "calendar_export"
    group = "calendar"
    # A new file each time: an earlier export the user received stays as it is (delivery_stem)
    description = "Exports the user's local calendar (not CalDAV) to a new .ics file, e.g. for Google Calendar or Outlook."
    input_schema = {"type": "object", "properties": {}, "required": []}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        outputs = context.workspace / "outputs"
        stem = delivery_stem(context, outputs, "carlegid_calendar", [".ics"])     # an earlier export stays as it is
        services: Scheduling = context.services
        target = services.calendar.export_ics(context.user_id, outputs / f"{stem}.ics")
        return ToolResult(f"Calendar exported: {target}", files=[target])


class ContactsSaveTool(Tool):
    name = "contacts_save"
    group = "calendar"
    description = "Saves a contact (same name: updated)."
    # Under the schema-token ratchet (main: 97): the optional fields carry no type, as run() takes any value as text
    # (str()), so the schema refuses nothing the code accepts (TM-5); each one is still described (description lint)
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Name"},
            "email": {"description": "Email"},
            "phone": {"description": "Phone"},
            "notes": {"description": "Notes"},
        },
        "required": ["name"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            services: Scheduling = context.services
            contact = services.calendar.add_contact(context.user_id, str(arguments.get("name", "")),
                                                            str(arguments.get("email") or ""), str(arguments.get("phone") or ""),
                                                            str(arguments.get("notes") or ""))
        except CalendarError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Contact saved: {contact['name']} <{contact['email']}> {contact['phone']}")


class ContactsFindTool(Tool):
    name = "contacts_find"
    read_only = True
    group = "calendar"
    description = "Searches the address book by name, email or notes."
    input_schema = {"type": "object", "properties": {"query": {"type": "string", "description": "Text (omitted: all)"}},
                    "required": []}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: Scheduling = context.services
        contacts = services.calendar.find_contacts(context.user_id, str(arguments.get("query") or ""))
        if not contacts:
            return ToolResult("No contacts found.")
        return ToolResult("\n".join(f"- {c['name']} <{c['email']}> {c['phone']} {c['notes']}".rstrip() for c in contacts))
