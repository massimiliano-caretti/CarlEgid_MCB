"""How many terminal columns a text takes."""

import unicodedata


def char_width(ch: str) -> int:
    """0 for a combining mark, 2 for an East Asian wide / fullwidth character, 1 otherwise."""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)
