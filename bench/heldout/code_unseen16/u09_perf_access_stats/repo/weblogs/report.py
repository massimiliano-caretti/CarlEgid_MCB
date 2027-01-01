from __future__ import annotations

from weblogs.parse import Record
from weblogs.stats import p95_latency_by_path, top_paths, visitors_per_day


def render(records: list[Record]) -> str:
    lines = ["Top paths:"]
    lines += [f"  {count:>7}  {path}" for path, count in top_paths(records)]
    lines.append("p95 latency (ms):")
    slow = sorted(p95_latency_by_path(records, min_requests=20).items(), key=lambda item: -item[1])[:10]
    lines += [f"  {ms:>7}  {path}" for path, ms in slow]
    lines.append("Visitors per day:")
    lines += [f"  {day}  {count}" for day, count in visitors_per_day(records)]
    return "\n".join(lines) + "\n"
