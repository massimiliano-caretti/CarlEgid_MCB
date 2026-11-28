import pytest

from geo_core import bearing, haversine

ROMA, MILANO = (41.9028, 12.4964), (45.4642, 9.19)


def test_haversine_metres():
    assert haversine(ROMA, MILANO) == pytest.approx(477_000, rel=0.01)
    assert haversine(ROMA, ROMA) == 0


def test_bearing():
    assert bearing((0, 0), (1, 0)) == pytest.approx(0)
