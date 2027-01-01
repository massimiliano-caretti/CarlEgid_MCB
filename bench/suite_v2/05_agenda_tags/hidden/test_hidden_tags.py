from datetime import datetime

from agenda.cli import format_events
from agenda.models import Event
from agenda.query import search
from agenda.store import EventStore


def _store():
    store = EventStore()
    store.add("Riunione", datetime(2024, 5, 2, 9, 0), tags=["Lavoro", " urgente "])
    store.add("Palestra", datetime(2024, 5, 2, 18, 0), tags=("sport",))
    store.add("Report", datetime(2024, 5, 3, 10, 0), tags={"lavoro"})
    store.add("Cena", datetime(2024, 5, 3, 20, 0))
    return store


def test_tags_normalised():
    events = _store().all()
    assert events[0].tags == frozenset({"lavoro", "urgente"})
    assert isinstance(events[0].tags, frozenset)
    assert events[3].tags == frozenset()


def test_default_tags():
    assert Event(1, "x", datetime(2024, 1, 1)).tags == frozenset()


def test_tag_filter():
    events = _store().all()
    assert [e.title for e in search(events, "tag:lavoro")] == ["Riunione", "Report"]
    assert [e.title for e in search(events, "tag:LAVORO tag:urgente")] == ["Riunione"]
    assert [e.title for e in search(events, "tag:lavoro from:2024-05-03")] == ["Report"]
    assert search(events, "tag:nessuno") == []


def test_format_with_tags():
    text = format_events(_store().all()).splitlines()
    assert text[0] == "2024-05-02 09:00-10:00  Riunione [lavoro, urgente]"
    assert text[3] == "2024-05-03 20:00-21:00  Cena"
