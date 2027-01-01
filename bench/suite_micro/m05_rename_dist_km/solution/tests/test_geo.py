import pytest

from geo.distance import distance_km
from geo.routes import total_km


def test_distance():
    assert distance_km((45.4642, 9.19), (41.9028, 12.4964)) == pytest.approx(477, abs=2)


def test_route():
    assert total_km([(0, 0), (0, 1), (0, 2)]) == pytest.approx(2 * 111.19, abs=0.5)
