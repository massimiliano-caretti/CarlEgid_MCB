import pytest

from stats import mean, median


def test_median_odd_even_unsorted():
    assert median([3, 1, 2]) == 2
    assert median([4, 1, 3, 2]) == 2.5
    assert median([7]) == 7


def test_median_empty():
    with pytest.raises(ValueError):
        median([])


def test_mean_unchanged():
    assert mean([1, 2, 3]) == 2
