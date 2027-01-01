"""
The OTLP/HTTP JSON encoding (the protobuf JSON mapping of opentelemetry-proto: camelCase keys, hex ids, 64-bit integers
as strings) of the spans and metrics the exporter sends. Pure: data in, dicts out.

    SpanRecord                      one finished span (ids in hex, times in nanoseconds since the epoch)
    traces_payload(resource, spans) the body of POST /v1/traces
    metrics_payload(resource, points, start_ns, now_ns)
                                    the body of POST /v1/metrics: cumulative histograms and monotonic sums
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCOPE = {"name": "carlegid"}
KIND_INTERNAL, KIND_CLIENT = 1, 3
STATUS_OK, STATUS_ERROR = 1, 2
CUMULATIVE = 2                            # AGGREGATION_TEMPORALITY_CUMULATIVE


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #

@dataclass
class SpanRecord:
    name: str
    trace_id: str
    span_id: str
    start_ns: int
    end_ns: int
    parent_id: str = ""
    kind: int = KIND_INTERNAL
    attributes: dict[str, Any] = field(default_factory=dict)
    error: str = ""                       # set: the span's status is ERROR with this message


@dataclass
class Histogram:
    """A cumulative histogram of one metric and attribute set (explicit bounds)."""
    bounds: tuple[float, ...]
    count: int = 0
    total: float = 0.0
    low: float | None = None
    high: float | None = None
    buckets: list[int] = field(default_factory=list)

    def add(self, value: float) -> None:
        if not self.buckets:
            self.buckets = [0] * (len(self.bounds) + 1)
        index = next((i for i, bound in enumerate(self.bounds) if value <= bound), len(self.bounds))
        self.buckets[index] += 1
        self.count += 1
        self.total += value
        self.low = value if self.low is None else min(self.low, value)
        self.high = value if self.high is None else max(self.high, value)


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #

def any_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [any_value(item) for item in value]}}
    return {"stringValue": str(value)}


def attributes(values: dict[str, Any]) -> list[dict[str, Any]]:
    """Key-value list; None values are left out (an attribute the call did not report)."""
    return [{"key": key, "value": any_value(value)} for key, value in values.items() if value is not None]


def _resource(resource: dict[str, Any]) -> dict[str, Any]:
    return {"attributes": attributes(resource)}


# --------------------------------------------------------------------------- #
# Payloads
# --------------------------------------------------------------------------- #

def encode_span(span: SpanRecord) -> dict[str, Any]:
    encoded: dict[str, Any] = {"traceId": span.trace_id, "spanId": span.span_id, "name": span.name, "kind": span.kind,
                               "startTimeUnixNano": str(span.start_ns), "endTimeUnixNano": str(max(span.end_ns, span.start_ns)),
                               "attributes": attributes(span.attributes),
                               "status": {"code": STATUS_ERROR, "message": span.error} if span.error else {"code": STATUS_OK}}
    if span.parent_id:
        encoded["parentSpanId"] = span.parent_id
    return encoded


def traces_payload(resource: dict[str, Any], spans: list[SpanRecord]) -> dict[str, Any]:
    return {"resourceSpans": [{"resource": _resource(resource),
                               "scopeSpans": [{"scope": SCOPE, "spans": [encode_span(span) for span in spans]}]}]}


def metrics_payload(resource: dict[str, Any], histograms: dict[tuple, Histogram], sums: dict[tuple, int],
                    descriptions: dict[str, tuple[str, str]], start_ns: int, now_ns: int) -> dict[str, Any]:
    """
    histograms / sums: {(metric name, ((attribute, value), ...)): state}; descriptions: {name: (unit, description)}.
    Cumulative since start_ns (the engine's start), so any backend (Prometheus through a collector) reads them.
    """
    times = {"startTimeUnixNano": str(start_ns), "timeUnixNano": str(now_ns)}
    grouped: dict[str, dict[str, Any]] = {}
    for (name, labels), state in histograms.items():
        metric = grouped.setdefault(name, _metric(name, descriptions, "histogram"))
        metric["histogram"]["dataPoints"].append({
            "attributes": attributes(dict(labels)), **times, "count": str(state.count), "sum": state.total,
            "bucketCounts": [str(n) for n in state.buckets], "explicitBounds": list(state.bounds),
            **({"min": state.low, "max": state.high} if state.count else {})})
    for (name, labels), value in sums.items():
        metric = grouped.setdefault(name, _metric(name, descriptions, "sum"))
        metric["sum"]["dataPoints"].append({"attributes": attributes(dict(labels)), **times, "asInt": str(value)})
    return {"resourceMetrics": [{"resource": _resource(resource),
                                 "scopeMetrics": [{"scope": SCOPE, "metrics": list(grouped.values())}]}]}


def _metric(name: str, descriptions: dict[str, tuple[str, str]], kind: str) -> dict[str, Any]:
    unit, description = descriptions.get(name, ("", ""))
    body: dict[str, Any] = {"aggregationTemporality": CUMULATIVE, "dataPoints": []}
    if kind == "sum":
        body["isMonotonic"] = True
    return {"name": name, "unit": unit, "description": description, kind: body}


__all__ = ["CUMULATIVE", "Histogram", "KIND_CLIENT", "KIND_INTERNAL", "STATUS_ERROR", "STATUS_OK", "SpanRecord",
           "any_value", "attributes", "encode_span", "metrics_payload", "traces_payload"]
