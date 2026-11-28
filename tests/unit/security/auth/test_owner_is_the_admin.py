"""Only the admin account is the owner (the owner, 2026-11-06: "solo io devo avere i privilegi di amministratore"):
a signed-in user account is never the owner, from this computer too."""

from engine.security.auth.access_policy import Access


def test_a_user_account_at_this_computer_is_not_the_owner():
    assert not Access(user={"id": "u1", "role": "user"}, local=True).owner
    assert Access(user={"id": "u1", "role": "user"}, local=True).restricted


def test_the_admin_is_the_owner_from_anywhere_and_this_computer_without_an_account_too():
    assert Access(user={"id": "a1", "role": "admin"}, local=False).owner
    assert Access(user=None, local=True).owner
    assert not Access(user=None, local=False).owner
