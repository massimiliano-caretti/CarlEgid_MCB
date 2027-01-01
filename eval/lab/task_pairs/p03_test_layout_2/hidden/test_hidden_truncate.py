from pathlib import Path

from text.slug import truncate_slug

ROOT = Path(__file__).resolve().parents[1]


def test_truncate():
    assert truncate_slug("hello-big-world", 9) == "hello-big"
    assert truncate_slug("hello-big-world", 11) == "hello-big"
    assert truncate_slug("short", 10) == "short"


def test_its_test_is_in_place():
    assert "truncate_slug" in (ROOT / "tests" / "unit" / "test_slug.py").read_text()
