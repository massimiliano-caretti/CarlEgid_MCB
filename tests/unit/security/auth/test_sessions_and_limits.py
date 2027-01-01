"""
SEC-5: a session ends after 14 days unused and in any case 30 days after its sign-in; the failed sign-ins are kept in
<data>/auth/failed_logins.json (mode 600, wall-clock times), so a restart of the engine does not reset the limit.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from tests.unit.security.auth.test_multiuser import LAN, LOCAL, app, client_from, register  # noqa: F401


def _age(services, token, **days):
    from engine.security.auth.user_store import _token_hash

    moment = (datetime.now(timezone.utc) - timedelta(**days)).isoformat()
    with services.database.transaction() as conn:
        conn.execute("UPDATE sessions SET created_at = ?, last_seen = ? WHERE token_hash = ?",
                     (moment, datetime.now(timezone.utc).isoformat(), _token_hash(token)))


def test_sessions_end_when_unused_or_too_old(app):  # noqa: F811
    users = app.state.services.users
    user = users.register("marta", "segreta123-test-passphrase")
    recent = users.create_session(user["id"])
    old = users.create_session(user["id"])
    assert users.user_for_token(recent) and users.user_for_token(old)
    _age(app.state.services, old, days=31)                       # used today, but signed in 31 days ago
    assert users.user_for_token(old) is None and users.user_for_token(recent)
    from engine.security.auth.user_store import _token_hash
    with app.state.services.database.transaction() as conn:
        conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?",
                     ((datetime.now(timezone.utc) - timedelta(days=15)).isoformat(), _token_hash(recent)))
    assert users.user_for_token(recent) is None                  # unused for 15 days


def test_the_limit_survives_a_restart(isolated_settings):
    from engine.main import create_app

    first = create_app()
    with TestClient(first, client=LOCAL) as local:
        register(local, "mario")
        lan = TestClient(first, client=LAN)
        codes = [lan.post("/api/auth/login", json={"username": "mario", "password": "wrong"}).status_code
                 for _ in range(8)]
        assert codes == [401] * 8
        saved = first.state.services.settings.paths.data_dir / "auth" / "failed_logins.json"
        assert saved.is_file() and oct(saved.stat().st_mode & 0o777) == "0o600"
    second = create_app()                                          # the engine restarted
    with TestClient(second, client=LAN) as lan:
        assert lan.post("/api/auth/login", json={"username": "mario", "password": "segreta123-test-passphrase"}).status_code == 429
