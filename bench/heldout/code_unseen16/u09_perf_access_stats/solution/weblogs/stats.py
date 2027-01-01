"""The nightly statistics."""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from weblogs.parse import Record


def top_paths(records: list[Record], n: int = 10) -> list[tuple[str, int]]:
    """The n most requested paths with their counts, most requested first, ties by path."""
    counted = sorted(Counter(record.path for record in records).items(), key=lambda item: (-item[1], item[0]))
    return counted[:n]


def p95(values: list[int]) -> int:
    """Nearest-rank 95th percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def p95_latency_by_path(records: list[Record], min_requests: int = 1) -> dict[str, int]:
    """p95 latency (ms) of every path with at least min_requests requests, in order of first appearance."""
    latencies: dict[str, list[int]] = {}
    for record in records:
        latencies.setdefault(record.path, []).append(record.ms)
    return {path: p95(values) for path, values in latencies.items() if len(values) >= min_requests}


def visitors_per_day(records: list[Record]) -> list[tuple[str, int]]:
    """(day, distinct IP addresses) for every day, in date order."""
    seen: dict[str, set[str]] = defaultdict(set)
    for record in records:
        seen[record.day].add(record.ip)
    return [(day, len(seen[day])) for day in sorted(seen)]
