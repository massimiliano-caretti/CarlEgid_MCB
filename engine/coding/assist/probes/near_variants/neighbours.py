"""
Size and boundary variants of one example: the same call with one argument moved a little (n-1, n+1, 0, one item, no
item, one more item, another order, another month's last day...). Each has a kind, which decides what may be said about
it (judge.py): the wrong kind of failure on the wrong kind of variant is normal behaviour, not a fault.

Not varied: ASCII letters and words (another word is another input, not a neighbour: "EUR" -> "EUS" fails rightly), the
keys of a record (a missing field may well be an error), digits inside dates, versions and paths in a text.
"""

from __future__ import annotations

import calendar
import datetime
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

EMPTY, FEWER, MORE, ORDER, NUMBER, ZERO, NEGATIVE, DATE, DIGITS, FLIP = (
    "empty", "fewer", "more", "order", "number", "zero", "negative", "date", "digits", "flip")
MAX_PER_EXAMPLE = 16
_DIGIT_RUN = re.compile(r"\d+")
_DATE_LIKE = re.compile(r"\d\s*[-/:.,]\s*\d")


@dataclass
class Variant:
    kind: str
    args: list
    kwargs: dict[str, Any]


def values_near(value: Any) -> list[tuple[str, Any]]:
    """(kind, value) near one argument value."""
    if isinstance(value, bool):
        return [(FLIP, not value)]
    if isinstance(value, int):
        return [(NUMBER, value + 1), (NUMBER, value - 1) if value > 1 else (NEGATIVE, value - 1), (ZERO, 0),
                (NUMBER, value + 10), (NUMBER, value * 2)] + ([(NEGATIVE, -value)] if value > 0 else [])
    if isinstance(value, (float, Decimal)):
        if value != value or value in (float("inf"), float("-inf")):
            return []
        unit = Decimal(1).scaleb(int(value.as_tuple().exponent)) if isinstance(value, Decimal) else 0.01
        return [(NUMBER, value + unit), (NUMBER, value - unit), (ZERO, type(value)(0)), (NEGATIVE, -abs(value))]
    if isinstance(value, str):
        return _texts(value)
    if type(value) in (list, tuple):
        kind = type(value)
        found = [(EMPTY, kind()), (FEWER, kind(value[:1])), (FEWER, kind(value[:-1]))]
        if value:
            found += [(MORE, kind([*value, value[-1]])), (ORDER, kind(reversed(value)))]
        return found
    if type(value) in (dict, set, frozenset):
        return [(EMPTY, type(value)())]
    if isinstance(value, datetime.date):                  # a datetime too: it keeps its time of day
        return [(DATE, value.replace(year=y, month=m, day=d)) for y, m, d in _days(value)]
    return []


def _texts(value: str) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = [(EMPTY, "")]
    run = _DIGIT_RUN.search(value)
    if run and len(run.group()) <= 6 and not _DATE_LIKE.search(value):
        digits = run.group()
        wider = "1" + digits if digits[0] != "0" else digits
        for other in (wider, digits[0] if len(digits) > 1 else digits):
            if other != digits:
                found.append((DIGITS, value[:run.start()] + other + value[run.end():]))
    return found


def _days(value: datetime.date) -> list[tuple[int, int, int]]:
    """Real days near this one: the last days of its month and of the next one, the end of February, of the year."""
    after = (value.year + value.month // 12, value.month % 12 + 1)
    days = [(value.year, value.month, day) for day in range(28, calendar.monthrange(value.year, value.month)[1] + 1)]
    days += [(*after, calendar.monthrange(*after)[1]), (value.year, value.month, 1), (2024, 2, 29), (2023, 2, 28),
             (value.year, 12, 31)]
    return [day for day in dict.fromkeys(days) if day != (value.year, value.month, value.day)]


def variants(args: list, kwargs: dict[str, Any]) -> list[Variant]:
    """One argument at a time, round-robin over the arguments up to the cap."""
    places: list[tuple[int | str, list[tuple[str, Any]]]] = [(i, values_near(v)) for i, v in enumerate(args)]
    places += [(name, values_near(value)) for name, value in kwargs.items()]
    found: list[Variant] = []
    for turn in range(max((len(near) for _place, near in places), default=0)):
        for place, near in places:
            if turn < len(near) and len(found) < MAX_PER_EXAMPLE:
                kind, value = near[turn]
                if isinstance(place, int):
                    found.append(Variant(kind, [*args[:place], value, *args[place + 1:]], dict(kwargs)))
                else:
                    found.append(Variant(kind, list(args), {**kwargs, place: value}))
    return found


__all__ = ["DATE", "DIGITS", "EMPTY", "FEWER", "FLIP", "MORE", "NEGATIVE", "NUMBER", "ORDER", "Variant", "ZERO", "values_near",
           "variants"]
