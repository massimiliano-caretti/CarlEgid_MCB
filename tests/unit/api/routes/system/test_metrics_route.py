"""
GET /metrics (engine/api/routes/system/metrics.py, telemetry.prometheus): off it answers 404; on, the Prometheus text
format 0.0.4 parses (one # HELP and # TYPE per family, cumulative buckets ending at +Inf, _sum/_count, counters with
_total, escaped label values) and carries the turn metrics and the in-memory gauges; only the owner reads it: a
request from the network without an account is refused by the network gate, a signed-in network user by
require_owner, an admin account from the network passes. A turn observer with only the metrics on records the metrics
and builds no span. After the turn metrics (whose names stay), every model call under vLLM's names and CarlEgid's own
under carlegid: names (engine/maintenance/metrics_export.py; tests/unit/maintenance/test_live_metrics.py).
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.agents.runs.turn_telemetry import TurnTelemetry
from engine.api.errors import install_error_handlers
from engine.api.network_gate import NetworkGateMiddleware
from engine.api.routes.system import metrics as metrics_route
from engine.core import telemetry
from engine.core.telemetry.metric_store import FIRST_TOKEN, TOOL_ERRORS, TURN_DURATION, MetricStore
from engine.core.telemetry.prometheus import (Gauge, escape_label_value, metric_name, number, render)
from engine.llm.speeds import inference_metrics

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
TOKENS = {"admin-token": {"id": "u1", "role": "admin"}, "user-token": {"id": "u2", "role": "user"}}

# One sample line of the 0.0.4 text format: name, optional {labels}, value
SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(?:[a-zA-Z_][a-zA-Z0-9_]*="(?:[^"\\\n]|\\[\\"n])*",?)*\})? '
                    r'(-?[0-9.e+-]+|\+Inf|-Inf|NaN)$')
LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\\n]|\\[\\"n])*)"')


def parse(text: str) -> tuple[dict[str, str], dict[str, str], list[tuple[str, dict[str, str], str]]]:
    """A strict reader of the exposition: ({family: type}, {family: help}, [(name, labels, value)])."""
    assert text.endswith("\n")
    types: dict[str, str] = {}
    helps: dict[str, str] = {}
    samples = []
    for line in text.splitlines():
        if line.startswith("# HELP "):
            name, _, description = line[7:].partition(" ")
            assert name not in helps, f"two HELP lines for {name}"
            helps[name] = description
        elif line.startswith("# TYPE "):
            name, _, kind = line[7:].partition(" ")
            assert name not in types and kind in {"counter", "gauge", "histogram", "summary", "untyped"}
            types[name] = kind
        else:
            match = SAMPLE.match(line)
            assert match, f"not a sample line: {line!r}"
            labels = {k: v.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
                      for k, v in LABEL.findall(match.group(2) or "")}
            samples.append((match.group(1), labels, match.group(3)))
    for name, _, _ in samples:                                    # every sample belongs to a declared family
        family = re.sub(r"_(bucket|sum|count)$", "", name)
        assert name in types or types.get(family) == "histogram", name
    return types, helps, samples


# --------------------------------------------------------------------------- #
# The text format
# --------------------------------------------------------------------------- #

def test_names_follow_the_prometheus_conventions():
    assert metric_name(TURN_DURATION, "s") == "carlegid_turn_duration_seconds"
    assert metric_name("carlegid.model.tokens_per_second", "{token}/s") == "carlegid_model_tokens_per_second"
    assert metric_name(TOOL_ERRORS, "{call}", counter=True) == "carlegid_tool_errors_total"
    assert metric_name("9.lives", "") == "_9_lives"
    assert number(1.0) == "1" and number(0.25) == "0.25" and number(float("inf")) == "+Inf" and number(3) == "3"


def test_label_values_are_escaped():
    assert escape_label_value('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
    assert escape_label_value(True) == "true" and escape_label_value(False) == "false"


def test_the_exposition_parses_with_histograms_counters_and_gauges():
    store = MetricStore()
    store.observe(TURN_DURATION, 4.2, model='qwen"3\\x\nnew', outcome="finished")
    store.observe(TURN_DURATION, 0.7, model='qwen"3\\x\nnew', outcome="finished")
    store.observe(TURN_DURATION, 5000, model="m", outcome="error")          # above every bound: only +Inf
    store.observe(FIRST_TOKEN, None, model="m")                               # not reported: no sample
    store.count(TOOL_ERRORS, tool="run_tests", denied=False)
    store.count(TOOL_ERRORS, tool="run_tests", denied=False)
    text = render(store, [Gauge("carlegid_chat_turns_running", "Chat turns in progress", 2)])
    types, helps, samples = parse(text)

    assert types == {"carlegid_turn_duration_seconds": "histogram", "carlegid_tool_errors_total": "counter",
                     "carlegid_chat_turns_running": "gauge"}
    assert helps["carlegid_turn_duration_seconds"] == "Duration of a chat turn"
    assert "carlegid_model_time_to_first_token_seconds" not in text

    odd = {"model": 'qwen"3\\x\nnew', "outcome": "finished"}
    buckets = [(labels["le"], int(value)) for name, labels, value in samples
               if name == "carlegid_turn_duration_seconds_bucket"
               and {k: v for k, v in labels.items() if k != "le"} == odd]
    assert buckets[-1] == ("+Inf", 2) and [n for _, n in buckets] == sorted(n for _, n in buckets)   # cumulative
    assert dict(buckets)["0.5"] == 0 and dict(buckets)["1"] == 1 and dict(buckets)["5"] == 2
    values = {(name, tuple(sorted(labels.items()))): value for name, labels, value in samples}
    assert values[("carlegid_turn_duration_seconds_count", tuple(sorted(odd.items())))] == "2"
    assert abs(float(values[("carlegid_turn_duration_seconds_sum", tuple(sorted(odd.items())))]) - 4.9) < 1e-9
    big = (("model", "m"), ("outcome", "error"))
    assert values[("carlegid_turn_duration_seconds_bucket", tuple(sorted(big + (("le", "1800"),))))] == "0"
    assert values[("carlegid_turn_duration_seconds_bucket", tuple(sorted(big + (("le", "+Inf"),))))] == "1"
    assert values[("carlegid_tool_errors_total", (("denied", "false"), ("tool", "run_tests")))] == "2"
    assert values[("carlegid_chat_turns_running", ())] == "2"


def test_an_empty_store_gives_an_empty_body():
    assert render(MetricStore()) == "" and render(None) == ""


# --------------------------------------------------------------------------- #
# Metrics only: the turn observer
# --------------------------------------------------------------------------- #

def test_with_only_the_metrics_on_a_turn_records_metrics_and_no_span(monkeypatch):
    monkeypatch.setattr(telemetry, "sdk_installed", lambda: False)
    settings = SimpleNamespace(telemetry=SimpleNamespace(enabled=False, prometheus=True))
    try:
        assert telemetry.configure(settings) is None and telemetry.exporter() is None
        store = telemetry.metrics()
        assert isinstance(store, MetricStore) and telemetry.active()
        observer = TurnTelemetry(None, SimpleNamespace(conversation_id="c"), "m", coding=False, metrics=store)
        observer.on_trace_call({"kind": "step", "model": "m", "eval_count": 10, "first_token_s": 0.3, "wall_s": 1.3})
        observer.on_trace_tool({"name": "edit_file", "ok": False, "denied": True, "duration_s": 0.1})
        observer.finish("finished", 2.0)
        assert observer.spans == []
        assert store.histograms[(TURN_DURATION, (("model", "m"), ("outcome", "finished")))].count == 1
        assert store.histograms[(FIRST_TOKEN, (("model", "m"),))].count == 1
        assert store.sums[(TOOL_ERRORS, (("denied", True), ("tool", "edit_file")))] == 1
    finally:
        telemetry.reset()
    assert not telemetry.active()


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #

class NoMachine:
    """No GPU and no psutil reading: the route's machine part stays unknown (and nvidia-smi is never run)."""

    async def gpus(self):
        return None

    async def system(self):
        return {"machine": None, "processes": None, "uptime_s": None}


