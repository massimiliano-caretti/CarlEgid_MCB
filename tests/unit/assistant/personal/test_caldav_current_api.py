"""The CalDAV sync calls caldav 3.x's current methods, not its deprecated aliases (CN-8 review, 2026-10-29).

caldav 3.x keeps principal(), calendars(), .name and save_event() only as aliases "removed in a future version";
the fake client below has ONLY the current names, so a return to an alias fails here.
"""

from __future__ import annotations

import warnings

from engine.assistant.personal.calendar_store import CARLEGID_UID, CalendarStore


class FakeCalendar:
    def __init__(self, display_name: str):
        self.display_name = display_name
        self.added: list[dict] = []

    def get_display_name(self) -> str:
        return self.display_name

    def add_event(self, **kwargs):
        self.added.append(kwargs)


def _install_fake(monkeypatch, calendars):
    import caldav

    class FakePrincipal:
        def get_calendars(self):
            return calendars

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def get_principal(self):
            return FakePrincipal()

    monkeypatch.setattr(caldav, "DAVClient", FakeClient)


def test_the_named_calendar_is_chosen_by_its_display_name(monkeypatch):
    work, home = FakeCalendar("Work"), FakeCalendar("Home")
    _install_fake(monkeypatch, [work, home])
    assert CalendarStore(None, {"url": "https://dav.example", "calendar_name": "Home"})._caldav_calendar() is home
    assert CalendarStore(None, {"url": "https://dav.example"})._caldav_calendar() is work      # no name: the first


def test_an_upload_goes_through_add_event(monkeypatch):
    calendar = FakeCalendar("Home")
    _install_fake(monkeypatch, [calendar])
    store = CalendarStore(None, {"url": "https://dav.example"})
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        store._push_to_caldav({"id": "e1", "title": "Dentist", "start_at": "2026-11-02T09:00", "end_at": "2026-11-02T10:00",
                               "location": "", "notes": ""})
    assert len(calendar.added) == 1
    assert calendar.added[0]["summary"] == "Dentist" and calendar.added[0]["uid"] == f"e1{CARLEGID_UID}"
