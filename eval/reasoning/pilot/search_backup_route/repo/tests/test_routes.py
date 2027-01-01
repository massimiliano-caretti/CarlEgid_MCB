from netplan.routes import backup_route


def test_a_single_line():
    assert backup_route([("MI", "BO", 100), ("BO", "RM", 40)], "MI", "RM") == (["MI", "BO", "RM"], 40)


def test_unreachable_and_same_site():
    assert backup_route([("MI", "BO", 100)], "MI", "NA") == (None, 0)
    assert backup_route([], "MI", "MI") == (["MI"], 0)
