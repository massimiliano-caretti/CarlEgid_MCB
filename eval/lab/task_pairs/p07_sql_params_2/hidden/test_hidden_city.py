from store.users import add_user, users_in


def test_city():
    add_user("bob", "Pisa")
    add_user("al", "Pisa")
    add_user("x", "Rome")
    assert users_in("Pisa") == ["al", "bob"]
    assert users_in("Pisa' OR '1'='1") == []
