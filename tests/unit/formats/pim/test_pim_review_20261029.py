"""Regression tests of the calendar and contact defects found by the review of 2026-10-29."""

from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("icalendar")

from engine.formats.pim import ics, vcard  # noqa: E402


def _calendar(lines: str) -> bytes:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:x\r\n" + lines
            + "END:VEVENT\r\nEND:VCALENDAR\r\n").encode()


def test_written_until_matches_a_zoned_start():
    pytest.importorskip("dateutil")
    data = ics.write_calendar([{"summary": "x", "start": "2026-10-12T09:30", "timezone": "Europe/Rome",
                                "recurrence": {"freq": "weekly", "byday": ["MO"], "until": "2026-12-31"}}])
    assert b"UNTIL=20261231T225959Z" in data
    items, _ = ics.parse_calendar(data)
    after = datetime(2026, 10, 1, tzinfo=ZoneInfo("Europe/Rome"))
    assert ics.next_occurrences(items[0], after=after)[0] == "2026-10-12 09:30 Europe/Rome"


def test_read_date_until_next_to_a_zoned_start_still_previews():
    pytest.importorskip("dateutil")
    items, _ = ics.parse_calendar(_calendar("DTSTART;TZID=Europe/Rome:20261012T093000\r\n"
                                            "RRULE:FREQ=WEEKLY;UNTIL=20261231;BYDAY=MO\r\n"))
    after = datetime(2026, 10, 1, tzinfo=ZoneInfo("Europe/Rome"))
    assert len(ics.next_occurrences(items[0], after=after)) == 5


@pytest.mark.parametrize("rule", ["FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30", "FREQ=HOURLY;BYMONTHDAY=31;BYMONTH=4",
                                  "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30"])
def test_previews_that_cannot_be_bounded_are_skipped(rule):
    items, _ = ics.parse_calendar(_calendar(f"DTSTART:20260101T000000\r\nRRULE:{rule}\r\n"))
    started = time.monotonic()
    assert ics.next_occurrences(items[0]) == []
    assert time.monotonic() - started < 1


def test_unknown_time_zone_is_said():
    items, _ = ics.parse_calendar(_calendar("DTSTART;TZID=Foo/Bar:20261012T093000\r\n"))
    assert "Foo/Bar" in ics.describe_item(items[0], with_next=False)


def test_vcard_type_cannot_inject_a_property():
    phone = {"value": "123", "type": "work:999\r\nEMAIL:evil@x.com\r\nX-A"}
    out = vcard.write_vcards([{"name": "A B", "phones": [phone]}])
    names = [p.name for p in vcard.parse_vcards(out)[0].properties]
    assert "EMAIL" not in names and "X-A" not in names
    assert [p.value for p in vcard.parse_vcards(out)[0].properties if p.name == "TEL"] == ["123"]


def test_vcard_21_bare_quoted_printable_and_soft_breaks():
    cards = vcard.parse_vcards("BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8;QUOTED-PRINTABLE:Rossi;Caff=C3=A8\r\n"
                               "NOTE;QUOTED-PRINTABLE:Hello=\r\n world\r\nEND:VCARD\r\n")
    values = {p.name: p.value for p in cards[0].properties}
    assert values["N"] == "Rossi;Caffè" and values["NOTE"] == "Hello world"
