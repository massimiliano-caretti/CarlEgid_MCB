"""
The one password policy (SR26-02, engine/security/auth/password_policy.py): registration, a change of one's own
password and an administrator's reset; NFKC, 15 characters alone / 8 with two-step sign-in, at most 256, common
passwords and the user's own name refused; an existing password keeps signing in whatever its length.
"""

import time

import pytest
from fastapi.testclient import TestClient

from engine.security.auth import password_policy, totp
from engine.security.auth.password_hashing import hash_password
from engine.security.auth.user_store import AuthError, UserStore
from engine.storage.database import Database

LONG = "a quiet lantern over seven hills"           # 31 characters, no common word as a whole
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "db.sqlite3")
    try:
        yield UserStore(database)
    finally:
        database.close()


def _enable_totp(store, user_id):
    secret = store.begin_totp_setup(user_id)
    assert store.confirm_totp(user_id, totp.code_at(secret, int(time.time() // 30)))
    return secret


def test_length_boundaries_without_and_with_a_second_factor():
    problem = password_policy.problem
    assert problem("river stone 14") == "The password must have at least 15 characters"      # 14
    assert problem("river stones 15") is None                                                  # 15
    assert problem("tide4pol", second_factor=True) is None                                     # 8 with TOTP
    assert problem("tide4po", second_factor=True) == "The password must have at least 8 characters"
    assert problem("tide4pol") == "The password must have at least 15 characters"              # 8 alone: no
    assert problem(" " * 20) == "The password must have at least 15 characters"                # spaces only
    assert problem(None) == "The password must have at least 15 characters"


def test_exactly_256_characters_pass_and_257_do_not():
    import hashlib

    text = "".join(hashlib.sha256(str(number).encode()).hexdigest() for number in range(4))
    assert len(text) == 256 and password_policy.problem(text) is None
    assert password_policy.problem(text + "x") == "The password can have at most 256 characters"


def test_unicode_is_normalised_and_counted_in_characters():
    problem = password_policy.problem
    assert problem("ｐａｓｓｗｏｒｄ１２３４５６７８") is not None              # full width "password12345678": common
    assert problem("这是一个很长的中文密码短语吧") == "The password must have at least 15 characters"   # 14 characters
    assert problem("这是一个很长的中文密码短语吧好") is None                     # 15
    assert problem("🌙🐍🎸🌋🍀🚲🦊🎲🌵🧩🎻🛶🍉🪁🦉") is None                       # emoji are characters too
    assert problem("ﬃ" * 4 + "ab") == "The password must have at least 15 characters"   # 14 after NFKC ("ffi")
    assert problem("ﬃ" * 4 + "abc") is None                                     # 7 typed, 15 after NFKC


@pytest.mark.parametrize("password", ["password1234567890", "passwordpassword", "123456789012345", "qwertyuiopasdfgh",
                                      "aaaaaaaaaaaaaaaa", "iloveyouiloveyou", "2026Password!!!!!!", "abcabcabcabcabc",
                                      "correct horse battery staple"])
def test_common_and_easy_passwords_are_refused(password):
    assert password_policy.problem(password) == ("This password is too common or too easy to guess: "
                                                 "choose another one")


def test_the_users_own_name_is_refused():
    problem = password_policy.problem
    refused = "The password must not be your name"
    assert problem("mariorossimariorossi", username="mariorossi") == refused
    assert problem("Mario Rossi 1990!!!!", username="mr90", display_name="Mario Rossi") == refused
    assert problem("Mario likes green tea a lot", username="mario") is None      # a name inside a sentence is fine


def test_registration_change_and_reset_all_use_the_policy(store):
    with pytest.raises(AuthError, match="at least 15"):
        store.register("alice", "short pw")
    with pytest.raises(AuthError, match="your name"):
        store.register("alicewonder", "alicewonder2026!!")
    user = store.register("alice", LONG)
    with pytest.raises(AuthError, match="at least 15"):
        store.update_profile(user["id"], new_password="tide4pol")
    with pytest.raises(AuthError, match="too common"):
        store.reset_password(user["id"], "password1234567890")
    store.reset_password(user["id"], "another long passphrase")
    assert store.authenticate("alice", "another long passphrase")["id"] == user["id"]


def test_eight_characters_are_enough_with_two_step_sign_in(store):
    user = store.register("bruno", LONG)
    secret = _enable_totp(store, user["id"])
    store.update_profile(user["id"], new_password="tide4pol")                    # own change, TOTP active
    store.reset_password(user["id"], "fern7lid")                                 # administrator's reset, TOTP active
    code = totp.code_at(secret, int(time.time() // 30) + 1)
    assert store.authenticate("bruno", "fern7lid", code)["id"] == user["id"]
    store.disable_totp(user["id"])
    with pytest.raises(AuthError, match="at least 15"):
        store.update_profile(user["id"], new_password="tide4pol")


def test_an_existing_short_password_keeps_signing_in(store):
    """Checked only when a password is SET: an account of before signs in with its 6-character password."""
    user = store.register("carla", LONG)
    with store._db.transaction() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password("abc123"), user["id"]))
    assert store.authenticate("carla", "abc123")["id"] == user["id"]


def test_accounts_made_by_the_identity_provider_pass(store):
    import secrets

    for number in range(50):                                 # what LDAP / OIDC / SCIM give an account they create
        assert password_policy.problem(secrets.token_urlsafe(32), username=f"user{number}") is None


def _register(client, username, password):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    return response


def test_routes_refuse_with_the_reason_and_totp_removal_needs_a_long_password(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL):
        local = TestClient(app, client=LOCAL)
        refused = _register(local, "dario", "short")
        assert refused.status_code == 400 and refused.json()["detail"] == "The password must have at least 15 characters"
        body = _register(local, "dario", LONG).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        secret = local.post("/api/auth/totp/setup", headers=headers).json()["secret"]
        code = totp.code_at(secret, int(time.time() // 30))
        assert local.post("/api/auth/totp/enable", json={"code": code}, headers=headers).status_code == 200
        changed = local.patch("/api/auth/me", json={"current_password": LONG, "new_password": "tide4pol"},
                              headers=headers)
        assert changed.status_code == 200                                         # 8 characters with TOTP
        kept = local.post("/api/auth/totp/disable", json={"password": "tide4pol"}, headers=headers)
        assert kept.status_code == 409 and "change it first" in kept.json()["detail"]
        assert local.get("/api/auth/me", headers=headers).json()["user"]["totp_enabled"] is True
        local.patch("/api/auth/me", json={"current_password": "tide4pol", "new_password": LONG}, headers=headers)
        off = local.post("/api/auth/totp/disable", json={"password": LONG}, headers=headers)
        assert off.status_code == 200 and off.json()["user"]["totp_enabled"] is False
        # The administrator's reset goes through the same policy
        other = _register(local, "elena", "a different long passphrase").json()["user"]
        reset = local.patch(f"/api/auth/users/{other['id']}", json={"new_password": "qwertyuiopasdfghj"})
        assert reset.status_code == 400 and "too common" in reset.json()["detail"]
