from nightly.waves import waves


def test_conflicting_jobs_are_apart():
    found = waves(["backup", "reindex"], [("backup", "reindex")])
    assert sorted(map(tuple, found)) == [("backup",), ("reindex",)]
