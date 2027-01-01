import inspect

import pytest

from geo_core import haversine

ROMA, MILANO = (41.9028, 12.4964), (45.4642, 9.19)


def test_default_is_km():
    assert haversine(ROMA, MILANO) == pytest.approx(477.0, rel=0.01)


def test_unit_parameter():
    km = haversine(ROMA, MILANO, unit="km")
    m = haversine(ROMA, MILANO, unit="m")
    assert m == pytest.approx(km * 1000)
    assert haversine(ROMA, ROMA, unit="m") == 0
    parameter = inspect.signature(haversine).parameters["unit"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY and parameter.default == "km"
    with pytest.raises(ValueError):
        haversine(ROMA, MILANO, unit="mi")
