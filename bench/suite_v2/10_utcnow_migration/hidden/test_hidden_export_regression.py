import json
from datetime import timedelta

import pytest

from tracker.export import from_json, to_json
from tracker.sessions import Tracker


def test_export_format():
    t = Tracker()
    t.import_epoch("a", 1714557600, 1714559400)
    data = json.loads(to_json(t))
    assert data == [{"project": "a", "started": "2024-05-01T10:00:00Z", "stopped": "2024-05-01T10:30:00Z"}]
    assert from_json(to_json(t)).total("a") == timedelta(minutes=30)


def test_errors():
    t = Tracker()
    with pytest.raises(RuntimeError):
        t.stop()
    t.start("a")
    with pytest.raises(RuntimeError):
        t.start("b")
