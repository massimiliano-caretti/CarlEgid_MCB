"""
The API monitor's probe (UNS-21): a pure ASGI middleware around every /v1 request (chat completions, responses,
messages, completions, embeddings, images, audio, models) that fills one monitor.V1Record. It never keeps a body: it
looks at the bytes as they pass and keeps only

  model        the request's "model" string (the route's own request.state.v1_model when it sets one: a form)
  status       of http.response.start; stream = text/event-stream
  ttft_ms      a stream's first chunk carrying text ("content" / "text" / "delta" / "thinking" / "arguments" with a
               non-empty string value), from the request's start
  total_ms     to the end of the response
  tokens       request.state.v1_tokens when the route set them (v1_shapes.note_usage), else the last
               prompt_tokens / input_tokens and completion_tokens / output_tokens numbers the JSON or the stream carried
  error        an error line of at most monitor.ERROR_CHARS: the error body's message, a streamed {"error": ...}
               event, or the exception's type

Requests outside /v1, and every request while the log is off (monitor_size 0), pass through untouched. The probe
costs a few microseconds per request (tests/unit/api/compat/test_v1_monitor.py measures it).

The live metrics (engine/llm/speeds/inference_metrics.py): the probe tags the model calls the request makes with its
client (call_metering.API_CLIENT). A generation request no call measured was forwarded as it is (to llama-server, or
to Ollama's OpenAI endpoint): the probe records it there itself, with llama-server's "timings" when its answer carried
them (cache_n, prompt_n, prompt_ms, predicted_n, predicted_ms, draft_n, draft_n_accepted).
"""

from __future__ import annotations

import re
import time
from typing import Any

from engine.api.compat.monitor import ERROR_CHARS, FIELD_CHARS, RequestLog, V1Record
from engine.llm.backends.call_metering import API_CLIENT, ApiTag
from engine.llm.speeds import inference_metrics

PREFIX = "/v1/"
MODEL = re.compile(rb'(?<!\\)"model"\s*:\s*"((?:[^"\\]|\\.){1,120})"')
TEXT = re.compile(rb'(?<!\\)"(?:content|text|delta|thinking|reasoning_content|arguments|partial_json)"\s*:\s*"(?!")')
PROMPT_TOKENS = re.compile(rb'"(?:prompt_tokens|input_tokens)"\s*:\s*(\d+)')
COMPLETION_TOKENS = re.compile(rb'"(?:completion_tokens|output_tokens)"\s*:\s*(\d+)')
ERROR_EVENT = re.compile(rb'(?<!\\)"error"\s*:\s*[{"]')
MESSAGE = re.compile(rb'"(?:message|detail)"\s*:\s*"((?:[^"\\]|\\.){1,400})"')
TIMING = re.compile(rb'"(cache_n|prompt_n|prompt_ms|predicted_n|predicted_ms|draft_n|draft_n_accepted)"\s*:\s*'
                    rb'(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)')
SCAN_BYTES = 256 * 1024              # a larger JSON body is scanned on its last TAIL_BYTES only
TAIL_BYTES = 8 * 1024
GENERATIONS = ("/chat/completions", "/completions", "/messages", "/responses")   # forwarded: the live metrics
AGENT_MODEL = "carlegid"             # the agent's calls are measured as model calls (common.AGENT_MODEL_ID)


def _text(raw: bytes, limit: int) -> str:
    return raw.decode("utf-8", errors="replace").replace('\\"', '"')[:limit]


def _client(headers: list) -> str:
    for name, value in headers:
        if name == b"user-agent":
            return value.decode("latin-1").split("(", 1)[0].strip()[:60]
    return ""


def _caller(scope: dict) -> str:
    caller = (scope.get("state") or {}).get("api_caller")
    if caller is not None:
        return f"key {str(getattr(caller, 'key_id', ''))[:8]}"
    from engine.core.platform.network import is_this_computer

    host = (scope.get("client") or ("", 0))[0]
    return "local" if is_this_computer(host) else "network"


