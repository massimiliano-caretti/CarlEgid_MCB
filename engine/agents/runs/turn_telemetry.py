"""
The OpenTelemetry trace of one chat turn (telemetry.enabled; engine/core/telemetry), built from the recorders the turn
already has: an observer of the turn trace (engine/agents/runs/turn_trace.py) gets every model call and tool call as
it ends, and finish() sends the whole tree when the turn is over.

    chat_turn                       the turn: model, coding or not, outcome, steps, token totals
      chat <model>                  each model call: kind (step, analysis...), tokens in / out, time to first token,
                                    tokens/s, finish reason, the names of the tools it asked for
        execute_tool <name>         each tool call, under the step that asked for it: ok / denied, output size

No message text, no tool output and, by default, no argument leaves the computer; telemetry.include_arguments adds a
tool call's arguments with secrets masked, the home folder as "~" and cut to MAX_ARGUMENT_CHARS, never in a chat
marked confidential. The chat appears only as a hash. The metrics (turn duration, time to first token, tokens/s,
tool errors) are recorded at the same points, into the metric store the Prometheus endpoint reads too (GET /metrics,
telemetry.prometheus): with only that on, no span is built and only the metrics are recorded. start(...) returns None
when both are off: nothing is attached.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from engine.core import telemetry
from engine.core.service_views import SettingsView
from engine.core.telemetry.metric_store import FIRST_TOKEN, TOKENS_PER_S, TOOL_ERRORS, TURN_DURATION
from engine.core.telemetry.otlp import KIND_CLIENT, SpanRecord

logger = logging.getLogger(__name__)

MAX_ARGUMENT_CHARS = 400
ERROR_OUTCOMES = {"error"}


def start(services: SettingsView, tool_context: Any, model_name: str, coding: bool) -> "TurnTelemetry | None":
    """The observer of this turn, or None when the export and the metrics are off (the only cost of a turn then)."""
    exporter, store = telemetry.exporter(), telemetry.metrics()
    from engine.storage.temporary_chat import keeps_nothing
    if (exporter is None and store is None) or keeps_nothing():     # a temporary chat's turn is never recorded
        return None
    config = getattr(getattr(services, "settings", None), "telemetry", None)
    return TurnTelemetry(exporter, tool_context, model_name, coding,
                         include_arguments=bool(getattr(config, "include_arguments", False)), metrics=store)


def redacted_arguments(arguments: Any, home: str | None = None) -> str:
    """The arguments as JSON with the secrets masked, the home folder as "~", cut to MAX_ARGUMENT_CHARS."""
    from engine.coding.verification.security.secret_scan import mask_secrets

    text, _ = mask_secrets(json.dumps(arguments, ensure_ascii=False, default=str))
    home = str(Path.home()) if home is None else home
    if home and len(home) > 1:
        text = text.replace(home, "~")
    return text if len(text) <= MAX_ARGUMENT_CHARS else text[:MAX_ARGUMENT_CHARS] + "…"


def _tokens_per_s(summary: dict) -> float | None:
    """Ollama's eval_duration when reported, else the streamed part of the call (a remote backend)."""
    produced = int(summary.get("eval_count") or 0)
    if produced <= 0:
        return None
    eval_ns = (summary.get("durations_ns") or {}).get("eval_duration")
    if eval_ns:
        return round(produced / (eval_ns / 1e9), 2)
    wall, first = summary.get("wall_s"), summary.get("first_token_s")
    streamed = (wall or 0) - (first or 0)
    return round(produced / streamed, 2) if streamed > 0 else None


