"""
Registry of the Server-Sent Events the engine sends (AR-14): one TypedDict per event type, where it is sent and how a
reconnecting client gets it back.

The payload of an event is its fields besides "type" (engine/core/stream_events.py StreamEvent.data). The TypedDicts
are a STATIC contract only: nothing validates an event at run time (the token path stays a dict and a json.dumps).
Fields may be added over time; a client must ignore the fields and the event types it does not know.

    EVENTS               type -> EventSpec(payload, streams, replay, summary, example)
    json_schema()        the exported JSON schema (docs/stream_events.schema.json) for the CLI, the SDK and the JS
                         clients; `python -m engine.core.stream_event_types --write` rewrites it, --check compares

Streams: "chat" (a chat turn: POST /api/chat, the resume stream, the channel replicas), "recipe" (a recipe run),
"arena" (applying an Arena attempt), "lab" (the steering lab jobs), "mcp" (/api/mcp-serve/call), "terminal" (the
shared terminal panel: GET /api/chat/{id}/terminal/stream and POST /api/chat/{id}/terminal/run), "agent_map" (the
chat's agents map: GET /api/chat/{id}/agents/stream, engine/agents/runs/agent_board.py), "graph" (a script graph's
pause decided in a permission dialog: POST /api/graphs/interrupt, engine/agents/recipes/graph_interrupt.py).
Replay (engine/agents/runs/turn_broadcast.py, what a client reconnecting to a running chat turn receives):
    kept        stored with the turn and replayed in order (consecutive text merged)
    last        only the last one is replayed (status)
    resolved    a decided permission is replayed neither as its request nor as its resolution
    omitted     never replayed: the reconnecting client reloads the chat itself (conversation, history)
    live        sent to the live listeners only, never stored: the replay carries the current one (activity, agents)
    generated   written by the broadcast itself for a listener (resume, resync, replay_gap)
    none        not a chat-turn event (other streams)
"""

# No `from __future__ import annotations`: TypedDict reads NotRequired from the evaluated annotations
import json
import sys
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NotRequired, TypedDict

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs" / "stream_events.schema.json"
KEPT, LAST, RESOLVED, OMITTED = "kept", "last", "resolved", "omitted"
LIVE, GENERATED, NONE = "live", "generated", "none"
REPLAY_RULES = (KEPT, LAST, RESOLVED, OMITTED, LIVE, GENERATED, NONE)
STREAMS = ("chat", "recipe", "arena", "lab", "mcp", "terminal", "agent_map", "graph")


# --------------------------------------------------------------------------- #
# Payloads
# --------------------------------------------------------------------------- #

class ConversationEvent(TypedDict):
    conversation: dict                      # the chat in use (created when the request had none)


class HistoryEvent(TypedDict):
    messages: list                          # the whole history, or only the new message with "partial"
    partial: NotRequired[bool]
    after_seq: NotRequired[int | None]      # seq of the message before the new one
    run_id: NotRequired[str]                # the run record this turn writes (its evidence)


class MessageStartEvent(TypedDict):
    message_id: str
    model: str
    speaker: NotRequired[dict]              # retired (group chats are gone): sent by nothing


class TextEvent(TypedDict):
    text: str                               # one or more model tokens: append, never assume one token per event
    ffn: NotRequired[Any]                   # lab stream only: the steering diagnostics of the token
    attn: NotRequired[Any]


class ToolCallEvent(TypedDict):
    call_id: str
    name: str
    arguments: dict
    agent: NotRequired[str | None]          # the sub-agent making the call (None: the main loop)


class ToolResultEvent(TypedDict):
    name: str
    ok: bool
    output: str
    call_id: NotRequired[str]               # absent on the mcp stream
    agent: NotRequired[str | None]
    attachments: NotRequired[list]
    files: NotRequired[list]                # mcp stream
    error_kind: NotRequired[str]            # mcp stream: "" on success
    structured: NotRequired[Any]            # mcp stream: the structured result of a successful call
    blocked: NotRequired[str]               # chat: "plan_mode" = refused by the chat's "Plan first" switch


