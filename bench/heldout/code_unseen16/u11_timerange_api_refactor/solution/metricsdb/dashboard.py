from __future__ import annotations

from metricsdb.client import Client
from metricsdb.timerange import TimeRange


def panel(client: Client, name: str, now: int, minutes: int = 60) -> list[str]:
    """One line per minute: '  hh:mm  value'."""
    series = client.fetch_series(name, TimeRange(now - minutes * 60, now), step=60)
    return [f"  {(ts // 3600) % 24:02d}:{(ts // 60) % 60:02d}  {value:8.2f}" for ts, value in series]


def summary(client: Client, names: list[str], now: int) -> dict[str, float | None]:
    return {name: client.last_value(name, now) for name in names}
