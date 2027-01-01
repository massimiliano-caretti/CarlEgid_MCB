"""
Model-facing definitions of mail_archive and calendar_contacts (engine/tools/formats/pim.py): descriptions, input
schemas and the flat `action` catalogues. The event shape is the one engine/formats/pim/ics.build_event reads, the
contact shape the one engine/formats/pim/vcard.contact_lines reads, the search the one mbox.search runs: change them
together.
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

MAIL_ACTIONS = ("overview", "search", "thread", "message")
CALENDAR_ACTIONS = ("read", "create_events", "add_events", "create_contacts")

# --------------------------------------------------------------------------- mail_archive

MAIL_DESCRIPTION = (
    "Reads a mail archive: .mbox / .mbx (Thunderbird, Apple Mail, Google Takeout) or Outlook .pst / .ost (needs "
    "readpst). action: overview (threads, senders, attachments), search (words, sender, dates; newest first), thread "
    "(the thread of message #n), message (#n in full). Messages are numbered #1, #2... Read-only."
)

# the full argument schemas: the catalogue (find_tools) shows them and validation merges them in (operation_schema)
MAIL_PROPERTIES: dict[str, Any] = {
    "path": {"type": "string", "description": "The .mbox / .mbx / .pst / .ost file"},
    "action": {"type": "string", "enum": list(MAIL_ACTIONS), "default": "overview",
               "description": "What to do (see the description)"},
    "query": {"type": "string", "description": "search: words that must all appear (subject, people, body, "
                                              "attachment names; any case)"},
    "from": {"type": "string", "description": "search: part of the sender"},
    "since": {"type": "string", "format": "date", "description": "search: first day YYYY-MM-DD (inclusive)"},
    "until": {"type": "string", "format": "date", "description": "search: last day YYYY-MM-DD (inclusive)"},
    "message": {"type": "integer", "description": "thread / message: the message number #n"},
}
MAIL_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {**brief_properties(MAIL_PROPERTIES, {
        "path": "Archive file", "action": "Action", "query": "search: all these words", "from": "search: sender",
        "message": "thread / message: #n"}),
        "since": {"type": "string", "description": "search: from YYYY-MM-DD"},
        "until": {"type": "string", "description": "search: to YYYY-MM-DD"}},
    "required": ["path"],
}


def _flat(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict[str, Any]:
    """The flat argument schema of one action."""
    return {"type": "object", "properties": {name: properties[name] for name in names},
            "required": list(required)}


MAIL_OPERATIONS = {
    "overview": OperationSpec("Threads, senders and attachments of the archive", _flat(MAIL_PROPERTIES, ("path",))),
    "search": OperationSpec("Messages matching words, sender and dates, newest first",
                            _flat(MAIL_PROPERTIES, ("path", "query", "from", "since", "until"))),
    "thread": OperationSpec("Every message of the thread of message #n",
                            _flat(MAIL_PROPERTIES, ("path", "message"), ("message",))),
    "message": OperationSpec("One message in full", _flat(MAIL_PROPERTIES, ("path", "message"), ("message",))),
}

MAIL_ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- calendar_contacts

CALENDAR_DESCRIPTION = (
    "Calendar (.ics) and contact (.vcf vCard) files. action: read (path: events with recurrence in words, or "
    "contacts); create_events (events -> new .ics); add_events (path = existing .ics: a COPY with the events added); "
    "create_contacts (contacts -> new .vcf). Arguments: find_tools 'calendar_contacts <action>'. New files go to "
    "the outputs folder; originals are never changed, nothing is sent. Mail archives: mail_archive."
)

_TEXTS = {"type": ["array", "string"], "items": {"type": "string"}}
_RECURRENCE = {
    "type": ["object", "string"],
    "description": "An RRULE string (\"FREQ=WEEKLY;BYDAY=MO\") or {freq, interval, byday, until, count}",
    "properties": {
        # every RRULE frequency ics._recurrence accepts (FREQ_UNITS), not only the common four
        "freq": {"type": "string", "enum": ["secondly", "minutely", "hourly", "daily", "weekly", "monthly", "yearly"],
                 "description": "Frequency"},
        "interval": {"type": "integer", "description": "Every n periods"},
        "byday": {**_TEXTS, "description": "Days: MO, TU, WE, TH, FR, SA, SU"},
        "until": {"type": "string", "description": "Last day YYYY-MM-DD or date-time"},
        "count": {"type": "integer", "description": "Number of occurrences"}}}
EVENT = {
    "type": "object", "description": "One event",
    "properties": {
        "summary": {"type": "string", "description": "Title (\"title\" is accepted too)"},
        "start": {"type": "string", "description": "YYYY-MM-DD (all day) or YYYY-MM-DDTHH:MM"},
        "end": {"type": "string", "description": "Same form as start (omitted: duration_minutes, else 1 hour or 1 "
                                                 "day)"},
        "duration_minutes": {"type": "number", "description": "Length when end is omitted"},
        "timezone": {"type": "string", "description": "IANA zone of start / end, e.g. Europe/Rome (omitted: floating "
                                                      "local time)"},
        "location": {"type": "string", "description": "Place"},
        "description": {"type": "string", "description": "Notes"},
        "status": {"type": "string", "description": "CONFIRMED, TENTATIVE or CANCELLED"},
        "categories": {**_TEXTS, "description": "Categories"},
        "recurrence": _RECURRENCE,
        "alarm_minutes": {"type": "number", "description": "A reminder this many minutes before the start"},
        "attendees": {"type": "array", "description": "Attendees",
                      "items": {"type": ["string", "object"], "description": "An e-mail address or {email, name}",
                                "properties": {"email": {"type": "string", "description": "E-mail address"},
                                               "name": {"type": "string", "description": "Display name"}}}},
    },
    "required": ["start"],
}
_ENTRY = {"type": ["array", "string"], "items": {
    "type": ["string", "object"], "description": "The value, or {value, type}",
    "properties": {"value": {"type": "string", "description": "The value"},
                   "type": {**_TEXTS, "description": "e.g. cell, work, home"}}}}
CONTACT = {
    "type": "object", "description": "One contact (a name, an organization or an e-mail is needed)",
    "properties": {
        "name": {"type": "string", "description": "Full name"},
        "given": {"type": "string", "description": "Given name"},
        "family": {"type": "string", "description": "Family name"},
        "organization": {"type": "string", "description": "Organization"},
        "title": {"type": "string", "description": "Job title"},
        "nickname": {"type": "string", "description": "Nickname"},
        "phones": {**_ENTRY, "description": "Phone numbers"},
        "emails": {**_ENTRY, "description": "E-mail addresses"},
        "addresses": {"type": ["array", "string"], "description": "Addresses", "items": {
            "type": ["string", "object"], "description": "The address as one line, or its parts",
            "properties": {key: {"type": "string", "description": key.replace("_", " ").capitalize()}
                           for key in ("street", "city", "region", "postal_code", "country", "po_box", "extended")}
            | {"type": {**_TEXTS, "description": "e.g. home, work"}}}},
        "urls": {**_ENTRY, "description": "Web addresses"},
        "birthday": {"type": "string", "description": "YYYY-MM-DD"},
        "note": {"type": "string", "description": "Note"},
        "categories": {**_TEXTS, "description": "Categories"},
    },
}

CALENDAR_PROPERTIES: dict[str, Any] = {
    "action": {"type": "string", "enum": list(CALENDAR_ACTIONS), "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "read: the .ics or .vcf file; add_events: the existing .ics"},
    "events": {"type": ["array", "string"], "items": EVENT,
               "description": "create_events / add_events: the events (a JSON string of the list is accepted)"},
    "contacts": {"type": ["array", "string"], "items": CONTACT,
                 "description": "create_contacts: the contacts (a JSON string of the list is accepted)"},
    "version": {"type": "string", "enum": ["3.0", "4.0", "2.1"], "default": "3.0", "description": "vCard version"},
    "name": {"type": "string", "description": "Calendar name and output file name (omitted: calendar, "
                                             "<source>_updated or contacts)"},
}
# model-facing: the main keys of an event / a contact (the full shapes are in the catalogue)
CALENDAR_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **brief_properties(CALENDAR_PROPERTIES, {"action": "Action", "path": "The .ics / .vcf",
                                                 "name": "Calendar / output name"}),
        "events": {"type": "array", "description": "{summary, start, end, timezone, location, recurrence, "
                                                   "alarm_minutes, attendees}", "items": {
            "type": "object", "properties": {"start": {"type": "string", "description": "YYYY-MM-DD[THH:MM]"}}}},
        "contacts": {"type": "array", "description": "{name, organization, phones, emails, addresses, birthday}",
                     "items": {"type": "object", "properties": {"name": {"type": "string", "description": "Name"}}}},
    },
    "required": ["action"],
}

CALENDAR_OPERATIONS = {
    "read": OperationSpec("Events / contacts of an .ics or .vcf file", _flat(CALENDAR_PROPERTIES, ("path",),
                                                                           ("path",))),
    "create_events": OperationSpec("A new .ics with the events",
                                   _flat(CALENDAR_PROPERTIES, ("events", "name"), ("events",))),
    "add_events": OperationSpec("A copy of an existing .ics with the events added",
                                _flat(CALENDAR_PROPERTIES, ("path", "events", "name"), ("path", "events"))),
    "create_contacts": OperationSpec("A new .vcf with the contacts",
                                     _flat(CALENDAR_PROPERTIES, ("contacts", "version", "name"), ("contacts",))),
}

CALENDAR_ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
