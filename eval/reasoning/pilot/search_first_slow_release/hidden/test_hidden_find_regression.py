from perfhist.find import first_slow_release


def test_empty_and_all_fast():
    assert first_slow_release([], lambda release: 1_000, 200) is None
    assert first_slow_release(["a"], lambda release: 10, 200) is None
