from datetime import datetime, timezone

from app.tokens import make_token


def test_token():
    when = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert make_token("a", when)["expires"] == when
