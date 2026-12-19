from pathlib import Path

import pytest

from units.length import miles_to_km

ROOT = Path(__file__).resolve().parents[1]


def test_miles():
    assert miles_to_km(1) == pytest.approx(1.609344, rel=1e-5)


def test_changelog():
    text = (ROOT / "CHANGELOG.md").read_text()
    unreleased = text.split("## Unreleased", 1)[1].split("\n## ", 1)[0]
    assert "miles_to_km" in unreleased and "fahrenheit_to_celsius" in unreleased
