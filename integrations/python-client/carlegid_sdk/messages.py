"""
Typed messages of a CarlEgid turn, parsed from the engine's stream events (engine/core/stream_event_types.py).

    SystemMessage      "conversation": the chat in use (subtype "init", conversation_id)
    TextDelta          "token": a fragment of the answer (only with include_partial_messages)
    AssistantMessage   "message_end": one complete assistant message (text, id, model)
    ToolUse            "tool_call": the agent calls a tool (name, input, call_id, agent)
    ToolResult         "tool_result": what the tool answered (ok, output)
    PermissionRequest  "permission_request": a dialog, with the decision the SDK sent ("" = left to the owner)
    StatusMessage      "status": a status line ("Starting ComfyUI...")
    ErrorMessage       "error"
    ResultMessage      the end of the turn: result text, usage, cost, duration, denied tools, error / interrupted /
                       incomplete (the stream ended before the turn's final "done": never a silent success)
    RawEvent           every other event, unchanged (forward compatible: a new event type never breaks a script)

Each message keeps the engine's event in `raw`. ResultCollector builds the ResultMessage from the turn's events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# --------------------------------------------------------------------------- #
# The message types
# --------------------------------------------------------------------------- #

@dataclass
class Message:
    raw: dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def type(self) -> str:
        return str(self.raw.get("type") or "")


@dataclass
class SystemMessage(Message):
    subtype: str = "init"
    conversation_id: str | None = None


@dataclass
class TextDelta(Message):
    text: str = ""


@dataclass
class AssistantMessage(Message):
    text: str = ""
    message_id: str | None = None
    model: str | None = None


@dataclass
class ToolUse(Message):
    name: str = ""
    input: dict = field(default_factory=dict)
    call_id: str = ""
    agent: str | None = None              # the sub-agent making the call (None: the main loop)


@dataclass
class ToolResult(Message):
    name: str = ""
    ok: bool = True
    output: str = ""
    call_id: str = ""
    agent: str | None = None


@dataclass
class PermissionRequest(Message):
    request_id: str = ""
    tool: str = ""
    input: dict = field(default_factory=dict)
    summary: str = ""
    warning: str = ""
    destructive: bool = False
    decision: str = ""                    # sent by the SDK: allow_once | allow_always | deny; "" = the owner decides


@dataclass
class StatusMessage(Message):
    text: str = ""


@dataclass
class ErrorMessage(Message):
    text: str = ""


@dataclass
class Usage:
    output_tokens: int = 0
    prompt_tokens: int = 0
    tokens_per_s: float | None = None
    steps: int = 0


@dataclass
class ResultMessage(Message):
    conversation_id: str | None = None
    result: str = ""
    is_error: bool = False
    error: str = ""
    interrupted: bool = False
    denied: list[str] = field(default_factory=list)
    duration_s: float = 0.0               # the engine's own measure of the turn (wall clock when it sent none)
    usage: Usage = field(default_factory=Usage)
    total_cost_usd: float = 0.0           # local models: always 0 (kept for scripts written for paid APIs)
    num_turns: int = 0                    # agent steps of the turn
    model: str | None = None
    stats: dict = field(default_factory=dict)
    incomplete: bool = False              # the turn's end ("done") never arrived: is_error, the answer may be cut
    turn_id: str | None = None            # the run the engine records for this turn (its evidence), when it named it

    def _repr_html_(self) -> str:         # Jupyter (S4): the answer and its numbers
        from carlegid_sdk.notebook import result_html
        return result_html(self)


@dataclass
class RawEvent(Message):
    pass


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _text(value: Any) -> str:
    return "" if value is None else str(value)


def parse_event(event: dict, partial: bool = False) -> Message | None:
    """The typed message of one engine event (None for a token when partial messages are off)."""
    kind = event.get("type")
    if kind == "conversation":
        conversation = event.get("conversation") if isinstance(event.get("conversation"), dict) else {}
        return SystemMessage(raw=event, conversation_id=conversation.get("id"))
    if kind == "token":
        return TextDelta(raw=event, text=_text(event.get("text"))) if partial else None
    if kind == "message_end":
        message = event.get("message") if isinstance(event.get("message"), dict) else {}
        return AssistantMessage(raw=event, text=_text(message.get("content")), message_id=message.get("id"),
                                model=message.get("model"))
    if kind == "tool_call":
        arguments = event.get("arguments")
        return ToolUse(raw=event, name=_text(event.get("name")), input=arguments if isinstance(arguments, dict) else {},
                       call_id=_text(event.get("call_id")), agent=event.get("agent"))
    if kind == "tool_result":
        return ToolResult(raw=event, name=_text(event.get("name")), ok=bool(event.get("ok", True)),
                          output=_text(event.get("output")), call_id=_text(event.get("call_id")),
                          agent=event.get("agent"))
    if kind == "permission_request":
        arguments = event.get("arguments")
        return PermissionRequest(raw=event, request_id=_text(event.get("request_id")), tool=_text(event.get("tool")),
                                 input=arguments if isinstance(arguments, dict) else {},
                                 summary=_text(event.get("summary")), warning=_text(event.get("warning")),
                                 destructive=bool(event.get("destructive")), decision=_text(event.get("decision")))
    if kind == "status":
        return StatusMessage(raw=event, text=_text(event.get("text")))
    if kind == "error":
        return ErrorMessage(raw=event, text=_text(event.get("text") or event.get("error") or "error"))
    return RawEvent(raw=event)


# --------------------------------------------------------------------------- #
# The result of a turn
# --------------------------------------------------------------------------- #

INCOMPLETE = "the connection to the engine closed before the end of the turn"
END_TYPES = ("done", "recipe_result")      # the event that ends a turn (a recipe's: "recipe_result")


class ResultCollector:
    """
    Follows the events of one turn and builds its ResultMessage. A turn is complete only when its final event arrived
    (END_TYPES): a stream that stops before it is incomplete, an error, whatever text came first. turn_id is the run
    the engine records for the turn (the "history" event's run_id), turn_seq the seq of the person's message.
    """

    def __init__(self, conversation_id: str | None = None):
        self.conversation_id = conversation_id
        self.finished = False
        self.turn_id: str | None = None
        self.turn_seq: int | None = None
        self.text = ""
        self.error = ""
        self.denied: list[str] = []
        self.stats: dict = {}
        self.model: str | None = None
        self._asked: dict[str, str] = {}               # request id -> tool, until it is decided

    def add(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "conversation" and isinstance(event.get("conversation"), dict):
            self.conversation_id = event["conversation"].get("id") or self.conversation_id
        elif kind == "message_start":
            self.text = ""                                 # a new message of the turn replaces the previous text
            self.model = event.get("model") or self.model
        elif kind == "token":
            self.text += _text(event.get("text"))
        elif kind == "message_end":
            content = _text((event.get("message") or {}).get("content"))
            self.text = content or self.text
        elif kind == "permission_request":
            self._asked[_text(event.get("request_id"))] = _text(event.get("tool"))
            if event.get("decision") == "deny":
                self.denied.append(self._asked.pop(_text(event.get("request_id"))))
        elif kind == "permission_resolved" and str(event.get("decision") or "").startswith("deny"):
            tool = self._asked.pop(_text(event.get("request_id")), None)     # refused by the owner in the interface
            if tool is not None:
                self.denied.append(tool)
        elif kind == "error":
            self.error = _text(event.get("text") or event.get("error") or "error")
        elif kind == "activity" and event.get("phase") == "done" and isinstance(event.get("turn"), dict):
            self.stats = dict(event["turn"])
        elif kind == "history":
            self._history(event)
        if kind in END_TYPES:
            self.finished = True

    def _history(self, event: dict) -> None:
        if event.get("run_id"):
            self.turn_id = str(event["run_id"])
        asked = [m for m in event.get("messages") or [] if isinstance(m, dict) and m.get("role") == "user"]
        if asked and isinstance(asked[-1].get("seq"), int):
            self.turn_seq = asked[-1]["seq"]

    @property
    def incomplete(self) -> bool:
        return not self.finished

    def result(self, elapsed_s: float, interrupted: bool = False) -> ResultMessage:
        incomplete = self.incomplete and not interrupted
        error = self.error or (INCOMPLETE if incomplete else "")
        stats = self.stats
        usage = Usage(output_tokens=int(stats.get("output_tokens") or 0),
                      prompt_tokens=int(stats.get("prompt_tokens") or 0),
                      tokens_per_s=stats.get("tokens_per_s"), steps=int(stats.get("steps") or 0))
        return ResultMessage(raw={"type": "result"}, conversation_id=self.conversation_id, result=self.text,
                             is_error=bool(error or interrupted), error=error, interrupted=interrupted,
                             denied=list(self.denied), duration_s=float(stats.get("elapsed_s") or round(elapsed_s, 1)),
                             usage=usage, num_turns=usage.steps, model=self.model, stats=dict(stats),
                             incomplete=incomplete, turn_id=self.turn_id)
