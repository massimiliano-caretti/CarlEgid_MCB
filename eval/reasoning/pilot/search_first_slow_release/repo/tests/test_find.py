from perfhist.find import first_slow_release

P95 = {"1.0": 120, "1.1": 130, "1.2": 260, "1.3": 270}


def test_the_first_slow_release():
    assert first_slow_release(list(P95), P95.__getitem__, 200) == "1.2"


def test_never_slow():
    assert first_slow_release(["1.0", "1.1"], lambda release: 50, 200) is None
