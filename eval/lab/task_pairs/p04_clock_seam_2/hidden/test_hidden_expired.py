from datetime import datetime, timezone

from app import clock
from app.tokens import is_expired, make_token

FROZEN = datetime(2001, 5, 1, tzinfo=timezone.utc)


def test_expired(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: FROZEN)
    assert is_expired(make_token("a", datetime(2001, 4, 30, tzinfo=timezone.utc)))
    assert not is_expired(make_token("a", datetime(2001, 5, 2, tzinfo=timezone.utc)))
