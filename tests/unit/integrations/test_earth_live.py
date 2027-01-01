"""
The Earth wallpaper's live data (engine/integrations/earth_live.py): the ISS's elements from a Celestrak answer, the
day of the satellites' mosaics, and the cloud map from fake mosaics (cloud = whiter and greyer than the ground; no
pass = not seen; the first mosaic that saw a place wins).
"""

from __future__ import annotations

import io
from datetime import datetime, timezone

import numpy as np
import pytest
from PIL import Image

from engine.integrations import earth_live

ANSWER = """ISS (ZARYA)
1 25544U 98067A   26331.13747498  .00006288  00000+0  11956-3 0  9996
2 25544  51.6313 213.6849 0007381  69.8495 290.3287 15.49629659597013
"""


def test_the_iss_elements_are_read_from_celestraks_answer():
    first, second = earth_live.parse_tle(ANSWER)
    assert first.startswith("1 25544") and second.startswith("2 25544") and len(first) == len(second) == 69
    with pytest.raises(earth_live.EarthDataError):
        earth_live.parse_tle("No GP data found")


def test_the_mosaics_of_today_only_once_they_are_ready():
    assert earth_live.mosaic_day(datetime(2026, 11, 27, 12, tzinfo=timezone.utc)) == "2026-11-27"
    assert earth_live.mosaic_day(datetime(2026, 11, 27, 3, tzinfo=timezone.utc)) == "2026-11-26"
    url = earth_live.layer_url("MODIS_Terra_CorrectedReflectance_TrueColor", "2026-11-27", width=1024)
    assert "TIME=2026-11-27" in url and "WIDTH=1024&HEIGHT=512" in url and url.startswith(earth_live.GIBS_URL)


def _jpeg(pixels: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels.astype(np.uint8), "RGB").save(out, format="PNG")
    return out.getvalue()


def test_the_cloud_map_marks_clouds_and_where_the_satellites_saw(tmp_path):
    base = tmp_path / "ground.png"
    Image.fromarray(np.full((32, 64, 3), (20, 60, 30), np.uint8), "RGB").save(base)        # dark green ground
    first = np.zeros((32, 64, 3))                    # left half seen: a white cloud in the top-left corner
    first[:, :32] = (20, 60, 30)
    first[:8, :8] = (240, 240, 245)
    second = np.full((32, 64, 3), (20, 60, 30))      # the whole planet, with a cloud where the first saw ground
    second[:8, 40:48] = (235, 235, 240)
    second[:8, :8] = (20, 60, 30)                   # the first one already saw this place: it wins
    picture = np.asarray(Image.open(io.BytesIO(earth_live.cloud_map([_jpeg(first), _jpeg(second)], base, width=64))))
    cloud, seen = picture[..., 0], picture[..., 1]
    assert seen.min() == 255                         # every place seen by one of the two
    assert cloud[:8, :8].mean() > 200 and cloud[:8, 40:48].mean() > 200
    assert cloud[16:, :].mean() < 10                 # the ground is not a cloud
