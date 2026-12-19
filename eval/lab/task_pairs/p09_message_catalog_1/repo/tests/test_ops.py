from files.ops import save


def test_save():
    assert save({}, "a", "x", "it") == "Salvato."
