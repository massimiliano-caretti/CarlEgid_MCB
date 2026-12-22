from netplan.routes import backup_route


def test_edge_cases_kept():
    assert backup_route([], "MI", "MI") == (["MI"], 0)
    assert backup_route([("MI", "BO", 5)], "MI", "RM") == (None, 0)
    assert backup_route([("MI", "BO", 5)], "BO", "MI") == (["BO", "MI"], 5)
