"""
CarlEgid's calendar and address book.

Calendar:
  - local store (SQLite), always available; for every event with a reminder
    a scheduler task is created that notifies the user in advance
  - .ics export (can be imported into Google Calendar, Outlook, Apple Calendar)
  - optional CalDAV synchronisation (Nextcloud, iCloud, Fastmail...): if configured,
    the events created are also sent to the remote calendar and reading includes its events

Contacts: name, email, phone, notes; used for example to write emails "to Marco".
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.assistant.scheduler.schedule_rules import parse_local_datetime
from engine.storage.database import Database

logger = logging.getLogger(__name__)

DEFAULT_EVENT_DURATION = timedelta(hours=1)
CALDAV_TIMEOUT_SECONDS = 15        # per HTTP request: a slow or unreachable server must not hang the caller


CARLEGID_UID = "@carlegid"


def merged(local: list[dict], remote: list[dict]) -> list[dict]:
    """The local events and the CalDAV ones, CarlEgid's own uploads once (their uid is "<local id>@carlegid"),
    in time order with the offsets compared as instants (review 2026-10-29: listed twice, sorted as strings)."""
    ids = {str(item["id"]) for item in local}
    remote = [item for item in remote if not (str(item["id"]).endswith(CARLEGID_UID)
                                              and str(item["id"])[len("caldav:"):-len(CARLEGID_UID)] in ids)]

    def when(item: dict) -> float:
        try:
            return parse_local_datetime(item["start_at"]).timestamp()
        except Exception:
            return float("inf")
    return sorted(local + remote, key=when)


class CalendarError(ValueError):
    """Invalid event data."""


class CalendarStore:
    def __init__(self, database: Database, caldav_config: dict | None = None):
        self._db = database
        self._caldav = caldav_config or {}

    # ------------------------------------------------------------------ #
    # Events
    # ------------------------------------------------------------------ #

    def add_event(self, user_id: str | None, title: str, start: str, end: str | None = None,
                  location: str = "", notes: str = "", sync_external: bool = True) -> dict[str, Any]:
        """sync_external=False for network users: the CalDAV calendar is the owner's."""
        start_at = parse_local_datetime(start)
        end_at = parse_local_datetime(end) if end else start_at + DEFAULT_EVENT_DURATION
        if end_at <= start_at:
            raise CalendarError(msg("The end of the event must be after its start"))
        event_id = new_id()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO calendar_events (id, user_id, title, start_at, end_at, location, notes, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (event_id, user_id, title.strip()[:200], start_at.isoformat(timespec="minutes"),
                 end_at.isoformat(timespec="minutes"), location[:200], notes[:2000], utc_now_iso()),
            )
        event = self.get_event(event_id)
        if sync_external:
            self._push_to_caldav(event)
        return event

    async def add_event_async(self, user_id: str | None, title: str, start: str, end: str | None = None,
                              location: str = "", notes: str = "", sync_external: bool = True) -> dict[str, Any]:
        """add_event for the event loop: the CalDAV upload (network) runs in a thread."""
        event = self.add_event(user_id, title, start, end, location, notes, sync_external=False)
        if sync_external:
            await asyncio.to_thread(self._push_to_caldav, event)
        return event

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM calendar_events WHERE id = ?", (event_id,))
        return dict(rows[0]) if rows else None

    def list_events(self, user_id: str | None, start: datetime, end: datetime,
                    include_remote: bool = False) -> list[dict[str, Any]]:
        """
        Events overlapping [start, end] (also those that start before and end after the range).
        include_remote: add the CalDAV events; only for the owner (the remote calendar is theirs), and a blocking
        network call: from the event loop use list_events_async.
        """
        rows = self._db.query(
            "SELECT * FROM calendar_events WHERE user_id IS ? ORDER BY start_at", (user_id,))
        local = [dict(r) for r in rows
                 if parse_local_datetime(r["start_at"]) <= end and parse_local_datetime(r["end_at"]) >= start]
        return merged(local, self._remote_events(start, end)) if include_remote else local

    async def list_events_async(self, user_id: str | None, start: datetime, end: datetime,
                                include_remote: bool = False) -> list[dict[str, Any]]:
        local = self.list_events(user_id, start, end)
        if include_remote:
            local = merged(local, await asyncio.to_thread(self._remote_events, start, end))
        return local

    def delete_event(self, event_id: str, user_id: str | None) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM calendar_events WHERE id = ? AND user_id IS ?", (event_id, user_id)).rowcount > 0

    def export_ics(self, user_id: str | None, target: Path) -> Path:
        from icalendar import Calendar, Event

        calendar = Calendar()
        calendar.add("prodid", "-//CarlEgid//Calendar//EN")
        calendar.add("version", "2.0")
        for row in self._db.query("SELECT * FROM calendar_events WHERE user_id IS ?", (user_id,)):
            event = Event()
            event.add("uid", f"{row['id']}@carlegid")
            event.add("summary", row["title"])
            # In UTC: every calendar reads it correctly (local names such as "BST" are not)
            event.add("dtstart", parse_local_datetime(row["start_at"]).astimezone(timezone.utc))
            event.add("dtend", parse_local_datetime(row["end_at"]).astimezone(timezone.utc))
            if row["location"]:
                event.add("location", row["location"])
            if row["notes"]:
                event.add("description", row["notes"])
            calendar.add_component(event)
        target.write_bytes(calendar.to_ical())
        return target

    # ------------------------------------------------------------------ #
    # CalDAV (optional)
    # ------------------------------------------------------------------ #

    @property
    def caldav_url(self) -> str:
        """The CalDAV server new events are uploaded to ("" = none: the calendar stays on this computer)."""
        return str(self._caldav.get("url") or "")

    def _caldav_calendar(self):
        if not self._caldav.get("url"):
            return None
        import caldav

        password = os.environ.get(self._caldav.get("password_env_var", "CARLEGID_CALDAV_PASSWORD"), "")
        client = caldav.DAVClient(url=self._caldav["url"], username=self._caldav.get("username", ""), password=password,
                                  timeout=CALDAV_TIMEOUT_SECONDS)
        # get_principal / get_calendars / get_display_name / add_event: principal(), calendars(), .name and
        # save_event() are deprecated aliases in caldav 3.x, "will be removed in a future version" (CN-8 2026-10-29:
        # https://caldav.readthedocs.io/ and caldav/collection.py of 3.3.1, the version requirements/engine.txt asks)
        calendars = client.get_principal().get_calendars()
        wanted = self._caldav.get("calendar_name")
        return next((c for c in calendars if not wanted or c.get_display_name() == wanted), None)

    def _push_to_caldav(self, event: dict) -> None:
        try:
            calendar = self._caldav_calendar()
            if calendar:
                calendar.add_event(dtstart=parse_local_datetime(event["start_at"]), dtend=parse_local_datetime(event["end_at"]),
                                    summary=event["title"], location=event["location"] or None, description=event["notes"] or None,
                                    uid=f"{event['id']}{CARLEGID_UID}")   # its own copy, recognised when read back
        except Exception as exc:
            logger.warning("CalDAV synchronisation failed: %s", exc)

    def _remote_events(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        try:
            calendar = self._caldav_calendar()
            if not calendar:
                return []
            events = []
            for item in calendar.search(start=start, end=end, event=True, expand=True):
                component = item.icalendar_component
                events.append({
                    "id": f"caldav:{component.get('uid')}", "title": str(component.get("summary", "")),
                    "start_at": component.decoded("dtstart").isoformat(), "end_at": component.decoded("dtend").isoformat()
                    if component.get("dtend") else "", "location": str(component.get("location", "")), "source": "caldav",
                })
            return events
        except Exception as exc:
            logger.warning("CalDAV read failed: %s", exc)
            return []

    # ------------------------------------------------------------------ #
    # Contacts
    # ------------------------------------------------------------------ #

    def add_contact(self, user_id: str | None, name: str, email: str = "", phone: str = "", notes: str = "") -> dict[str, Any]:
        if not name.strip():
            raise CalendarError(msg("The contact must have a name"))
        existing = self._db.query("SELECT id FROM contacts WHERE user_id IS ? AND lower(name) = lower(?)", (user_id, name.strip()))
        with self._db.transaction() as conn:
            if existing:
                conn.execute("UPDATE contacts SET email = COALESCE(NULLIF(?, ''), email), phone = COALESCE(NULLIF(?, ''), phone), "
                             "notes = COALESCE(NULLIF(?, ''), notes) WHERE id = ?", (email, phone, notes, existing[0]["id"]))
                contact_id = existing[0]["id"]
            else:
                contact_id = new_id()
                conn.execute("INSERT INTO contacts (id, user_id, name, email, phone, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (contact_id, user_id, name.strip(), email.strip(), phone.strip(), notes.strip(), utc_now_iso()))
        return dict(self._db.query("SELECT * FROM contacts WHERE id = ?", (contact_id,))[0])

    def find_contacts(self, user_id: str | None, query: str = "") -> list[dict[str, Any]]:
        pattern = f"%{query.strip()}%"
        rows = self._db.query(
            "SELECT * FROM contacts WHERE user_id IS ? AND (name LIKE ? OR email LIKE ? OR notes LIKE ?) ORDER BY name",
            (user_id, pattern, pattern, pattern))
        return [dict(r) for r in rows]

    def delete_contact(self, contact_id: str, user_id: str | None) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM contacts WHERE id = ? AND user_id IS ?", (contact_id, user_id)).rowcount > 0
