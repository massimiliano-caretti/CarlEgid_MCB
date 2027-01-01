from buildtime.estimate import total_minutes


def test_a_sequence_of_steps():
    assert total_minutes({"compile": (10, []), "test": (20, ["compile"]), "package": (5, ["test"])}) == 35


def test_no_steps():
    assert total_minutes({}) == 0
