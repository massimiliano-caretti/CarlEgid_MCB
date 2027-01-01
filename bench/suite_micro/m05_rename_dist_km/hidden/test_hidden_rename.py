from pathlib import Path

import geo.distance
from geo.distance import distance_km

ROOT = Path(geo.distance.__file__).resolve().parents[1]


def test_new_name():
    assert round(distance_km((45.4642, 9.19), (41.9028, 12.4964))) in range(475, 480)
    assert not hasattr(geo.distance, "dist_km")


def test_old_name_gone_everywhere():
    sources = [p for p in ROOT.rglob("*.py") if "_hidden" not in p.parts]
    assert [str(p.relative_to(ROOT)) for p in sources if "dist_km" in p.read_text(encoding="utf-8")] == []
