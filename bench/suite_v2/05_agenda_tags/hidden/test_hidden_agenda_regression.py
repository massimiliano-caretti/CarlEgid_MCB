from datetime import datetime

import pytest

from agenda.cli import format_events
from agenda.query import search
from agenda.store import EventStore


def test_queries_unchanged():
    store = EventStore()
    store.add("A", datetime(2024, 5, 31, 23, 30), 60)
    store.add("B", datetime(2024, 6, 2, 8, 0))
    assert [e.title for e in search(store.all(), "from:2024-06-01")] == ["A", "B"]
    assert [e.title for e in search(store.all(), "to:2024-05-31")] == ["A"]
    with pytest.raises(ValueError):
        search(store.all(), "where:home")
    with pytest.raises(ValueError):
        search(store.all(), "text")


def test_store_basics():
    store = EventStore()
    with pytest.raises(ValueError):
        store.add("  ", datetime(2024, 1, 1))
    event = store.add("X", datetime(2024, 1, 1), 15)
    store.remove(event.id)
    assert store.all() == []
    assert format_events([]) == "(nessun evento)"
