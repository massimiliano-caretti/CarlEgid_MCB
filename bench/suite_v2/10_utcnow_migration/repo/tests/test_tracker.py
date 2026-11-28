from datetime import timedelta

from tracker.export import from_json, to_json
from tracker.sessions import Tracker


def test_epoch_import_and_export():
    tracker = Tracker()
    tracker.import_epoch("carlegid", 1714557600, 1714561200)
    assert tracker.total("carlegid") == timedelta(hours=1)
    text = to_json(tracker)
    assert '"2024-05-01T10:00:00Z"' in text
    assert from_json(text).total("carlegid") == timedelta(hours=1)
