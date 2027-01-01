"""
Wave 2 review (F-C1), API side: push subscriptions of network users, password attempts on the profile routes,
complete account deletion, corrupted password hashes and Ollama unreachable behind the OpenAI-compatible route.
"""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from tests.support.network_guard import refused_url

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)

SUBSCRIPTION_KEYS = {"p256dh": "BKEY", "auth": "AUTH"}


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def _client(app, address):
    return TestClient(app, client=address)


def _register(client, username, password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_network_user_cannot_subscribe_an_internal_push_endpoint(app):
    lan, local = _client(app, LAN), _client(app, LOCAL)
    _, headers = _register(lan, "remote")
    internal = {"endpoint": "https://127.0.0.1:8780/api/admin", "keys": SUBSCRIPTION_KEYS}
    assert lan.post("/api/push/subscribe", json={"subscription": internal}, headers=headers).status_code == 400
    assert app.state.services.push.count(None) == 0
    public = {"endpoint": "https://8.8.8.8/push/1", "keys": SUBSCRIPTION_KEYS}       # literal: no DNS needed
    assert lan.post("/api/push/subscribe", json={"subscription": public}, headers=headers).status_code == 200
    # The owner at the computer is unchanged
    assert local.post("/api/push/subscribe", json={"subscription": internal}).status_code == 200


def test_profile_password_checks_are_rate_limited(app):
    lan = _client(app, LAN)
    _, headers = _register(lan, "guessed", "password1-test-passphrase")
    codes = [lan.patch("/api/auth/me", json={"current_password": f"wrong{i}", "new_password": "newpassword1-test-passphrase"},
                       headers=headers).status_code for i in range(9)]
    assert codes[:8] == [400] * 8 and codes[8] == 429
    # The same counters protect turning off the two-step sign-in
    assert lan.post("/api/auth/totp/disable", json={"password": "password1-test-passphrase"}, headers=headers).status_code == 429


def test_totp_disable_failures_are_counted(app):
    lan = _client(app, LAN)
    _, headers = _register(lan, "other", "password1-test-passphrase")
    codes = [lan.post("/api/auth/totp/disable", json={"password": f"bad{i}"}, headers=headers).status_code
             for i in range(9)]
    assert codes[:8] == [400] * 8 and codes[8] == 429


def test_failed_login_keys_older_than_the_window_are_pruned(app):
    from engine.api.routes.system import auth as routes_auth

    lan = _client(app, LAN)
    lan.post("/api/auth/login", json={"username": "nobody1", "password": "x"})
    failed = app.state.failed_logins
    old = time.monotonic() - routes_auth.FAILED_LOGIN_WINDOW_S - 5
    for index in range(50):
        failed[f"user:stale{index}"].append(old)
    lan.post("/api/auth/login", json={"username": "nobody2", "password": "x"})
    assert not [key for key in failed if key.startswith("user:stale")]
    assert "user:nobody1" in failed and "user:nobody2" in failed


def test_deleting_an_account_removes_every_personal_row(app):
    local, lan = _client(app, LOCAL), _client(app, LAN)
    user, _ = _register(lan, "leaving")
    other, _ = _register(lan, "staying")
    services = app.state.services
    uid, now = user["id"], "2026-01-01T00:00:00"
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO batch_jobs (id, user_id, title, folder, status, created_at, updated_at) "
                     "VALUES ('b1', ?, 't', '/x', 'waiting', ?, ?)", (uid, now, now))
        conn.execute("INSERT INTO push_subscriptions (endpoint, user_id, p256dh, auth, created_at) "
                     "VALUES ('https://8.8.8.8/p', ?, 'k', 'a', ?)", (uid, now))
        conn.execute("INSERT INTO browser_tokens (token_hash, user_id, created_at) VALUES ('h1', ?, ?)", (uid, now))
        conn.execute("INSERT INTO code_lessons (id, user_id, signature, lesson, created_at) VALUES ('l1', ?, 's', 'l', ?)",
                     (uid, now))
        conn.execute("INSERT INTO turn_stats (id, user_id, started_at, seconds) VALUES ('t1', ?, ?, 1)", (uid, now))
        conn.execute("INSERT INTO project_hook_approvals (root, signature, user_id, approved_at) VALUES ('/r', 's', ?, ?)",
                     (uid, now))
        conn.execute("CREATE TABLE IF NOT EXISTS knowledge_collections (id TEXT PRIMARY KEY, user_id TEXT, name TEXT NOT NULL,"
                     " created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS knowledge_collection_sources (collection_id TEXT NOT NULL, "
                     "source_id TEXT NOT NULL, PRIMARY KEY (collection_id, source_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS knowledge_collection_members (collection_id TEXT NOT NULL, "
                     "user_id TEXT NOT NULL, added_at TEXT NOT NULL, PRIMARY KEY (collection_id, user_id))")
        conn.execute("INSERT INTO knowledge_collections (id, user_id, name, created_at) VALUES ('c1', ?, 'Mine', ?)", (uid, now))
        conn.execute("INSERT INTO knowledge_collections (id, user_id, name, created_at) VALUES ('c2', ?, 'Theirs', ?)",
                     (other["id"], now))
        conn.execute("INSERT INTO knowledge_collection_sources (collection_id, source_id) VALUES ('c1', 's1')")
        conn.execute("INSERT INTO knowledge_collection_members (collection_id, user_id, added_at) VALUES ('c1', ?, ?)",
                     (other["id"], now))
        conn.execute("INSERT INTO knowledge_collection_members (collection_id, user_id, added_at) VALUES ('c2', ?, ?)",
                     (uid, now))
    assert local.delete(f"/api/auth/users/{uid}").json()["deleted"] is True
    for table in ("batch_jobs", "push_subscriptions", "browser_tokens", "code_lessons", "turn_stats",
                  "project_hook_approvals", "knowledge_collections", "knowledge_collection_members"):
        assert services.database.query(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,))[0][0] == 0, table
    assert services.database.query("SELECT COUNT(*) FROM knowledge_collection_sources WHERE collection_id = 'c1'")[0][0] == 0
    assert services.database.query("SELECT COUNT(*) FROM knowledge_collection_members WHERE collection_id = 'c1'")[0][0] == 0
    assert services.database.query("SELECT COUNT(*) FROM knowledge_collections WHERE id = 'c2'")[0][0] == 1   # not theirs


@pytest.mark.parametrize("stored", ["scrypt$zz$00", "scrypt$00$é", "scrypt$abc$00"])
def test_corrupted_password_hash_is_a_failed_check(stored):
    from engine.security.auth.password_hashing import verify_password

    assert verify_password("anything", stored) is False


def _offline_services():
    return SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(base_url=refused_url(),
                                                                           request_timeout_s=5)))


def test_ollama_unreachable_is_a_502_with_a_message():
    from engine.api.compat.openai import forward_to_ollama

    response = asyncio.run(forward_to_ollama({"model": "m", "messages": []}, _offline_services()))
    assert response.status_code == 502
    assert "Ollama is not reachable" in json.loads(response.body)["error"]["message"]


def test_ollama_unreachable_while_streaming_is_an_error_event():
    from engine.api.compat.openai import forward_to_ollama

    async def collect():
        response = await forward_to_ollama({"model": "m", "messages": [], "stream": True}, _offline_services())
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(collect())
    assert len(chunks) == 1 and b"Ollama is not reachable" in chunks[0]
