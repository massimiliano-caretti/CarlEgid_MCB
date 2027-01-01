"""
The OpenTelemetry trace of a chat turn (engine/agents/runs/turn_telemetry.py): the tree turn -> model calls -> tool
calls built from the turn trace's observers, no message text or arguments by default, redacted arguments on request
(never in a confidential chat), and two real ChatRunner turns exported to a fake collector.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.runs import turn_telemetry
from engine.agents.runs.turn_telemetry import TurnTelemetry, redacted_arguments
from engine.agents.runs.turn_trace import TurnTrace
from engine.core import telemetry
from engine.core.telemetry.otlp_exporter import TOOL_ERRORS, TURN_DURATION, OtlpExporter
from engine.llm.catalogue.model_registry import ModelInfo
from engine.security.privacy.sensitive import HEALTH, mark_sensitive
from tests.unit.llm.context.test_turn_prefix_extension import (MODEL, REQUEST, RecordingModel, debugging_script, drain,
                                                               make_project, offline, text_chunk, turn_request)

SECRET = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


class Collector:
    def __init__(self):
        self.posts: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.posts.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={})

    def spans(self) -> list[list[dict]]:
        """The spans of every exported trace (one per turn)."""
        return [body["resourceSpans"][0]["scopeSpans"][0]["spans"] for path, body in self.posts if path == "/v1/traces"]


def attrs(span: dict) -> dict:
    return {item["key"]: next(iter(item["value"].values())) for item in span["attributes"]}


def step(model="m", tool_calls=(), first=0.4, wall=2.0, prompt=1200, out=80):
    return {"kind": "step", "model": model, "num_ctx": 8192, "prompt_eval_count": prompt, "eval_count": out,
            "done_reason": "stop", "durations_ns": {"eval_duration": 1_000_000_000}, "first_token_s": first,
            "wall_s": wall, "content_chars": 42, "tool_calls": list(tool_calls), "error": ""}


@pytest.fixture
def exporter():
    collector = Collector()
    built = OtlpExporter("http://127.0.0.1:4318", transport=httpx.MockTransport(collector.handler))
    built.collector = collector
    return built


# --------------------------------------------------------------------------- #
# The tree and what it carries
# --------------------------------------------------------------------------- #

def test_turn_model_calls_and_tool_calls_form_one_tree_without_text(exporter):
    trace = TurnTrace(None, "chat-1")
    observer = TurnTelemetry(exporter, SimpleNamespace(conversation_id="chat-1"), "m", coding=True)
    trace.add_observer(observer)
    trace.record_call(model="m", options={"num_ctx": 8192}, messages=[{"role": "user", "content": "SECRET TEXT"}],
                      tools=None, final={"prompt_eval_count": 1200, "eval_count": 80, "eval_duration": 1_000_000_000,
                                         "done_reason": "stop"},
                      tool_calls=[{"name": "read_file"}], content="private answer", first_token_s=0.4, wall_s=2.0)
    trace.tool("read_file", {"path": "/home/someone/notes.txt", "token": SECRET}, True, 0.05, 300)
    trace.tool("run_tests", {"target": "tests"}, False, 1.5, 20)
    trace.record_call(model="m", options={}, messages=[], tools=None, final={"prompt_eval_count": 1300, "eval_count": 20},
                      first_token_s=0.2, wall_s=0.5)

    async def scenario():
        observer.finish("finished", 4.0)
        await exporter.drain()

    asyncio.run(scenario())
    (spans,) = exporter.collector.spans()
    root, first, read, tests, second = spans
    assert root["name"] == "chat_turn" and "parentSpanId" not in root
    assert {first["parentSpanId"], second["parentSpanId"]} == {root["spanId"]}
    assert read["parentSpanId"] == tests["parentSpanId"] == first["spanId"]       # tools under the step that asked
    assert attrs(first)["gen_ai.usage.input_tokens"] == "1200" and attrs(first)["carlegid.tokens_per_second"] == 80.0
    assert attrs(first)["gen_ai.request.model"] == "m" and attrs(read)["gen_ai.tool.name"] == "read_file"
    assert attrs(tests)["carlegid.tool.ok"] is False and tests["status"]["code"] == 2
    assert attrs(root)["carlegid.model_calls"] == "2" and attrs(root)["gen_ai.usage.output_tokens"] == "100"
    assert attrs(root)["carlegid.chat"] != "chat-1"                                  # the chat only as a hash
    exported = json.dumps(exporter.collector.posts)
    for private in ("SECRET TEXT", "private answer", "notes.txt", SECRET, "chat-1"):
        assert private not in exported                                               # no text, no arguments

    metrics = {m["name"]: m for path, body in exporter.collector.posts if path == "/v1/metrics"
               for m in body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
    assert metrics[TURN_DURATION]["histogram"]["dataPoints"][0]["count"] == "1"
    assert metrics[TOOL_ERRORS]["sum"]["dataPoints"][0]["asInt"] == "1"


def test_include_arguments_masks_secrets_and_the_home_folder(exporter):
    observer = TurnTelemetry(exporter, SimpleNamespace(conversation_id="chat-2"), "m", coding=False,
                             include_arguments=True)
    home = str(Path.home())
    observer.on_trace_tool({"name": "read_file", "arguments": {"path": f"{home}/project/a.py", "key": SECRET,
                                                               "text": "x" * 2000}, "ok": True, "duration_s": 0.1,
                            "output_chars": 10})
    shown = observer.spans[0].attributes["carlegid.tool.arguments"]
    assert SECRET not in shown and home not in shown and "~/project/a.py" in shown
    assert len(shown) <= turn_telemetry.MAX_ARGUMENT_CHARS + 1
    assert redacted_arguments({"p": "/x/y"}, home="/x") == '{"p": "~/y"}'


def test_a_confidential_chat_never_exports_arguments(exporter):
    context = SimpleNamespace(conversation_id="chat-confidential-telemetry")
    mark_sensitive(context, HEALTH, "report.pdf")
    observer = TurnTelemetry(exporter, context, "m", coding=False, include_arguments=True)
    observer.on_trace_tool({"name": "read_file", "arguments": {"path": "report.pdf"}, "ok": True, "duration_s": 0.1,
                            "output_chars": 10})
    shown = observer.spans[0].attributes
    assert "carlegid.tool.arguments" not in shown and shown["carlegid.tool.arguments_withheld"] == "confidential"


def test_start_is_none_when_the_export_is_off():
    telemetry.reset()
    assert turn_telemetry.start(SimpleNamespace(settings=None), None, "m", False) is None


# --------------------------------------------------------------------------- #
# Real turns through the ChatRunner
# --------------------------------------------------------------------------- #

def test_two_chat_runner_turns_are_exported_with_their_tool_calls(services, tmp_path, exporter, monkeypatch):
    from engine.agents.chat.runner import ChatRunner

    monkeypatch.setattr(telemetry, "_exporter", exporter)
    recorder = RecordingModel(debugging_script() + [text_chunk("It dropped the accented letters.")])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    project = make_project(tmp_path)
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(turn_request(cid, REQUEST)))
        second = await drain(runner.stream_turn(turn_request(cid, "Thanks. In one sentence, why did it fail?")))
        await exporter.drain()
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"] and events[-1]["type"] == "done"
    traces = exporter.collector.spans()
    assert len(traces) == 2                                                    # one trace per turn
    turn1 = traces[0]
    assert turn1[0]["name"] == "chat_turn" and attrs(turn1[0])["carlegid.coding"] is True
    tools = [attrs(s)["gen_ai.tool.name"] for s in turn1 if s["name"].startswith("execute_tool ")]
    assert {"run_tests", "read_file", "edit_file"} <= set(tools)
    steps = {s["spanId"] for s in turn1 if s["name"] == f"chat {MODEL}"}
    assert all(s["parentSpanId"] in steps for s in turn1 if s["name"].startswith("execute_tool "))
    assert len({s["traceId"] for s in turn1}) == 1 and traces[1][0]["traceId"] != turn1[0]["traceId"]
    assert REQUEST[:40] not in json.dumps(exporter.collector.posts)
