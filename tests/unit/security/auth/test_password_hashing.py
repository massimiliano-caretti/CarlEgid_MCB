"""
Versioned password hashes (SR26-03, engine/security/auth/password_hashing.py): the first format and scrypt2 read,
broken or absurd hashes a failed check (never a crash or a memory blow-up), OWASP's parameters written and the re-hash
after a sign-in only behind auth.password_hash_upgrade, concurrent derivations within the memory budget, never on
the event loop, and the switch off as the rollback.
"""

import hashlib
import logging
import secrets
import threading
import time
import types

import pytest
from fastapi.testclient import TestClient

from engine.security.auth import password_hashing as hashing
from engine.security.auth.user_store import AuthError, TotpRequired, UserStore
from engine.storage.database import Database

PASSWORD = "a quiet lantern over seven hills"


def _previous_release_hash(password: str) -> str:
    """Exactly what the releases before SR26-03 stored."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def _scrypt2(password: str, n: int = 2 ** 10, r: int = 8, p: int = 1) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=2 ** 28)
    return f"scrypt2${n}${r}${p}${salt.hex()}${digest.hex()}"


def _previous_release_verify(password: str, stored: str) -> bool:
    """The previous release's reader (scrypt$ only): a hash it cannot read would lock its users out after a rollback."""
    scheme, salt_hex, hash_hex = stored.split("$")
    if scheme != "scrypt":
        return False
    derived = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2 ** 14, r=8, p=1, dklen=32)
    return derived.hex() == hash_hex


def test_the_first_format_and_scrypt2_are_both_read():
    assert hashing.verify_password(PASSWORD, _previous_release_hash(PASSWORD))
    assert not hashing.verify_password("not the password", _previous_release_hash(PASSWORD))
    assert hashing.verify_password(PASSWORD, _scrypt2(PASSWORD))
    assert not hashing.verify_password("not the password", _scrypt2(PASSWORD))
    owasp = hashing.hash_password(PASSWORD, upgrade=True)
    assert owasp.startswith("scrypt2$131072$8$1$") and hashing.verify_password(PASSWORD, owasp)


def test_switch_off_writes_what_the_previous_release_reads():
    stored = hashing.hash_password(PASSWORD)
    assert stored.startswith("scrypt$") and _previous_release_verify(PASSWORD, stored)
    assert not hashing.needs_upgrade(hashing.hash_password(PASSWORD, upgrade=True))
    assert hashing.needs_upgrade(stored) and hashing.needs_upgrade(_scrypt2(PASSWORD))
    assert not hashing.needs_upgrade("garbage")


@pytest.mark.parametrize("stored", [
    "", "scrypt", "scrypt$zz$00", "scrypt$00$é", "scrypt$abc$00", "argon2id$v=19$m=65536$x$y",
    "scrypt2$1073741824$8$1$" + "00" * 16 + "$" + "00" * 32,          # N = 2^30: 128 GiB
    "scrypt2$1048576$1024$1$" + "00" * 16 + "$" + "00" * 32,          # r = 1024
    "scrypt2$16384$8$64$" + "00" * 16 + "$" + "00" * 32,              # p = 64
    "scrypt2$1048576$16$1$" + "00" * 16 + "$" + "00" * 32,            # 2 GiB in one derivation
    "scrypt2$16385$8$1$" + "00" * 16 + "$" + "00" * 32,               # N not a power of two
    "scrypt2$512$8$1$" + "00" * 16 + "$" + "00" * 32,                 # N below the floor
    "scrypt2$-16384$8$1$" + "00" * 16 + "$" + "00" * 32,
    "scrypt2$١٦٣٨٤$8$1$" + "00" * 16 + "$" + "00" * 32,               # other scripts' digits
    "scrypt2$16384$8$1$" + "00" * 2 + "$" + "00" * 32,                # salt too short
    "scrypt2$16384$8$1$" + "00" * 16 + "$" + "00" * 4,                # hash too short
    "scrypt2$16384$8$1$" + "00" * 16 + "$" + "0" * 63,                # odd hex
    "scrypt2$16384$8$1$" + "00" * 16 + "$" + "00" * 32 + "$extra",
    "scrypt2$" + "9" * 400 + "$8$1$00$00",
])
def test_a_broken_or_absurd_hash_is_a_failed_check_at_once(stored):
    started = time.perf_counter()
    assert hashing.verify_password("anything", stored) is False
    assert time.perf_counter() - started < 0.5                       # refused before any large derivation


def test_scrypt_maxmem_follows_the_parameters():
    """OWASP's N=2^17 needs 128 MiB, four times scrypt's default maxmem (32 MiB): it is set per derivation."""
    assert hashing.memory_bytes(2 ** 17, 8, 1) == 128 * 8 * (2 ** 17 + 3)
    assert hashing.memory_bytes(2 ** 14, 8, 1) < 17 * 2 ** 20
    with pytest.raises(ValueError):                                  # what a fixed default maxmem would do
        hashlib.scrypt(b"x", salt=b"0" * 16, n=2 ** 17, r=8, p=1, dklen=32)