class PermissionRequestEvent(TypedDict):
    request_id: str
    tool: str
    arguments: dict
    summary: str
    warning: str
    folder: str                             # not empty: "Always allow in this folder" is offered
    summary_key: NotRequired[str]           # a localizable summary / warning: template and parameters
    summary_params: NotRequired[dict]
    warning_key: NotRequired[str]
    warning_params: NotRequired[dict]
    # agent.permission_guardian advise / auto (engine/security/permissions/guardian.py Review.public): risk, text, source
    guardian: NotRequired[dict]
    # an MCP server asks the user (engine/integrations/mcp_client_features.py): mode form | url, message, fields / url
    elicitation: NotRequired[dict]
    # deleting or overwriting the owner's files (permission_manager.confirm_destructive): the preview of what would
    # be lost; only an explicit "confirm_destructive" answer counts, never a script's (carlegid_sdk/permissions.py)
    destructive: NotRequired[dict]
    # this request only, nothing remembered: no "always allow" offered (the likeness guard of a photograph turned into
    # 3D, engine/security/guards/likeness_guard.py)
    once_only: NotRequired[bool]


class PermissionResolvedEvent(TypedDict):
    request_id: str
    decision: str


class AttachmentEvent(TypedDict):
    file: dict                              # a produced file or a card (requirements, intent, delivery report...)


class LocalizedTextEvent(TypedDict):
    text: str
    key: NotRequired[str]                   # a localizable text: its template and parameters (the client translates)
    params: NotRequired[dict]


class ErrorEvent(TypedDict):
    text: NotRequired[str]                  # chat, recipe, arena, mcp streams
    key: NotRequired[str]
    params: NotRequired[dict]
    error: NotRequired[str]                 # lab stream: the worker's error text


class ActivityEvent(TypedDict, total=False):
    phase: str                              # the last one of a turn is "done", with the final statistics in "turn"
    label: str
    detail: str
    progress: Any
    agent: str | None
    model: str | None
    step: int
    elapsed_s: float
    phase_elapsed_s: float
    output_tokens: int
    prompt_tokens: int
    context_used: int
    num_ctx: int | None
    tokens_per_s: float | None
    running_tools: int
    heartbeat: bool
    tool: str
    think: Any
    turn: dict
    report: bool                            # a phase report through the turn's emit (consumed by the broadcast)


class AgentsEvent(TypedDict):
    agents: list                            # the whole current list of running sub-agents
    count: int
    now: float
    kept: NotRequired[int]                  # the chat's agents on its agents map, finished ones included
    done: NotRequired[list]                 # the agents that just ended: their result (cut), error, ended_at


class AgentBoardEvent(TypedDict):
    agents: list                            # every agent of the chat's map (summaries)
    now: float


class AgentDetailEvent(TypedDict):
    agent: dict                             # the followed agent: summary, prompt, steps, result


class AgentStepEvent(TypedDict):
    id: str                                 # the agent
    step: dict                              # a new or completed step (thinking, or a tool call with input / output)


class AgentGoneEvent(TypedDict):
    id: str                                 # dismissed (or forgotten): the map removes its card


class UserInterjectionEvent(TypedDict):
    message: dict


class MessageEndEvent(TypedDict):
    message: dict                           # the saved assistant message


class MessageWithdrawnEvent(TypedDict):
    id: str                                 # the message being streamed is dropped (a message_end follows)


class ArtifactWritingEvent(TypedDict):
    kind: str | None
    chosen: bool


class ArtifactDraftEvent(TypedDict):
    text: str                               # the decoded content added (engine/assistant/artifacts/draft_stream.py)
    at: int                                 # where it goes in the draft (a gap = a part missed: wait for the artifact)
    kind: NotRequired[str]                  # the call's kind / file path / title, once the model wrote them
    path: NotRequired[str]
    title: NotRequired[str]
    complete: NotRequired[bool]             # the content is whole (the call's other arguments may still come)


class TitleEvent(TypedDict):
    conversation_id: str
    title: str
    provisional: NotRequired[bool]


class ContextUsageEvent(TypedDict):
    used: int
    window: int
    archived_items: NotRequired[int]        # the session archive of the virtual context
    archived_tokens: NotRequired[int]
    measured: NotRequired[bool]             # after the call: `used` is the model's own count (else an estimate)
    # Before the call only (engine/agents/loop/recall.py _context_usage): the estimate by part (engine/agents/chat/
    # context_usage.py PARTS -> tokens, adding up to `used`), the room kept for the answer, the model
    breakdown: NotRequired[dict[str, int]]
    reserve: NotRequired[int]
    model: NotRequired[str]


class MediaEvent(TypedDict):
    id: str                                 # lets the client ignore a replayed command
    action: str
    value: Any


class PreviewEvent(TypedDict):
    preview: dict


class MemoryLearnedEvent(TypedDict):
    memory_id: str
    rule: str
    created: bool
    previous: dict | None
    conversation_id: str


class RuleProposalEvent(TypedDict):
    proposal_id: str


class ResumeEvent(TypedDict):
    conversation_id: str
    after_seq: int | None                   # the chat is redrawn up to this message, the replay follows


