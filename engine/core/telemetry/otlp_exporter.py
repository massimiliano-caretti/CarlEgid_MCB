"""
The OTLP/HTTP exporter of the chat turns (built by engine/core/telemetry.configure only when the export runs).

One export per finished turn: its spans (POST <endpoint>/v1/traces) and the cumulative metrics (POST
<endpoint>/v1/metrics), sent in the background through the engine's HTTP client policy (AR-20: make_client("online");
the official OTLP exporters send through requests / grpc, outside it). The opentelemetry SDK gives the resource (its
detectors and the OTEL_SERVICE_NAME / OTEL_RESOURCE_ATTRIBUTES environment) and the trace and span ids. A failed
export is logged once per kind of failure and dropped: telemetry never slows or breaks a turn.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import Any, Callable
from urllib.parse import unquote

import httpx

from engine.core.platform.http_client import make_client
from engine.core.telemetry.otlp import Histogram, SpanRecord, metrics_payload, traces_payload

logger = logging.getLogger(__name__)

# The metrics: name -> (unit, description); the histograms' explicit bucket bounds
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
MAX_PENDING = 8                           # exports in flight at most (a slow collector drops the newer ones)


def sdk_parts(service_name: str) -> tuple[dict[str, Any], tuple[Callable[[], str], Callable[[], str]]]:
    """The SDK's resource attributes and its id generator (imported here only: the export is on)."""
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace.id_generator import RandomIdGenerator

    generator = RandomIdGenerator()
    resource = dict(Resource.create({"service.name": service_name}).attributes)
    return resource, (lambda: format(generator.generate_trace_id(), "032x"),
                      lambda: format(generator.generate_span_id(), "016x"))


def parse_headers(text: str) -> dict[str, str]:
    """OTEL_EXPORTER_OTLP_HEADERS format: "name=value,name=value" (values URL-encoded); malformed parts are skipped."""
    headers: dict[str, str] = {}
    for part in (text or "").split(","):
        name, sep, value = part.partition("=")
        if sep and name.strip():
            headers[unquote(name.strip())] = unquote(value.strip())
    return headers


class OtlpExporter:
    def __init__(self, endpoint: str, *, resource: dict[str, Any] | None = None,
                 ids: tuple[Callable[[], str], Callable[[], str]] | None = None,
                 headers: Callable[[], str] | None = None, timeout_s: float = 10,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.endpoint = endpoint.rstrip("/")
        self.resource = dict(resource or {"service.name": "carlegid"})
        self._trace_id, self._span_id = ids or (lambda: secrets.token_hex(16), lambda: secrets.token_hex(8))
        self._headers = headers
        self._timeout = httpx.Timeout(timeout_s, connect=min(5.0, timeout_s))
        self._transport = transport                     # tests: a fake collector
        self._started_ns = time.time_ns()
        self._histograms: dict[tuple, Histogram] = {}
        self._sums: dict[tuple, int] = {}
        self._pending: set[asyncio.Task] = set()
        self._warned: set[str] = set()
        self.exported = 0

    # ------------------------------------------------------------------ ids and metrics
    def trace_id(self) -> str:
        return self._trace_id()

    def span_id(self) -> str:
        return self._span_id()

    def observe(self, metric: str, value: float | None, **labels: Any) -> None:
        """One sample of a histogram metric (None: the call did not report it)."""
        if value is None or value < 0:
            return
        key = (metric, tuple(sorted((k, v) for k, v in labels.items() if v is not None)))
        state = self._histograms.get(key)
        if state is None:
            state = self._histograms[key] = Histogram(BOUNDS[metric])
        state.add(float(value))

    def count(self, metric: str, amount: int = 1, **labels: Any) -> None:
        key = (metric, tuple(sorted((k, v) for k, v in labels.items() if v is not None)))
        self._sums[key] = self._sums.get(key, 0) + amount

    # ------------------------------------------------------------------ export
    def submit(self, spans: list[SpanRecord]) -> None:
        """Export in the background (a turn never waits for the collector)."""
        if len(self._pending) >= MAX_PENDING:
            self._warn("busy", "Telemetry export skipped: %d exports still in flight", len(self._pending))
            return
        try:
            task = asyncio.get_running_loop().create_task(self.export(spans))
        except RuntimeError:                            # no running loop (a script): nothing exported
            return
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def export(self, spans: list[SpanRecord]) -> bool:
        """POSTs the spans and the metrics. True when both were accepted. Never raises."""
        bodies = [("/v1/traces", traces_payload(self.resource, spans))] if spans else []
        bodies.append(("/v1/metrics", metrics_payload(self.resource, self._histograms, self._sums, DESCRIPTIONS,
                                                      self._started_ns, time.time_ns())))
        headers = {"Content-Type": "application/json"}
        try:
            headers.update(parse_headers(self._headers() if self._headers else ""))
        except Exception as exc:                        # an unreadable secret: exported without it
            self._warn("headers", "Telemetry headers not read: %s", exc)
        options = {"transport": self._transport} if self._transport is not None else {}
        ok = True
        try:
            async with make_client("online", timeout=self._timeout, headers=headers, **options) as client:
                for path, body in bodies:
                    response = await client.post(self.endpoint + path, json=body)
                    if response.status_code >= 300:
                        ok = False
                        self._warn(f"status{response.status_code}", "Telemetry export refused by %s%s: %s",
                                   self.endpoint, path, response.status_code)
        except httpx.HTTPError as exc:
            self._warn(type(exc).__name__, "Telemetry export to %s failed: %s", self.endpoint, exc)
            return False
        if ok:
            self.exported += 1
        return ok

    async def drain(self) -> None:
        """Waits for the exports in flight (tests, shutdown)."""
        if self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)

    def _warn(self, kind: str, message: str, *args: Any) -> None:
        if kind not in self._warned:
            self._warned.add(kind)
            logger.warning(message, *args)
        else:
            logger.debug(message, *args)


__all__ = ["BOUNDS", "DESCRIPTIONS", "FIRST_TOKEN", "OtlpExporter", "TOKENS_PER_S", "TOOL_ERRORS", "TURN_DURATION",
           "parse_headers", "sdk_parts"]