def test_nfkc_new_hashes_and_old_hashes_of_a_typed_form_both_match():
    fullwidth = "ｑｕｉｅｔ ｌａｎｔｅｒｎ ｏｖｅｒ ｈｉｌｌｓ"
    assert hashing.verify_password("quiet lantern over hills", hashing.hash_password(fullwidth))
    assert hashing.verify_password(fullwidth, hashing.hash_password(fullwidth))
    assert hashing.verify_password(fullwidth, _previous_release_hash(fullwidth))    # hashed as typed before


def test_concurrent_derivations_stay_within_the_memory_budget():
    stored = hashing.hash_password(PASSWORD, upgrade=True)
    results: list[bool] = []
    threads = [threading.Thread(target=lambda: results.append(hashing.verify_password(PASSWORD, stored)))
               for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [True] * 6
    assert hashing.budget_peak() <= hashing.DERIVATION_BUDGET_BYTES
    assert hashing._budget.in_use == 0


def _store(tmp_path, upgrade: bool):
    settings = types.SimpleNamespace(auth=types.SimpleNamespace(password_hash_upgrade=upgrade))
    database = Database(tmp_path / "db.sqlite3")
    return database, UserStore(database, settings)


def _stored(database) -> str:
    return database.query("SELECT password_hash FROM users")[0]["password_hash"]


def test_sign_in_upgrades_only_with_the_switch_and_rollback_keeps_working(tmp_path):
    database, store = _store(tmp_path, upgrade=False)
    try:
        user = store.register("alice", PASSWORD)
        first = _stored(database)
        assert first.startswith("scrypt$")
        store.authenticate("alice", PASSWORD)
        assert _stored(database) == first                            # switch off: never rewritten
        store._settings.auth.password_hash_upgrade = True
        with pytest.raises(AuthError):
            store.authenticate("alice", "wrong password, no re-hash")
        assert _stored(database) == first
        store.authenticate("alice", PASSWORD)
        upgraded = _stored(database)
        assert upgraded.startswith("scrypt2$131072$8$1$")
        store.authenticate("alice", PASSWORD)
        assert _stored(database) == upgraded                         # already current: no new write
        store._settings.auth.password_hash_upgrade = False           # rollback: the switch off
        assert store.authenticate("alice", PASSWORD)["id"] == user["id"]
        assert _stored(database) == upgraded                         # never downgraded
    finally:
        database.close()


def test_a_second_step_still_to_come_does_not_upgrade(tmp_path):
    from engine.security.auth import totp

    database, store = _store(tmp_path, upgrade=True)
    try:
        user = store.register("bruno", PASSWORD)
        with database.transaction() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_previous_release_hash(PASSWORD), user["id"]))
        secret = store.begin_totp_setup(user["id"])
        assert store.confirm_totp(user["id"], totp.code_at(secret, int(time.time() // 30)))
        with pytest.raises(TotpRequired):
            store.authenticate("bruno", PASSWORD)
        assert _stored(database).startswith("scrypt$")
        store.authenticate("bruno", PASSWORD, totp.code_at(secret, int(time.time() // 30) + 1))
        assert _stored(database).startswith("scrypt2$")
    finally:
        database.close()


def test_new_passwords_follow_the_switch(tmp_path):
    database, store = _store(tmp_path, upgrade=True)
    try:
        user = store.register("carla", PASSWORD)
        assert _stored(database).startswith("scrypt2$")
        store._settings.auth.password_hash_upgrade = False
        store.reset_password(user["id"], "another long passphrase")
        assert _previous_release_verify("another long passphrase", _stored(database))
    finally:
        database.close()


def test_sign_in_routes_never_derive_on_the_event_loop(isolated_settings, caplog):
    from engine.main import create_app

    hashing._warned_on_loop.clear()
    app = create_app()
    local = ("127.0.0.1", 50000)
    with TestClient(app, client=local) as client, caplog.at_level(logging.WARNING, logger=hashing.__name__):
        body = client.post("/api/auth/register", json={"username": "dario", "password": PASSWORD}).json()
        headers = {"Authorization": f"Bearer {body['token']}"}
        assert client.post("/api/auth/login", json={"username": "dario", "password": PASSWORD}).status_code == 200
        assert client.post("/api/auth/login", json={"username": "nobody", "password": PASSWORD}).status_code == 401
        assert client.post("/api/auth/verify", json={"password": PASSWORD}, headers=headers).status_code == 200
        assert client.patch("/api/auth/me", json={"current_password": PASSWORD, "new_password": PASSWORD + "!"},
                            headers=headers).status_code == 200
    assert not [r for r in caplog.records if "event loop" in r.getMessage()]