@pytest.fixture(autouse=True)
def fresh_inference_metrics():
    inference_metrics.reset()
    yield
    inference_metrics.reset()


def make_app(prometheus: bool) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(metrics_route.router)
    app.add_middleware(NetworkGateMiddleware, interface_port=8781, lan_access=True)
    app.state.services = SimpleNamespace(
        settings=SimpleNamespace(telemetry=SimpleNamespace(enabled=False, prometheus=prometheus)),
        users=SimpleNamespace(user_for_token=lambda token: TOKENS.get(token or "")),
        ollama=SimpleNamespace(gpu=SimpleNamespace(queued_generations=1)))
    app.state.chat_runner = SimpleNamespace(active_conversations=lambda: ["c1", "c2"], _slot_waiting={"c3"})
    app.state.machine_sampler = NoMachine()
    return app


@pytest.fixture
def recorded():
    store = MetricStore()
    store.observe(TURN_DURATION, 3.0, model="m", outcome="finished")
    store.count(TOOL_ERRORS, tool="run_tests", denied=False)
    previous = telemetry._metrics
    telemetry._metrics = store
    yield store
    telemetry._metrics = previous


def test_off_answers_404(recorded):
    response = TestClient(make_app(prometheus=False), client=LOCAL).get("/metrics")
    assert response.status_code == 404
    assert "carlegid_" not in response.text


