from visite import ultimi


def test_ultimi():
    assert ultimi(["ada", "bea", "ada", "cleo"], 2) == ["cleo", "ada"]
