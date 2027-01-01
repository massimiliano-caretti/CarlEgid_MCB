"""Ranges include both ends (README.md)."""
from datetime import date, timedelta


def span(first: int, last: int) -> list[int]:
    return list(range(first, last + 1))


def page_count(first: int, last: int) -> int:
    return max(0, last - first + 1)


def booked_days(first_day: date, last_day: date) -> list[date]:
    return [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]
