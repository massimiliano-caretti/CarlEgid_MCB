from migrate.plan import plan


def test_independent_migrations_alphabetically():
    assert plan({"b_users": [], "a_orders": [], "c_items": []}) == ["a_orders", "b_users", "c_items"]
