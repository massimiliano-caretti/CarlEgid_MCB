from pathlib import Path

from accounts.validation import is_valid_email

PATTERN_MARK = "[A-Za-z]{2,}"


def test_function_works():
    assert is_valid_email("first.last+tag@sub.example.co")
    assert is_valid_email("  padded@example.com ")
    assert not is_valid_email("no-at-sign.example.com")
    assert not is_valid_email("a@b")


def test_pattern_in_one_place_only():
    sources = {path.name: path.read_text() for path in Path("accounts").glob("*.py")}
    holders = [name for name, text in sources.items() if PATTERN_MARK in text]
    assert holders == ["validation.py"]
    assert "is_valid_email" in sources["signup.py"] and "is_valid_email" in sources["profile.py"]
