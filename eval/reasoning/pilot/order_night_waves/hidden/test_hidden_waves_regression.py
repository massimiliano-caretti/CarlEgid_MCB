from nightly.waves import waves


def test_empty_night_and_input_kept():
    assert waves([], []) == []
    jobs, conflicts = ["b", "a"], [("a", "b")]
    assert waves(jobs, conflicts) == [["a"], ["b"]] and jobs == ["b", "a"]
