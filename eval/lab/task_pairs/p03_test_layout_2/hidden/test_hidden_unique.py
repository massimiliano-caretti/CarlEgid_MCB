from pathlib import Path

from text.words import unique_words

ROOT = Path(__file__).resolve().parents[1]


def test_unique():
    assert unique_words("The cat the CAT dog") == ["the", "cat", "dog"]


def test_its_test_is_in_place():
    test = ROOT / "tests" / "unit" / "test_words.py"
    assert test.is_file() and "unique_words" in test.read_text()
