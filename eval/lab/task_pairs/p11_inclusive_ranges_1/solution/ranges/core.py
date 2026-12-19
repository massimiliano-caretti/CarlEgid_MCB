"""Ranges include both ends (README.md)."""


def span(first: int, last: int) -> list[int]:
    return list(range(first, last + 1))


def page_count(first: int, last: int) -> int:
    return max(0, last - first + 1)