class TurnTelemetry:
    """Observer of one turn's trace (on_trace_call / on_trace_tool / on_trace_event): spans (exporter given) and
    metrics (into `metrics`, else the exporter's store)."""

    def __init__(self, exporter: Any, tool_context: Any, model_name: str, coding: bool, include_arguments: bool = False,
                 metrics: Any = None):
        self._exporter = exporter
        self._metrics = metrics if metrics is not None else exporter.metrics
        self._context = tool_context
        self._model = model_name
        self._coding = coding
        self._include_arguments = include_arguments
        self.trace_id = exporter.trace_id() if exporter is not None else ""
        self.root_id = exporter.span_id() if exporter is not None else ""
        self.spans: list[SpanRecord] = []
        self._last_step: str = ""                   # the span of the step whose tool calls run now
        self._totals = {"input": 0, "output": 0, "calls": 0, "tools": 0}
        self._finished = False

    # ------------------------------------------------------------------ the trace's observer
    def on_trace_call(self, summary: dict) -> None:
        end = time.time_ns()
        wall = summary.get("wall_s") or 0
        model = str(summary.get("model") or self._model)
        kind = str(summary.get("kind") or "step")
        speed = _tokens_per_s(summary)
        self._metrics.observe(FIRST_TOKEN, summary.get("first_token_s"), model=model)
        self._metrics.observe(TOKENS_PER_S, speed, model=model)
        if self._exporter is None:                      # metrics only (GET /metrics): no span
            return
        span = SpanRecord(f"chat {model}", self.trace_id, self._exporter.span_id(), end - int(wall * 1e9), end,
                          parent_id=self.root_id, kind=KIND_CLIENT, error=str(summary.get("error") or ""),
                          attributes={
                              "gen_ai.operation.name": "chat", "gen_ai.request.model": model,
                              "gen_ai.usage.input_tokens": summary.get("prompt_eval_count"),
                              "gen_ai.usage.output_tokens": summary.get("eval_count"),
                              "gen_ai.response.finish_reasons": [summary["done_reason"]] if summary.get("done_reason") else None,
                              "carlegid.call_kind": kind, "carlegid.num_ctx": summary.get("num_ctx"),
                              "carlegid.time_to_first_token_s": summary.get("first_token_s"),
                              "carlegid.tokens_per_second": speed,
                              "carlegid.tool_calls": list(summary.get("tool_calls") or []) or None})
        self.spans.append(span)
        if kind == "step":
            self._last_step = span.span_id
        self._totals["input"] += int(summary.get("prompt_eval_count") or 0)
        self._totals["output"] += int(summary.get("eval_count") or 0)
        self._totals["calls"] += 1

    def on_trace_tool(self, record: dict) -> None:
        end = time.time_ns()
        name = str(record.get("name") or "")
        ok, denied = bool(record.get("ok")), bool(record.get("denied"))
        if not ok:
            self._metrics.count(TOOL_ERRORS, tool=name, denied=denied)
        if self._exporter is None:
            return
        attributes: dict[str, Any] = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
                                      "carlegid.tool.ok": ok, "carlegid.tool.denied": denied,
                                      "carlegid.tool.output_chars": record.get("output_chars")}
        if self._include_arguments:
            if self._confidential():
                attributes["carlegid.tool.arguments_withheld"] = "confidential"
            else:
                attributes["carlegid.tool.arguments"] = redacted_arguments(record.get("arguments"))
        duration = record.get("duration_s") or 0
        self.spans.append(SpanRecord(f"execute_tool {name}", self.trace_id, self._exporter.span_id(),
                                     end - int(duration * 1e9), end, parent_id=self._last_step or self.root_id,
                                     attributes=attributes, error="" if ok else ("denied" if denied else "failed")))
        self._totals["tools"] += 1

    def on_trace_event(self, kind: str, text: str, problem: bool, data: dict) -> None:
        """Events stay in the turn trace and the run page (their text may quote the chat)."""

    # ------------------------------------------------------------------ the end of the turn
    def finish(self, outcome: str, duration_s: float) -> None:
        """The turn span (its children already recorded) and the turn metric; the export runs in the background."""
        if self._finished:
            return
        self._finished = True
        end = time.time_ns()
        outcome = str(outcome or "")
        self._metrics.observe(TURN_DURATION, duration_s, model=self._model, outcome=outcome)
        if self._exporter is None:
            return
        root = SpanRecord("chat_turn", self.trace_id, self.root_id, end - int(max(0.0, duration_s) * 1e9), end,
                          error=outcome if outcome in ERROR_OUTCOMES else "",
                          attributes={"gen_ai.request.model": self._model, "carlegid.coding": bool(self._coding),
                                      "carlegid.outcome": outcome, "carlegid.chat": self._chat_hash(),
                                      "carlegid.model_calls": self._totals["calls"],
                                      "carlegid.tool_calls": self._totals["tools"],
                                      "gen_ai.usage.input_tokens": self._totals["input"],
                                      "gen_ai.usage.output_tokens": self._totals["output"]})
        try:
            self._exporter.submit([root, *self.spans])
        except Exception as exc:                        # telemetry never breaks a turn
            logger.debug("Turn telemetry not submitted: %s", exc)

    def _chat_hash(self) -> str:
        chat = str(getattr(self._context, "conversation_id", "") or "")
        return hashlib.sha256(chat.encode("utf-8")).hexdigest()[:16] if chat else ""

    def _confidential(self) -> bool:
        try:
            from engine.security.privacy.sensitive import sensitive_categories
            return bool(sensitive_categories(self._context))
        except Exception:                               # unknown: withheld (the safe answer)
            return True


__all__ = ["MAX_ARGUMENT_CHARS", "TurnTelemetry", "redacted_arguments", "start"]
