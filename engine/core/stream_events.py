"""
Events sent by the engine to the interface during an answer (Server-Sent Events).

Every event has a `type` and a payload. The interface interprets them to
update the chat in real time. List of the types:

    message_start      a new assistant message begins
    token              text fragment of the answer
    thinking           fragment of the reasoning ("thinking" models)
    tool_call          the agent calls a tool
    tool_result        result of a tool
    permission_request the agent asks the user for permission
    permission_resolved the permission request has been decided
    attachment         produced file (image, video, etc.)
    status             status message (e.g. "starting ComfyUI...")
    user_interjection  a message written by the user during the work has been taken in
    conversation       conversation in use (created when new)
    history            history updated after the user message was saved
    message_end        assistant message completed and saved
    message_withdrawn  the assistant message being streamed ({"id"}) is dropped and not saved (a copy of the previous
                       answer, loop/echo_guard.py): the interface removes it; a message_end with empty content
                       follows for clients that do not know this event
    title              automatic title of the conversation
    activity           live activity indicator: phase, elapsed time, tokens, context gauge (agents/activity.py);
                       sent on phase changes and as a heartbeat (at most ~1/s), never stored with the turn;
                       the last one of a turn has phase "done" and the final statistics ("turn")
    agents             running sub-agents of the turn: the whole current list {id, name, kind, task, started_at,
                       state, parent, title, model, tokens, tools} on every start / state change / end, "kept" and
                       the just ended ones under "done" (agents/agent_runs.py); UI-only, never stored with the turn,
                       never sent to a model; an empty list when the last one ends
    resume             a reconnection (or a resync) starts: the chat is redrawn up to "after_seq", the replay follows
    resync             this listener fell too far behind ("dropped" events): its queue was emptied and the replay of
                       the turn ("resume" + events) follows at once (agents/runs/turn_broadcast.py, AR-19)
    replay_gap         in a replay of a very long turn: "omitted" events in the middle were not kept (the saved
                       messages hold the full turn)
    context_usage      context window used by the next model request ({"used", "window"})
    media              command for the interface's media player ({"id", "action", "value"})
    preview            a page / app preview to show next to the chat
    memory_learned     a correction of the user became a feedback rule (Undo offered)
    rule_proposal      a rule proposal written in the background ({"proposal_id"})
    artifact_writing   an artifact turn starts ({"kind", "chosen"}): the panel shows "Writing the artifact..." until
                       the artifact_publish result (or the end of the turn); the local model's tool call arrives
                       whole, so the panel shows the time, and a fenced block written in the answer as it grows
    artifact_draft     the content of an artifact_publish call while the model writes it ({"text", "at", "kind"?,
                       "path"?, "complete"?}: a backend that streams tool calls, or a call written as text): the panel
                       builds the preview up live (engine/assistant/artifacts/draft_stream.py)
    error              error
    done               end of the answer

Other streams (the same envelope):
    recipe_result      outcome of a recipe run and its checks (recipe stream)
    arena_update       an Arena attempt applied or refused (arena stream)
    graph_decision     the decision on a script graph's pause (graph stream, engine/agents/recipes/graph_interrupt.py)
    start              a steering lab generation starts (lab stream)
    progress           progress of a steering lab job (lab stream)
    result             a result of a steering lab job (lab stream)
    complete           a steering lab job finished (lab stream: the worker's "done")
    terminal_state     the chat's terminals changed: shell and background processes (terminal stream)
    terminal_output    new output of one of the chat's terminals (terminal stream)
    terminal_result    a command the person typed in the terminal panel has ended (terminal stream)
    agent_board        every agent of the chat's agents map (agent map stream, engine/agents/runs/agent_board.py)
    agent_update       agents of the map that changed: their summaries (agent map stream)
    agent_detail       the agent the map follows, in full: prompt, steps, result (agent map stream)
    agent_step         a new or completed step of the followed agent (agent map stream)
    agent_gone         an agent left the map: dismissed (agent map stream)

The payload of every type, its streams and its replay rule: engine/core/stream_event_types.py (AR-14), exported as
docs/stream_events.schema.json. Clients must ignore event types they do not know (new types are added over time,
e.g. "activity").

Text fragments ("token", "thinking") may be coalesced by the engine (see agents/turn_broadcast.py):
one event can carry several model tokens. Clients must append "text" and never assume one token
per event.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import localization_fields
from engine.core.sse import parse_block


@dataclass
class StreamEvent:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_sse(self) -> str:
        """Serializes the event in the Server-Sent Events format."""
        payload = json.dumps({"type": self.type, **self.data}, ensure_ascii=False)
        return f"data: {payload}\n\n"


def from_sse(sse: str) -> dict[str, Any]:
    """The event of one serialized event of the engine's own stream (the inverse of to_sse; engine/core/sse.py
    parses it). Raises ValueError when it carries no JSON."""
    return json.loads(parse_block(sse).data or "")


# ---------------------------------------------------------------------------
# Convenience constructors (they make the contract with the interface explicit)
# ---------------------------------------------------------------------------

def message_start(message_id: str, model: str) -> StreamEvent:
    return StreamEvent("message_start", {"message_id": message_id, "model": model})


def token(text: str) -> StreamEvent:
    return StreamEvent("token", {"text": text})


def thinking(text: str) -> StreamEvent:
    return StreamEvent("thinking", {"text": text})


def tool_call(call_id: str, name: str, arguments: dict) -> StreamEvent:
    return StreamEvent("tool_call", {"call_id": call_id, "name": name, "arguments": arguments})


def tool_result(call_id: str, name: str, output: str, ok: bool) -> StreamEvent:
    return StreamEvent("tool_result", {"call_id": call_id, "name": name, "output": output, "ok": ok})


def permission_request(request_id: str, tool_name: str, arguments: dict, summary: str, warning: str = "",
                       folder: str = "") -> StreamEvent:
    """
    warning: optional caution shown above the summary (e.g. action requested after reading external content).
    folder: when not empty the dialog offers "Always allow in this folder" (decision allow_folder).
    """
    return StreamEvent("permission_request", {
        "request_id": request_id, "tool": tool_name, "arguments": arguments, "summary": summary,
        **localization_fields(summary, "summary_"),
        "warning": warning, **localization_fields(warning, "warning_"),
        "folder": folder,
    })


def permission_resolved(request_id: str, decision: str) -> StreamEvent:
    return StreamEvent("permission_resolved", {"request_id": request_id, "decision": decision})


def attachment(file_info: dict) -> StreamEvent:
    return StreamEvent("attachment", {"file": file_info})


def status(text: str) -> StreamEvent:
    # A text created with msg() also carries its template and parameters: the interface translates it
    return StreamEvent("status", {"text": text, **localization_fields(text)})


def activity(data: dict) -> StreamEvent:
    """Live activity indicator (built by agents/activity.py: phase, elapsed_s, output_tokens, num_ctx...)."""
    return StreamEvent("activity", dict(data))


def message_end(message: dict) -> StreamEvent:
    return StreamEvent("message_end", {"message": message})


def title(conversation_id: str, text: str) -> StreamEvent:
    return StreamEvent("title", {"conversation_id": conversation_id, "title": text})


def error(text: str) -> StreamEvent:
    return StreamEvent("error", {"text": text, **localization_fields(text)})


def artifact_writing(kind: str | None, chosen: bool = False) -> StreamEvent:
    return StreamEvent("artifact_writing", {"kind": kind, "chosen": bool(chosen)})


def done() -> StreamEvent:
    return StreamEvent("done", {})


def history(messages: list[dict], full: bool = True, run_id: str | None = None) -> StreamEvent:
    """
    History after the user message was saved. full=False (a plain new message): only the new message
    is sent, with "partial" and "after_seq" (seq of the message before it); the client already has the
    rest. After an edit or a regeneration the history changed and is sent whole. Whoever reconnects
    never receives this event (see TurnBroadcast.replay_events): it reloads the chat itself.
    run_id names the run record this turn writes (GET /api/runs/{chat}/run/{run_id}): a client asks
    for this turn's evidence only, never the chat's latest run, which may be an earlier turn's.
    """
    named = {"run_id": run_id} if run_id else {}
    if full or not messages:
        return StreamEvent("history", {"messages": messages, **named})
    after_seq = messages[-2].get("seq") if len(messages) > 1 else None
    return StreamEvent("history", {"messages": messages[-1:], "partial": True, "after_seq": after_seq, **named})
