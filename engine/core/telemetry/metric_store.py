"""
The turn metrics held in memory (cumulative since the engine's start), read by both outputs of the telemetry: the OTLP
export (otlp_exporter.py, telemetry.enabled) and the Prometheus pull endpoint (prometheus.py, GET /metrics with
telemetry.prometheus). Pure Python: nothing of opentelemetry is imported here.

    TURN_DURATION ... TOOL_ERRORS   the metric names (OpenTelemetry style, dotted)
    DESCRIPTIONS                    name -> (unit, description)
    BOUNDS                          histogram name -> explicit bucket bounds
    MetricStore                     observe(metric, value, **labels) / count(metric, amount, **labels)
"""

from __future__ import annotations

import time
from typing import Any

from engine.core.telemetry.otlp import Histogram

TURN_DURATION = "carlegid.turn.duration"
FIRST_TOKEN = "carlegid.model.time_to_first_token"
TOKENS_PER_S = "carlegid.model.tokens_per_second"
TOOL_ERRORS = "carlegid.tool.errors"
DESCRIPTIONS = {
    TURN_DURATION: ("s", "Duration of a chat turn"),
    FIRST_TOKEN: ("s", "Time from a model request to its first streamed piece"),
    TOKENS_PER_S: ("{token}/s", "Generation speed of a model call"),
    TOOL_ERRORS: ("{call}", "Tool calls that failed or were denied"),
}
BOUNDS = {
    TURN_DURATION: (0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1800),
    FIRST_TOKEN: (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 60),
    TOKENS_PER_S: (1, 2, 5, 10, 20, 40, 60, 100, 150, 250),
}


def _key(metric: str, labels: dict[str, Any]) -> tuple:
    return metric, tuple(sorted((k, v) for k, v in labels.items() if v is not None))


class MetricStore:
    """Cumulative histograms and monotonic sums, keyed by (metric name, sorted label pairs). Written and read on the
    event loop only (the turn's observers and the async GET /metrics): no lock."""

    def __init__(self) -> None:
        self.started_ns = time.time_ns()
        self.histograms: dict[tuple, Histogram] = {}
        self.sums: dict[tuple, int] = {}

    def observe(self, metric: str, value: float | None, **labels: Any) -> None:
        """One sample of a histogram metric (None or negative: the call did not report it)."""
        if value is None or value < 0:
            return
        key = _key(metric, labels)
        state = self.histograms.get(key)
        if state is None:
            state = self.histograms[key] = Histogram(BOUNDS[metric])
        state.add(float(value))

    def count(self, metric: str, amount: int = 1, **labels: Any) -> None:
        key = _key(metric, labels)
        self.sums[key] = self.sums.get(key, 0) + amount


__all__ = ["BOUNDS", "DESCRIPTIONS", "FIRST_TOKEN", "MetricStore", "TOKENS_PER_S", "TOOL_ERRORS", "TURN_DURATION"]
