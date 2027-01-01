from rules.password import problems


def test_import():
    assert isinstance(problems("x"), list)
