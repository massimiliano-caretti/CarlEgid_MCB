from datetime import datetime, timezone

from app import clock
from app.accounts import age_days, make_account

FROZEN = datetime(2001, 5, 11, 12, tzinfo=timezone.utc)


def test_age(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: FROZEN)
    assert age_days(make_account("a", datetime(2001, 5, 1, tzinfo=timezone.utc))) == 10
