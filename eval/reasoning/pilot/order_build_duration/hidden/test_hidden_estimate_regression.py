from buildtime.estimate import total_minutes


def test_a_sequence_is_still_its_sum():
    steps = {"a": (3, []), "b": (4, ["a"]), "c": (5, ["b"])}
    kept = {k: (m, list(n)) for k, (m, n) in steps.items()}
    assert total_minutes(steps) == 12 and steps == kept
