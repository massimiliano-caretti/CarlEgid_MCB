from datetime import datetime

from agenda.cli import format_events
from agenda.query import search
from agenda.store import EventStore


def test_search_by_date_and_text():
    store = EventStore()
    store.add("Riunione budget", datetime(2024, 5, 2, 9, 0))
    store.add("Dentista", datetime(2024, 6, 1, 15, 0), 30)
    found = search(store.all(), "from:2024-05-01 to:2024-05-31 text:riunione")
    assert [e.title for e in found] == ["Riunione budget"]


def test_format():
    store = EventStore()
    store.add("Dentista", datetime(2024, 6, 1, 15, 0), 30)
    assert format_events(store.all()) == "2024-06-01 15:00-15:30  Dentista"