class _Probe:
    __slots__ = ("record", "begun", "model", "json", "text_seen", "prompt", "completion", "timings", "engine")

    def __init__(self, scope: dict) -> None:
        self.begun = time.perf_counter()
        self.record = V1Record(started=time.time(), endpoint=f"{scope.get('method', '')} {scope['path'][:80]}",
                               client=_client(scope.get("headers") or []))
        self.model = ""
        self.json = self.text_seen = False
        self.prompt = self.completion = None
        self.timings: dict[str, float] = {}
        self.engine = ""

    def request_body(self, body: bytes) -> None:
        if not self.model and b'"model"' in body:
            found = MODEL.search(body)
            if found:
                self.model = _text(found.group(1), FIELD_CHARS)

    def response_start(self, message: dict) -> None:
        self.record.status = int(message.get("status") or 0)
        content_type = next((value for name, value in message.get("headers") or [] if name == b"content-type"), b"")
        self.record.stream = content_type.startswith(b"text/event-stream")
        self.json = b"json" in content_type

    def response_body(self, body: bytes) -> None:
        if not body:
            return
        record = self.record
        if record.stream:
            if not self.text_seen and TEXT.search(body):
                self.text_seen = True
                record.ttft_ms = round((time.perf_counter() - self.begun) * 1000, 1)
            if not record.error and b'"error"' in body and ERROR_EVENT.search(body):
                found = MESSAGE.search(body)
                record.error = _text(found.group(1), ERROR_CHARS) if found else "error event"
        elif not self.json:
            return
        scanned = body if len(body) <= SCAN_BYTES else body[-TAIL_BYTES:]
        if b'"timings"' in scanned:                  # llama-server's own figures of the request
            self.engine = "llama-server"
            self.timings.update((key.decode(), float(value)) for key, value in TIMING.findall(scanned))
        elif not self.engine and b"fp_ollama" in scanned:
            self.engine = "ollama"
        if b"_tokens" in scanned:
            prompt = PROMPT_TOKENS.findall(scanned)
            completion = COMPLETION_TOKENS.findall(scanned)
            self.prompt = int(prompt[-1]) if prompt else self.prompt
            self.completion = int(completion[-1]) if completion else self.completion
        if record.status >= 400 and not record.error:
            found = MESSAGE.search(body[:TAIL_BYTES])
            record.error = _text(found.group(1), ERROR_CHARS) if found else f"HTTP {record.status}"

    def finish(self, scope: dict, failure: BaseException | None) -> V1Record:
        record = self.record
        record.total_ms = round((time.perf_counter() - self.begun) * 1000, 1)
        state = scope.get("state") or {}
        record.model = str(state.get("v1_model") or self.model)[:FIELD_CHARS]
        record.caller = _caller(scope)
        tokens = state.get("v1_tokens")
        record.prompt_tokens, record.completion_tokens = tokens if tokens else (self.prompt, self.completion)
        if failure is not None:
            record.status = record.status or 500
            record.error = record.error or type(failure).__name__
        elif record.status >= 400 and not record.error:
            record.error = f"HTTP {record.status}"
        return record


class V1MonitorMiddleware:
    def __init__(self, app: Any, log: RequestLog) -> None:
        self.app = app
        self.log = log

    async def __call__(self, scope: dict, receive, send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(PREFIX) or not self.log.enabled:
            await self.app(scope, receive, send)
            return
        probe = _Probe(scope)

        async def probed_receive():
            message = await receive()
            if message["type"] == "http.request":
                probe.request_body(message.get("body") or b"")
            return message

        async def probed_send(message):
            kind = message["type"]
            if kind == "http.response.body":
                probe.response_body(message.get("body") or b"")
            elif kind == "http.response.start":
                probe.response_start(message)
            await send(message)

        failure, tag = None, ApiTag(probe.record.client)
        token = API_CLIENT.set(tag)
        try:
            await self.app(scope, probed_receive, probed_send)
        except BaseException as exc:            # recorded, then raised as before (cancellations included)
            failure = exc
            raise
        finally:
            API_CLIENT.reset(token)
            record = probe.finish(scope, failure)
            self.log.add(record)
            if not tag.metered:
                forwarded(record, probe)


def forwarded(record: V1Record, probe: _Probe) -> None:
    """A generation request no model call measured: forwarded as it is, so recorded here (the live metrics)."""
    if not record.endpoint.startswith("POST") or not record.endpoint.endswith(GENERATIONS) or not record.model \
            or record.model == AGENT_MODEL:
        return
    status = "error" if record.status >= 400 or record.error else "ok"
    inference_metrics.metrics().add_forwarded(
        started=record.started, client=record.client, model=record.model, engine=probe.engine or "unknown",
        stream=record.stream, status=status, error=record.error, ttft_ms=record.ttft_ms, total_ms=record.total_ms,
        prompt=record.prompt_tokens, completion=record.completion_tokens, timings=probe.timings)