class ResyncEvent(TypedDict):
    conversation_id: str
    dropped: int


class ReplayGapEvent(TypedDict):
    omitted: int


class DoneEvent(TypedDict):
    pass


class RecipeResultEvent(TypedDict):
    title: str
    conversation_id: str
    attempts: int
    outcome: str
    checks: list
    steps: NotRequired[list]
    failed_step: NotRequired[str]


class GraphDecisionEvent(TypedDict):
    allowed: bool                           # the step goes on (an allowing answer of the dialog)
    answered: bool                          # False: nobody decided (expired, stopped, held): the graph stays paused
    decision: str                           # the dialog's answer ("" when not answered)
    by: str                                 # who settled it: user, script, expired, stopped, away...
    content: dict                           # the dialog's content: {"edits": {...}} or {"reason": "..."}


class ArenaUpdateEvent(TypedDict):
    arena: dict
    denied: NotRequired[bool]
    applied: NotRequired[Any]
    merge: NotRequired[dict]          # the report of a merge of isolated runs (engine/coding/run_merge/report.py)


class LabStartEvent(TypedDict):
    prompt_tokens: int
    in_think: bool
    steered: bool


class LabProgressEvent(TypedDict):
    done: int
    total: int


class LabCompleteEvent(TypedDict, total=False):
    prompt_eval_count: int                  # generation
    eval_count: int
    done_reason: str
    path: str                               # a direction written
    shape: list


class TerminalStateEvent(TypedDict):
    shell: dict                             # {open, cwd, source}: the chat's persistent shell
    processes: list                         # {name, source, command, running, exit_code, started, log_path, urls, task_id}


class TerminalOutputEvent(TypedDict):
    source: str                             # "shell" or "bg:<name>"
    data: str                               # raw text, ANSI colour codes included (shown as text, never as HTML)
    offset: int                             # read position after this data
    missed: int                             # bytes not sent (dropped from the bounded transcript, or a long log's head)


class TerminalResultEvent(TypedDict):
    ok: bool
    ran: bool                               # false: refused before running (permission denied, a rule, a guard)
    exit_code: int | None                   # None: timed out (or not run)
    output: str
    cwd: str


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class EventSpec:
    payload: type
    streams: tuple[str, ...]
    replay: str
    summary: str
    example: dict = field(default_factory=dict)


