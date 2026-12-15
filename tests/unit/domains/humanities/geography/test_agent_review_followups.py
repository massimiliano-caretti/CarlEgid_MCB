"""
Agent review I181 (geography, low findings): a degrees-minutes-seconds angle past 90° N/S or 180° E/W is refused,
never wrapped; the centroid of a polygon for Moran's I is area-weighted over every part, closing vertex counted once.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.geography import GeographyError, coords
from engine.domains.humanities.geography.tools.compute import polygon_centroid


@pytest.mark.parametrize("text", ["200N", "95 30 S", "190 E", "181 W"])
def test_out_of_range_hemisphere_angles_are_refused(text):
    with pytest.raises(GeographyError, match="out of range"):
        coords.parse_angle(text)


def test_angles_in_range_still_read():
    assert coords.parse_angle("44 30 N") == 44.5
    assert round(coords.parse_angle("179 59 W"), 4) == -179.9833
    assert coords.parse_angle("-12.5") == -12.5


def test_centroid_counts_the_closing_vertex_once():
    # a 4 x 2 rectangle whose closing vertex (0, 0) the old vertex mean counted twice: (1.6, 0.8)
    assert polygon_centroid([[(0, 0), (4, 0), (4, 2), (0, 2), (0, 0)]]) == (2.0, 1.0)


def test_centroid_of_a_multipolygon_weights_every_part():
    small, large = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)], [(10, 0), (13, 0), (13, 3), (10, 3), (10, 0)]
    x, y = polygon_centroid([small, large])
    assert x == pytest.approx(10.4) and y == pytest.approx(1.4)
