"""
The OpenTelemetry export (engine/core/telemetry): off it imports nothing, without the SDK it says so and does nothing,
and a fake OTLP collector (an httpx MockTransport given to the monkeypatched make_client: no network) receives the
spans and the cumulative metrics in the OTLP/HTTP JSON encoding.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.core import telemetry
from engine.core.platform import http_client
from engine.core.telemetry import otlp_exporter as exporter_module
from engine.core.telemetry.otlp_exporter import FIRST_TOKEN, TOOL_ERRORS, TURN_DURATION, OtlpExporter, parse_headers
from engine.core.telemetry.otlp import SpanRecord, attributes

ROOT = Path(__file__).resolve().parents[4]


def settings_with(**values) -> SimpleNamespace:
    config = {"enabled": True, "otlp_endpoint": "http://127.0.0.1:4318", "service_name": "carlegid",
              "include_arguments": False, "timeout_s": 5, "headers_env_var": "CARLEGID_OTLP_HEADERS", **values}
    return SimpleNamespace(telemetry=SimpleNamespace(**config))


class FakeCollector:
    """An OTLP/HTTP collector behind an httpx MockTransport: records every POST (path, headers, JSON body)."""

    def __init__(self, status: int = 200):
        self.status = status
        self.posts: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.posts.append({"path": request.url.path, "headers": dict(request.headers),
                           "body": json.loads(request.content)})
        return httpx.Response(self.status, json={})

    def bodies(self, path: str) -> list[dict]:
        return [post["body"] for post in self.posts if post["path"] == path]


@pytest.fixture
def collector(monkeypatch):
    """make_client of the exporter monkeypatched: every client it builds talks to the fake collector."""
    fake = FakeCollector()

    def client(kind, pinned=False, **options):
        options["transport"] = httpx.MockTransport(fake.handler)
        return http_client.make_client(kind, pinned, **options)

    monkeypatch.setattr(exporter_module, "make_client", client)
    return fake


# --------------------------------------------------------------------------- #
# Off and not installed
# --------------------------------------------------------------------------- #

def test_off_imports_nothing_of_opentelemetry_and_attaches_nothing():
    code = (
        "import sys\n"
        "from types import SimpleNamespace\n"
        "from engine.core import telemetry\n"
        "from engine.agents.chat.turn_phases import loop_run\n"
        "from engine.agents.runs.turn_trace import TurnTrace\n"
        "assert telemetry.configure(SimpleNamespace(telemetry=SimpleNamespace(enabled=False))) is None\n"
        "assert telemetry.exporter() is None\n"
        "trace = TurnTrace(None, 'c1')\n"
        "trace.add_observer(SimpleNamespace(on_trace_call=lambda s: None, on_trace_event=lambda *a: None))\n"
        "trace.tool('read_file', {'path': 'a'}, True, 0.1, 10)\n"
        "assert trace._tool_observers == []\n"
        "loaded = sorted(m for m in sys.modules if m == 'opentelemetry' or m.startswith('opentelemetry.'))\n"
        "assert not loaded, loaded\n"
        "assert 'engine.core.telemetry.otlp_exporter' not in sys.modules\n"
        "print('ok')\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0 and "ok" in result.stdout, result.stderr[-2000:]


def test_enabled_without_the_sdk_reports_not_installed_and_does_nothing(monkeypatch):
    monkeypatch.setattr(telemetry, "sdk_installed", lambda: False)
    settings = settings_with()
    assert telemetry.status(settings)["state"] == telemetry.NOT_INSTALLED
    assert telemetry.configure(settings) is None and telemetry.exporter() is None

    from engine.maintenance.doctor_remote import telemetry_check
    row = telemetry_check(SimpleNamespace(settings=settings))
    assert row["status"] == "warn" and "opentelemetry-sdk" in row["hint"]


def test_status_states(monkeypatch):
    monkeypatch.setattr(telemetry, "sdk_installed", lambda: True)
    assert telemetry.status(SimpleNamespace())["state"] == telemetry.OFF
    assert telemetry.status(settings_with(enabled=False))["state"] == telemetry.OFF
    assert telemetry.status(settings_with(otlp_endpoint=""))["state"] == telemetry.NO_ENDPOINT
    # collector headers may carry a key: never in clear over the Internet
    assert telemetry.status(settings_with(otlp_endpoint="http://collector.example.com:4318"))["state"] == telemetry.BAD_ENDPOINT
    assert telemetry.status(settings_with(otlp_endpoint="https://collector.example.com"))["state"] == telemetry.ON
    assert telemetry.status(settings_with(otlp_endpoint="http://192.168.1.20:4318"))["state"] == telemetry.ON


def test_configure_with_the_sdk_builds_the_exporter(monkeypatch):
    monkeypatch.setattr(telemetry, "sdk_installed", lambda: True)
    monkeypatch.setattr(exporter_module, "sdk_parts",
                        lambda name: ({"service.name": name, "telemetry.sdk.name": "opentelemetry"},
                                      (lambda: "1" * 32, lambda: "2" * 16)))
    try:
        built = telemetry.configure(settings_with(otlp_endpoint="http://127.0.0.1:4318/"))
        assert built is telemetry.exporter() and built.endpoint == "http://127.0.0.1:4318"
        assert built.resource["service.name"] == "carlegid" and built.trace_id() == "1" * 32
    finally:
        telemetry.reset()


def test_the_real_sdk_gives_the_resource_and_the_ids():
    pytest.importorskip("opentelemetry.sdk")
    resource, (trace_id, span_id) = exporter_module.sdk_parts("carlegid-test")
    assert resource.get("service.name")                       # OTEL_SERVICE_NAME may override the given one
    assert len(trace_id()) == 32 and len(span_id()) == 16


# --------------------------------------------------------------------------- #
# Encoding and the fake collector
# --------------------------------------------------------------------------- #

def test_attributes_follow_the_otlp_json_mapping():
    encoded = {item["key"]: item["value"] for item in attributes({"a": True, "b": 3, "c": 0.5, "d": "x",
                                                                   "e": ["p", "q"], "f": None})}
    assert encoded == {"a": {"boolValue": True}, "b": {"intValue": "3"}, "c": {"doubleValue": 0.5},
                       "d": {"stringValue": "x"},
                       "e": {"arrayValue": {"values": [{"stringValue": "p"}, {"stringValue": "q"}]}}}


def test_parse_headers():
    assert parse_headers("api-key=abc%3D1, x-team = core,broken") == {"api-key": "abc=1", "x-team": "core"}
    assert parse_headers("") == {}


def test_fake_collector_receives_spans_and_cumulative_metrics(collector):
    exporter = OtlpExporter("http://127.0.0.1:4318", headers=lambda: "authorization=Bearer%20k1")
    root = SpanRecord("chat_turn", "a" * 32, "b" * 16, 1_000, 5_000, attributes={"carlegid.outcome": "finished"})
    child = SpanRecord("chat m", "a" * 32, "c" * 16, 1_500, 2_500, parent_id="b" * 16, error="boom")
    exporter.observe(TURN_DURATION, 4.2, model="m", outcome="finished")
    exporter.observe(TURN_DURATION, 0.7, model="m", outcome="finished")
    exporter.observe(FIRST_TOKEN, None, model="m")                 # not reported: no sample
    exporter.count(TOOL_ERRORS, tool="run_tests", denied=False)

    assert asyncio.run(exporter.export([root, child])) is True
    assert [post["path"] for post in collector.posts] == ["/v1/traces", "/v1/metrics"]
    assert collector.posts[0]["headers"]["authorization"] == "Bearer k1"
    spans = collector.bodies("/v1/traces")[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert spans[0]["traceId"] == "a" * 32 and "parentSpanId" not in spans[0]
    assert spans[0]["startTimeUnixNano"] == "1000" and spans[0]["status"] == {"code": 1}
    assert spans[1]["parentSpanId"] == "b" * 16 and spans[1]["status"] == {"code": 2, "message": "boom"}

    metrics = {m["name"]: m for m in collector.bodies("/v1/metrics")[0]["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
    assert FIRST_TOKEN not in metrics
    histogram = metrics[TURN_DURATION]["histogram"]
    assert histogram["aggregationTemporality"] == 2
    point = histogram["dataPoints"][0]
    assert point["count"] == "2" and abs(point["sum"] - 4.9) < 1e-9 and point["min"] == 0.7 and point["max"] == 4.2
    assert sum(int(n) for n in point["bucketCounts"]) == 2 and len(point["bucketCounts"]) == len(point["explicitBounds"]) + 1
    errors = metrics[TOOL_ERRORS]["sum"]
    assert errors["isMonotonic"] and errors["dataPoints"][0]["asInt"] == "1"

    # cumulative: the next export carries the totals since the start
    exporter.observe(TURN_DURATION, 1.0, model="m", outcome="finished")
    asyncio.run(exporter.export([]))
    last = collector.bodies("/v1/metrics")[-1]["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
    assert next(m for m in last if m["name"] == TURN_DURATION)["histogram"]["dataPoints"][0]["count"] == "3"


def test_a_refused_or_unreachable_collector_never_raises(monkeypatch, caplog):
    def refused(request):
        return httpx.Response(503)

    exporter = OtlpExporter("http://127.0.0.1:4318", transport=httpx.MockTransport(refused))
    assert asyncio.run(exporter.export([])) is False

    def broken(request):
        raise httpx.ConnectError("no collector", request=request)

    exporter = OtlpExporter("http://127.0.0.1:4318", transport=httpx.MockTransport(broken))
    assert asyncio.run(exporter.export([])) is False


def test_submit_runs_in_the_background(collector):
    exporter = OtlpExporter("http://127.0.0.1:4318")

    async def scenario():
        exporter.submit([SpanRecord("chat_turn", "a" * 32, "b" * 16, 1, 2)])
        await exporter.drain()

    asyncio.run(scenario())
    assert exporter.exported == 1 and collector.bodies("/v1/traces")
    exporter.submit([])                                       # no running loop: nothing, no error
