import inspect
import warnings
from datetime import datetime, timedelta, timezone

import pytest

import tracker.clock
import tracker.export
import tracker.sessions
from tracker.export import from_json, to_json
from tracker.sessions import Tracker

pytestmark = pytest.mark.filterwarnings("error::DeprecationWarning")


def test_clock_is_aware():
    value = tracker.clock.now()
    assert value.tzinfo is not None and value.utcoffset() == timedelta(0)
    assert abs((datetime.now(timezone.utc) - value).total_seconds()) < 5
    assert tracker.clock.from_epoch(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)


def test_sessions_are_aware():
    t = Tracker()
    session = t.start("p")
    assert session.started.tzinfo is not None
    assert t.stop().stopped.utcoffset() == timedelta(0)
    imported = t.import_epoch("q", 1714557600, 1714561200)
    assert imported.started == datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)


def test_running_duration_does_not_crash():
    t = Tracker()
    t.start("p", at=datetime.now(timezone.utc) - timedelta(minutes=5))
    assert timedelta(minutes=4) < t.total("p") < timedelta(minutes=6)


def test_old_and_new_json():
    old = '[{"project": "p", "started": "2024-05-01T10:00:00", "stopped": "2024-05-01T11:30:00"}]'
    new = '[{"project": "p", "started": "2024-05-01T10:00:00Z", "stopped": null}]'
    assert from_json(old).sessions[0].started == datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    assert from_json(new).sessions[0].started.tzinfo is not None


def test_no_deprecated_calls():
    for module in (tracker.clock, tracker.sessions, tracker.export):
        source = inspect.getsource(module)
        assert "utcnow(" not in source and "utcfromtimestamp(" not in source


def test_no_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        t = Tracker()
        t.start("p")
        t.stop()
        to_json(t)
