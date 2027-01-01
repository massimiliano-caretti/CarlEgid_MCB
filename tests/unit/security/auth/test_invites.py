"""
UNS-22: the owner's invite codes (engine/security/auth/invites.py), the store alone:

  - a code is shown once: only its sha256 and its first group are kept; any case, spaces or hyphens are accepted;
  - single use, N uses, expiry, revocation (kept in the list); a use given back when no account was made;
  - the limits (uses, lifetime, usable codes at once) are enforced;
  - a code is compared with every usable code (constant time, no early exit);
  - the table has no role column: a code cannot carry one.
"""

from __future__ import annotations

import pytest

from engine.security.auth import invites
from engine.security.auth.invites import InviteError, InviteStore


@pytest.fixture()
def store(services):
    return InviteStore(services.database)


def test_a_code_is_shown_once_and_only_its_hash_and_hint_are_kept(store, services):
    invite, code = store.create(None, note="  for the tablet  ")
    assert len(code) == 19 and code.count("-") == 3
    assert set(code.replace("-", "")) <= set(invites.ALPHABET)
    assert invite["hint"] == f"{code[:4]}-…" and invite["note"] == "for the tablet"
    assert invite["state"] == "active" and invite["uses"] == 0 and invite["max_uses"] == 1
    row = dict(services.database.query("SELECT * FROM invite_codes")[0])
    assert code not in str(row) and code.replace("-", "") not in str(row)
    assert row["code_hash"] == invites.code_hash(code)
    assert "code_hash" not in invite and "code" not in invite
    columns = {r[1] for r in services.database.query("PRAGMA table_info(invite_codes)")}
    assert not {"role", "admin", "owner"} & columns                        # a code cannot carry a role


def test_single_use_and_any_spelling_of_the_code(store):
    _, code = store.create(None)
    assert store.reserve(f"  {code.lower().replace('-', ' ')} ")["uses"] == 1
    assert store.reserve(code) is None                                    # used up
    assert store.list()[0]["state"] == "used"


def test_several_uses_and_a_use_given_back(store):
    invite, code = store.create(None, max_uses=2)
    first = store.reserve(code)
    store.release(first["id"])                                            # the account could not be made
    assert store.get(invite["id"])["uses"] == 0
    assert store.reserve(code) and store.reserve(code) and store.reserve(code) is None


def test_wrong_expired_and_revoked_codes_do_not_work(store, services):
    assert store.reserve("") is None and store.reserve("AAAA-BBBB-CCCC-DDDD") is None
    old, old_code = store.create(None)
    with services.database.transaction() as conn:
        conn.execute("UPDATE invite_codes SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (old["id"],))
    assert store.reserve(old_code) is None and store.get(old["id"])["state"] == "expired"
    revoked, revoked_code = store.create(None)
    assert store.revoke(revoked["id"])["state"] == "revoked"
    assert store.reserve(revoked_code) is None
    assert {item["state"] for item in store.list()} == {"expired", "revoked"}      # nothing is deleted
    assert store.revoke("0" * 32) is None


def test_the_limits(store, monkeypatch):
    for uses in (0, invites.MAX_USES + 1):
        with pytest.raises(InviteError):
            store.create(None, max_uses=uses)
    for hours in (0, -1, invites.MAX_HOURS + 1):
        with pytest.raises(InviteError):
            store.create(None, expires_in_hours=hours)
    monkeypatch.setattr(invites, "MAX_ACTIVE", 2)
    store.create(None), store.create(None)
    with pytest.raises(InviteError):
        store.create(None)


def test_every_usable_code_is_compared_with_no_early_exit(store, monkeypatch):
    codes = [store.create(None)[1] for _ in range(4)]
    calls = []
    real = invites.hmac.compare_digest
    monkeypatch.setattr(invites.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    assert store.reserve(codes[0]) is not None
    assert len(calls) == 4
    calls.clear()
    assert store.reserve("WRONG-CODE") is None and len(calls) == 3       # the used one is no longer usable


def test_who_joined_with_a_code(store, services):
    user = services.users.register("joined_one", "segreta123-test-passphrase")
    invite, code = store.create("owner-id", max_uses=3)
    store.reserve(code)
    store.record_use(invite["id"], user["id"])
    listed = store.list()[0]
    assert listed["created_by"] == "owner-id"
    assert [(j["user_id"], j["username"]) for j in listed["joined"]] == [(user["id"], "joined_one")]
