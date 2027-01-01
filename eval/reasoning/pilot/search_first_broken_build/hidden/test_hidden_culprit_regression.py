from ci.culprit import first_broken


def test_the_list_is_kept():
    builds = ["a", "b", "c"]
    assert first_broken(builds, lambda build: build != "a") == "b" and builds == ["a", "b", "c"]
    assert first_broken([], lambda build: True) is None
