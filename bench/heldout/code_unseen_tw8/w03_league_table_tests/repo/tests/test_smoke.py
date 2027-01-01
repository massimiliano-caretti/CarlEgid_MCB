from league import standings


def test_two_teams():
    table = standings(["ROV 2-0 FAL"])
    assert [row.team for row in table] == ["ROV", "FAL"]
