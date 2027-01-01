from __future__ import annotations

from dataclasses import dataclass

from metricsdb.client import Client
from metricsdb.timerange import TimeRange


@dataclass
class Rule:
    metric: str
    threshold: float
    window_s: int = 300
    step_s: int = 30


def firing(client: Client, rule: Rule, now: int) -> bool:
    """True when every bucket of the window is above the threshold (and there is at least one)."""
    series = client.fetch_series(rule.metric, TimeRange(now - rule.window_s, now), step=rule.step_s)
    return bool(series) and all(value > rule.threshold for _, value in series)


def check(client: Client, rules: list[Rule], now: int) -> list[str]:
    return [rule.metric for rule in rules if firing(client, rule, now)]
