"""Tiny query language: from:YYYY-MM-DD to:YYYY-MM-DD text:word tag:name (all optional, AND-ed)."""

from __future__ import annotations

from datetime import datetime, time
from typing import Callable, Iterable

from agenda.models import Event

Predicate = Callable[[Event], bool]


def parse_query(query: str) -> list[Predicate]:
    predicates: list[Predicate] = []
    for term in query.split():
        key, _, value = term.partition(":")
        if not value:
            raise ValueError(f"bad term {term!r}")
        if key == "from":
            start = datetime.combine(datetime.fromisoformat(value).date(), time.min)
            predicates.append(lambda e, start=start: e.end > start)
        elif key == "to":
            end = datetime.combine(datetime.fromisoformat(value).date(), time.max)
            predicates.append(lambda e, end=end: e.start <= end)
        elif key == "tag":
            tag = value.strip().lower()
            predicates.append(lambda e, tag=tag: tag in e.tags)
        elif key == "text":
            needle = value.lower()
            predicates.append(lambda e, needle=needle: needle in e.title.lower())
        else:
            raise ValueError(f"unknown filter {key!r}")
    return predicates


def search(events: Iterable[Event], query: str) -> list[Event]:
    predicates = parse_query(query)
    return [e for e in events if all(p(e) for p in predicates)]
