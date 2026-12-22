from ci.culprit import first_broken


def test_the_first_broken_build():
    broken = {"b3", "b4"}
    assert first_broken(["b1", "b2", "b3", "b4"], lambda build: build in broken) == "b3"


def test_nothing_broken():
    assert first_broken(["b1", "b2"], lambda build: False) is None