def test_on_answers_the_owner_on_this_computer_in_the_text_format(recorded):
    response = TestClient(make_app(prometheus=True), client=LOCAL).get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    types, _, samples = parse(response.text)
    assert types["carlegid_turn_duration_seconds"] == "histogram" and types["carlegid_tool_errors_total"] == "counter"
    gauges = {name: value for name, labels, value in samples if types.get(name) == "gauge"
              and name.startswith("carlegid_")}
    assert gauges == {"carlegid_chat_turns_running": "2", "carlegid_chat_turns_waiting": "1",
                      "carlegid_gpu_generations_queued": "1", "carlegid_gpu_admission_waiters": "0"}


def test_on_without_a_metric_store_still_answers_the_gauges():
    previous = telemetry._metrics
    telemetry._metrics = None
    try:
        response = TestClient(make_app(prometheus=True), client=LOCAL).get("/metrics")
    finally:
        telemetry._metrics = previous
    types, _, _ = parse(response.text)
    assert set(types.values()) == {"gauge"}


def test_every_model_call_follows_under_vllm_s_names(recorded):
    call = inference_metrics.metrics().begin("qwen3:8b", "chat", True, 4096)
    call.piece()
    call.final = {"prompt_eval_count": 120, "eval_count": 1, "prompt_cached_tokens": 100}
    call.end("ollama")
    response = TestClient(make_app(prometheus=True), client=LOCAL).get("/metrics")
    types, _, samples = parse(response.text)
    assert types["carlegid_turn_duration_seconds"] == "histogram"                     # the older names stay
    assert types["vllm:time_to_first_token_seconds"] == "histogram" and types["vllm:prompt_tokens_total"] == "counter"
    assert response.text.index("carlegid_turn_duration_seconds") < response.text.index("vllm:")
    hits = [(labels, value) for name, labels, value in samples if name == "vllm:prefix_cache_hits_total"]
    assert hits == [({"engine": "ollama", "model_name": "qwen3:8b"}, "100")]
    assert "carlegid:gpu_utilization_percent" not in types and "carlegid:cpu_percent" not in types   # unknown


def test_the_network_is_refused_unless_an_admin_account_asks(recorded):
    lan = TestClient(make_app(prometheus=True), client=LAN)
    assert lan.get("/metrics").status_code == 401                                       # no account: the gate
    assert lan.get("/metrics", headers={"Authorization": "Bearer user-token"}).status_code == 403   # require_owner
    admin = lan.get("/metrics", headers={"Authorization": "Bearer admin-token"})
    assert admin.status_code == 200 and "carlegid_turn_duration_seconds_count" in admin.text
    public = TestClient(make_app(prometheus=True), client=("8.8.8.8", 50002))
    assert public.get("/metrics", headers={"Authorization": "Bearer admin-token"}).status_code == 403


def test_the_route_is_mounted_and_owner_only():
    from engine.api.dependencies import require_owner
    from engine.app.features import ROUTERS

    assert ("core", "engine.api.routes.system.metrics:router") in ROUTERS
    assert any(getattr(d, "dependency", None) is require_owner for d in metrics_route.router.dependencies)


def test_the_setting_is_off_by_default():
    from engine.core.settings import TelemetrySettings

    assert TelemetrySettings().prometheus is False
