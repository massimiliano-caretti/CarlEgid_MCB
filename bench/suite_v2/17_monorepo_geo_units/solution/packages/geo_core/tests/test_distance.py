import pytest

from geo_core import bearing, haversine

ROMA, MILANO = (41.9028, 12.4964), (45.4642, 9.19)


def test_haversine_km_default():
    assert haversine(ROMA, MILANO) == pytest.approx(477, rel=0.01)
    assert haversine(ROMA, MILANO, unit="m") == pytest.approx(477_000, rel=0.01)
    assert haversine(ROMA, ROMA) == 0
    with pytest.raises(ValueError):
        haversine(ROMA, MILANO, unit="mi")


def test_bearing():
    assert bearing((0, 0), (1, 0)) == pytest.approx(0)