CHAT = ("chat",)
EVENTS: dict[str, EventSpec] = {
    "conversation": EventSpec(ConversationEvent, CHAT, OMITTED, "conversation in use (created when new)",
                              {"conversation": {"id": "c1", "title": ""}}),
    "history": EventSpec(HistoryEvent, CHAT, OMITTED, "history updated after the user message was saved",
                         {"messages": [{"role": "user", "content": "hi", "seq": 3}], "partial": True, "after_seq": 2}),
    "message_start": EventSpec(MessageStartEvent, CHAT, KEPT, "a new assistant message begins",
                               {"message_id": "m1", "model": "qwen3"}),
    "token": EventSpec(TextEvent, ("chat", "recipe", "lab"), KEPT, "text fragment of the answer", {"text": "Hel"}),
    "thinking": EventSpec(TextEvent, ("chat", "recipe"), KEPT, "fragment of the reasoning", {"text": "Let me"}),
    "tool_call": EventSpec(ToolCallEvent, ("chat", "recipe"), KEPT, "the agent calls a tool",
                           {"call_id": "t1", "name": "read_file", "arguments": {"path": "a.txt"}, "agent": None}),
    "tool_result": EventSpec(ToolResultEvent, ("chat", "recipe", "mcp"), KEPT, "result of a tool",
                             {"call_id": "t1", "name": "read_file", "output": "hello", "ok": True, "agent": None,
                              "attachments": []}),
    "permission_request": EventSpec(PermissionRequestEvent, ("chat", "recipe", "arena", "mcp", "terminal", "graph"), RESOLVED,
                                    "the agent asks the user for permission",
                                    {"request_id": "p1", "tool": "write_file", "arguments": {"path": "a.txt"},
                                     "summary": "Write a.txt", "warning": "", "folder": ""}),
    "permission_resolved": EventSpec(PermissionResolvedEvent, ("chat", "recipe", "arena", "mcp", "terminal", "graph"),
                                     RESOLVED,
                                     "the permission request has been decided",
                                     {"request_id": "p1", "decision": "allow"}),
    "attachment": EventSpec(AttachmentEvent, ("chat", "recipe"), KEPT, "produced file or card (image, video, etc.)",
                            {"file": {"name": "plot.png", "url": "/api/files/f1"}}),
    "status": EventSpec(LocalizedTextEvent, ("chat", "recipe", "mcp", "terminal"), LAST,
                        "status message (e.g. \"starting ComfyUI...\")", {"text": "Starting ComfyUI..."}),
    "user_interjection": EventSpec(UserInterjectionEvent, CHAT, KEPT,
                                   "a message written by the user during the work has been taken in",
                                   {"message": {"role": "user", "content": "also the tests"}}),
    "message_end": EventSpec(MessageEndEvent, ("chat", "recipe"), KEPT, "assistant message completed and saved",
                             {"message": {"id": "m1", "role": "assistant", "content": "Hello"}}),
    "message_withdrawn": EventSpec(MessageWithdrawnEvent, CHAT, KEPT,
                                   "the assistant message being streamed is dropped and not saved", {"id": "m1"}),
    "title": EventSpec(TitleEvent, CHAT, KEPT, "automatic title of the conversation",
                       {"conversation_id": "c1", "title": "Greetings", "provisional": True}),
    "context_usage": EventSpec(ContextUsageEvent, ("chat", "recipe"), KEPT,
                               "context window used by the next model request",
                               {"used": 1200, "window": 8192, "breakdown": {"system": 700, "conversation": 500},
                                "reserve": 1024, "model": "qwen3:8b"}),
    "media": EventSpec(MediaEvent, CHAT, KEPT, "command for the interface's media player",
                       {"id": "x1", "action": "pause", "value": None}),
    "preview": EventSpec(PreviewEvent, ("chat", "recipe"), KEPT, "a page / app preview to show next to the chat",
                         {"preview": {"url": "/api/preview/p1"}}),
    "memory_learned": EventSpec(MemoryLearnedEvent, CHAT, KEPT,
                                "a correction of the user became a feedback rule (Undo offered)",
                                {"memory_id": "r1", "rule": "Use metric units", "created": True, "previous": None,
                                 "conversation_id": "c1"}),
    "artifact_writing": EventSpec(ArtifactWritingEvent, CHAT, KEPT,
                                  "an artifact turn starts: the interface shows the artifact being written",
                                  {"kind": "document", "chosen": False}),
    "artifact_draft": EventSpec(ArtifactDraftEvent, CHAT, KEPT,
                                "the artifact's content as the model writes it (a streamed tool call): live preview",
                                {"text": "<h1>Hel", "at": 0, "kind": "page"}),
    "rule_proposal": EventSpec(RuleProposalEvent, CHAT, KEPT, "a rule proposal written in the background",
                               {"proposal_id": "q1"}),
    "activity": EventSpec(ActivityEvent, CHAT, LIVE, "live activity indicator: phase, elapsed time, tokens, context",
                          {"phase": "writing", "elapsed_s": 1.5, "output_tokens": 12, "heartbeat": False}),
    "agents": EventSpec(AgentsEvent, CHAT, LIVE, "running sub-agents of the turn (the whole current list)",
                        {"agents": [], "count": 0, "now": 12.5}),
    "resume": EventSpec(ResumeEvent, CHAT, GENERATED, "a reconnection (or a resync) starts: redraw, then the replay",
                        {"conversation_id": "c1", "after_seq": 4}),
    "resync": EventSpec(ResyncEvent, CHAT, GENERATED, "this listener fell too far behind: the replay follows at once",
                        {"conversation_id": "c1", "dropped": 2000}),
    "replay_gap": EventSpec(ReplayGapEvent, CHAT, GENERATED, "events in the middle of a very long turn were not kept",
                            {"omitted": 120}),
    "error": EventSpec(ErrorEvent, STREAMS, KEPT, "error", {"text": "Model not available"}),
    "done": EventSpec(DoneEvent, STREAMS, NONE, "end of the answer (the stream closes)", {}),
    "recipe_result": EventSpec(RecipeResultEvent, ("recipe",), NONE, "outcome of a recipe run and its checks",
                               {"title": "Fix", "conversation_id": "c1", "attempts": 1, "outcome": "passed",
                                "checks": []}),
    "graph_decision": EventSpec(GraphDecisionEvent, ("graph",), NONE,
                                "the decision on a script graph's pause (POST /api/graphs/interrupt)",
                                {"allowed": True, "answered": True, "decision": "allow_once", "by": "user",
                                 "content": {"edits": {"plan": "v2"}}}),
    "arena_update": EventSpec(ArenaUpdateEvent, ("arena",), NONE, "an Arena attempt applied or refused, or runs merged",
                              {"arena": {"id": "a1"}, "applied": ["a.py"]}),
    "start": EventSpec(LabStartEvent, ("lab",), NONE, "a steering lab generation starts",
                       {"prompt_tokens": 12, "in_think": False, "steered": True}),
    "progress": EventSpec(LabProgressEvent, ("lab",), NONE, "progress of a steering lab job", {"done": 3, "total": 10}),
    "result": EventSpec(dict, ("lab",), NONE, "a result of a steering lab job (fields of the job)", {"score": 0.5}),
    "terminal_state": EventSpec(TerminalStateEvent, ("terminal",), NONE, "the chat's terminals changed (shell, processes)",
                                {"shell": {"open": True, "cwd": "/p", "source": "shell"}, "processes": []}),
    "terminal_output": EventSpec(TerminalOutputEvent, ("terminal",), NONE, "new output of one of the chat's terminals",
                                 {"source": "bg:server", "data": "ready on http://localhost:5173/\n", "offset": 31,
                                  "missed": 0}),
    "terminal_result": EventSpec(TerminalResultEvent, ("terminal",), NONE, "a command the person typed has ended",
                                 {"ok": True, "ran": True, "exit_code": 0, "output": "ok", "cwd": "/p"}),
    "complete": EventSpec(LabCompleteEvent, ("lab",), NONE, "a steering lab job finished (its final figures)",
                          {"prompt_eval_count": 12, "eval_count": 40, "done_reason": "stop"}),
    "agent_board": EventSpec(AgentBoardEvent, ("agent_map",), NONE, "every agent of the chat's agents map",
                             {"agents": [], "now": 12.5}),
    "agent_update": EventSpec(AgentBoardEvent, ("agent_map",), NONE, "agents of the map that changed (summaries)",
                              {"agents": [{"id": "a1", "state": "running", "tokens": 1200}], "now": 12.5}),
    "agent_detail": EventSpec(AgentDetailEvent, ("agent_map",), NONE, "the followed agent in full",
                              {"agent": {"id": "a1", "prompt": "Find the parser", "steps": []}}),
    "agent_step": EventSpec(AgentStepEvent, ("agent_map",), NONE, "a step of the followed agent",
                            {"id": "a1", "step": {"n": 1, "kind": "tool", "name": "read_file"}}),
    "agent_gone": EventSpec(AgentGoneEvent, ("agent_map",), NONE, "an agent left the map (dismissed)", {"id": "a1"}),
}


