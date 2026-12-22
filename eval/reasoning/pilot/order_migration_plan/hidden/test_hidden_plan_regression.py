from migrate.plan import CycleError, plan


def test_independent_and_empty():
    assert plan({}) == []
    assert plan({"b": [], "a": []}) == ["a", "b"]
    assert issubclass(CycleError, ValueError)
