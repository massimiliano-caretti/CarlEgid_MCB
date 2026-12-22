"""The nightly statistics."""

from __future__ import annotations

import math

from weblogs.parse import Record


def top_paths(records: list[Record], n: int = 10) -> list[tuple[str, int]]:
    """The n most requested paths with their counts, most requested first, ties by path."""
    paths = [record.path for record in records]
    distinct = []
    for path in paths:
        if path not in distinct:
            distinct.append(path)
    counted = [(path, paths.count(path)) for path in distinct]
    counted.sort(key=lambda item: (-item[1], item[0]))
    return counted[:n]


def p95(values: list[int]) -> int:
    """Nearest-rank 95th percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def p95_latency_by_path(records: list[Record], min_requests: int = 1) -> dict[str, int]:
    """p95 latency (ms) of every path with at least min_requests requests, in order of first appearance."""
    result = {}
    for record in records:
        if record.path in result:
            continue
        latencies = [other.ms for other in records if other.path == record.path]
        if len(latencies) >= min_requests:
            result[record.path] = p95(latencies)
    return result


def visitors_per_day(records: list[Record]) -> list[tuple[str, int]]:
    """(day, distinct IP addresses) for every day, in date order."""
    days = sorted({record.day for record in records})
    result = []
    for day in days:
        seen = []
        for record in records:
            if record.day == day and record.ip not in seen:
                seen.append(record.ip)
        result.append((day, len(seen)))
    return result
