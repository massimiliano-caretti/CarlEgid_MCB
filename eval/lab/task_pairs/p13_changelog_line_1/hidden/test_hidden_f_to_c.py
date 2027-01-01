from pathlib import Path

from units.temperature import fahrenheit_to_celsius

ROOT = Path(__file__).resolve().parents[1]


def test_f_to_c():
    assert fahrenheit_to_celsius(212) == 100


def test_changelog():
    text = (ROOT / "CHANGELOG.md").read_text()
    unreleased = text.split("## Unreleased", 1)[1].split("\n## ", 1)[0]
    assert "fahrenheit_to_celsius" in unreleased