# --------------------------------------------------------------------------- #
# JSON schema
# --------------------------------------------------------------------------- #

def _schema_of(annotation: Any) -> dict:
    origin = typing.get_origin(annotation)
    if origin is NotRequired:
        return _schema_of(typing.get_args(annotation)[0])
    if origin in (typing.Union, types.UnionType):
        options = [_schema_of(arg) for arg in typing.get_args(annotation)]
        return {"anyOf": options}
    simple = {str: "string", int: "integer", float: "number", bool: "boolean", dict: "object", list: "array",
              type(None): "null"}
    base = origin or annotation
    return {"type": simple[base]} if base in simple else {}


def payload_schema(name: str) -> dict:
    spec = EVENTS[name]
    schema: dict[str, Any] = {"type": "object", "description": spec.summary,
                              "x-streams": list(spec.streams), "x-replay": spec.replay}
    properties: dict[str, Any] = {"type": {"const": name}}
    required = ["type"]
    if spec.payload is not dict:
        hints = typing.get_type_hints(spec.payload, include_extras=True)
        for field_name, annotation in hints.items():
            properties[field_name] = _schema_of(annotation)
        required += sorted(spec.payload.__required_keys__)
    schema["properties"] = properties
    schema["required"] = required
    schema["additionalProperties"] = True                       # fields are added over time
    return schema


def json_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://carlegid.local/schemas/stream_events.schema.json",
        "title": "CarlEgid stream events",
        "description": "Server-Sent Events of the engine (engine/core/stream_event_types.py). Each event is a JSON "
                       "object with a \"type\"; clients ignore event types and fields they do not know.",
        "type": "object",
        "required": ["type"],
        "properties": {"type": {"type": "string"}},
        "$defs": {name: payload_schema(name) for name in EVENTS},
    }


def schema_text() -> str:
    return json.dumps(json_schema(), indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if "--write" in argv:
        SCHEMA_PATH.write_text(schema_text(), encoding="utf-8")
        print(f"written {SCHEMA_PATH}")
        return 0
    if "--check" in argv:
        current = SCHEMA_PATH.read_text(encoding="utf-8") if SCHEMA_PATH.exists() else ""
        if current != schema_text():
            print(f"{SCHEMA_PATH} is out of date: python -m engine.core.stream_event_types --write")
            return 1
        return 0
    sys.stdout.write(schema_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
