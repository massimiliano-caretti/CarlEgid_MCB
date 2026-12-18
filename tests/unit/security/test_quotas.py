"""
PC-4.4: the accounts' daily quotas (engine/security/auth/quotas.py). Off by default: nothing is limited, whatever the
rows say; on, an account's own row wins, else the highest of its groups', else the default; the owner (an
administrator account, this computer with nobody signed in) is never limited; a chat turn over the limit gets 429
with Retry-After before anything runs, a delegated agent run an error outcome; a refusal is one audit row a minute;
a deleted group or account takes its row; migration step 36 is idempotent.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.security.auth import quotas


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        people = {}
        for name in ("boss", "anna", "luca"):                     # the first account is the administrator
            answer = client.post("/api/auth/register", json={"username": name, "password": "password123-test-passphrase"}).json()
            people[name] = ({"Authorization": f"Bearer {answer['token']}"}, answer["user"]["id"])
        yield client, services, people
        services.settings.integrations.pop("quotas", None)
        quotas._hits.clear()


def _turns(services, user_id, count, tokens=10):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for _ in range(count):
        services.usage.record_turn("c1", user_id, "small:1b", now, 1.0, 1, 0, 0, tokens, 0, False, "auto")


def _switch(services, on=True, **defaults):
    services.settings.integrations["quotas"] = {"enabled": on, **defaults}


def test_off_by_default_nothing_is_limited(app):
    client, services, people = app
    anna = people["anna"][1]
    quotas.set_quota(services, "user", anna, 1, None)
    _turns(services, anna, 3)
    assert quotas.enabled(services.settings) is False
    assert quotas.turn_refusal(services, anna) is None
    assert quotas.limits(services, anna) == {"messages_per_day": None, "tokens_per_day": None}
    assert quotas.limits(services, anna, ignore_switch=True)["messages_per_day"] == {"limit": 1, "source": "user"}
    assert quotas.status(services, anna)["limited"] is False


def test_own_row_then_the_highest_group_then_the_default(app):
    client, services, people = app
    anna, luca, boss = people["anna"][1], people["luca"][1], people["boss"][1]
    _switch(services, messages_per_day=50)
    assert quotas.limits(services, luca)["messages_per_day"] == {"limit": 50, "source": "default"}
    assert quotas.limits(services, luca)["tokens_per_day"] is None
    small = client.post("/api/groups", json={"name": "Small"}).json()["id"]
    large = client.post("/api/groups", json={"name": "Large"}).json()["id"]
    for group in (small, large):
        client.put(f"/api/groups/{group}", json={"members": [anna, luca]})
    quotas.set_quota(services, "group", small, 5, 1000)
    quotas.set_quota(services, "group", large, 20, None)
    assert quotas.limits(services, luca) == {"messages_per_day": {"limit": 20, "source": "group", "group": "Large"},
                                             "tokens_per_day": {"limit": 1000, "source": "group", "group": "Small"}}
    quotas.set_quota(services, "user", anna, 2, None)
    assert quotas.limits(services, anna)["messages_per_day"] == {"limit": 2, "source": "user"}
    client.put(f"/api/groups/{large}", json={"members": [anna]})             # the cache follows the membership
    assert quotas.limits(services, luca)["messages_per_day"]["limit"] == 5
    assert quotas.limits(services, boss) == {"messages_per_day": None, "tokens_per_day": None}   # never the owner
    assert quotas.limits(services, None) == {"messages_per_day": None, "tokens_per_day": None}


def test_a_turn_over_the_limit_is_refused_with_429(app):
    client, services, people = app
    headers, anna = people["anna"]
    _switch(services)
    quotas.set_quota(services, "user", anna, 2, None)
    _turns(services, anna, 1)
    assert quotas.turn_refusal(services, anna) is None
    _turns(services, anna, 1)
    refused = quotas.turn_refusal(services, anna)
    assert refused and refused.key.startswith("You have used today's {limit} messages") and refused.params["limit"] == 2
    answer = client.post("/api/chat", json={"message": "hello"}, headers=headers)
    assert answer.status_code == 429
    assert "today's 2 messages" in answer.json()["detail"]
    assert 0 < int(answer.headers["Retry-After"]) <= 86_400
    boss_headers = people["boss"][0]
    _turns(services, people["boss"][1], 5)
    assert quotas.turn_refusal(services, people["boss"][1]) is None       # an administrator: never
    assert client.get("/api/quotas/mine", headers=boss_headers).json()["limited"] is False
    mine = client.get("/api/quotas/mine", headers=headers).json()
    assert mine["limited"] is True and mine["used"]["messages"] == 2
    assert mine["limits"]["messages_per_day"]["limit"] == 2
    hits = services.database.query("SELECT user_id, outcome, agent FROM audit_log WHERE tool = 'quota:refused'")
    assert [tuple(row) for row in hits] == [(anna, "denied", "quotas")]   # one row a minute, however many tries


def test_tokens_count_the_turns_and_the_agent_runs(app):
    client, services, people = app
    anna = people["anna"][1]
    _switch(services, tokens_per_day=100)
    _turns(services, anna, 2, tokens=30)
    assert quotas.turn_refusal(services, anna) is None
    outcome = SimpleNamespace(seconds=1, agent="reviewer", kind="specialist", model="m", status="finished",
                              complete=True, accepted=None, steps=1, tool_calls=0, failed_calls=0, files=[])
    services.usage.record_agent_run(anna, outcome, 30, 10)
    assert quotas.used_today(services, [anna])[anna] == {"messages": 2, "tokens": 100}
    assert "tokens" in quotas.turn_refusal(services, anna, entry="agent")


def test_a_delegated_agent_run_over_the_quota_stops_before_it_starts(app):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from engine.tools.framework.base import ToolContext

    client, services, people = app
    anna = people["anna"][1]
    _switch(services, messages_per_day=1)
    _turns(services, anna, 1)

    async def emit(event):
        pass

    context = ToolContext(conversation_id=None, model_name="m", services=services, emit=emit, user_id=anna,
                          restricted=False)
    outcome = asyncio.run(run_specialist_outcome("explorer", "look around", context))
    assert outcome.status == "error" and "today's 1 messages" in outcome.report


def test_the_check_costs_nothing_when_off_and_little_when_on(app):
    client, services, people = app
    anna = people["anna"][1]
    started = time.perf_counter()
    for _ in range(2000):
        quotas.turn_refusal(services, anna)
    assert time.perf_counter() - started < 0.3                     # off: a settings lookup
    _switch(services, messages_per_day=100)
    _turns(services, anna, 20)
    started = time.perf_counter()
    for _ in range(100):
        quotas.turn_refusal(services, anna)
    assert time.perf_counter() - started < 1.0                     # on: two indexed aggregates


def test_the_administrators_rows_are_checked(app):
    client, services, people = app
    anna, boss = people["anna"][1], people["boss"][1]
    with pytest.raises(quotas.QuotaProblem):
        quotas.set_quota(services, "user", boss, 5, None)          # an administrator is never limited
    for wrong in (-1, 1.5, True, "5", quotas.MAX_LIMIT + 1):
        with pytest.raises(quotas.QuotaProblem):
            quotas.set_quota(services, "user", anna, wrong, None)
    with pytest.raises(quotas.QuotaProblem):
        quotas.set_quota(services, "team", anna, 5, None)
    with pytest.raises(LookupError):
        quotas.set_quota(services, "user", "0" * 32, 5, None)
    with pytest.raises(LookupError):
        quotas.set_quota(services, "group", "0" * 32, 5, None)
    row = quotas.set_quota(services, "user", anna, 0, 500)
    assert (row["messages_per_day"], row["tokens_per_day"]) == (0, 500)
    assert quotas.set_quota(services, "user", anna, None, None) is None and quotas.listing(services) == []


def test_a_deleted_group_or_account_takes_its_row(app):
    client, services, people = app
    anna = people["anna"][1]
    group = client.post("/api/groups", json={"name": "Lab"}).json()["id"]
    quotas.set_quota(services, "group", group, 3, None)
    quotas.set_quota(services, "user", anna, 3, None)
    client.delete(f"/api/groups/{group}")
    assert [row["scope"] for row in quotas.listing(services)] == ["user"]
    from engine.security.auth.user_groups import forget_user
    forget_user(services, anna)
    assert quotas.listing(services) == []


def test_the_day_starts_at_local_midnight():
    noon = datetime(2026, 12, 10, 12, 0).astimezone()
    assert quotas.day_start(noon).hour == 0 and quotas.day_start(noon).date() == noon.date()
    assert quotas.seconds_to_reset(noon) == 12 * 3600


def test_migration_step_36_is_idempotent(tmp_path):
    from engine.storage.main_migrations_more import account_quotas

    connection = sqlite3.connect(tmp_path / "old.db")
    account_quotas(connection)
    connection.execute("INSERT INTO account_quotas VALUES ('user', 'u1', 5, NULL, '2026-12-10')")
    account_quotas(connection)
    assert connection.execute("SELECT * FROM account_quotas").fetchall() == [("user", "u1", 5, None, "2026-12-10")]
