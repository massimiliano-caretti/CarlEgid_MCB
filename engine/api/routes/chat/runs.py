"""
Run page of a turn: what happened, step by step (engine/agents/runs/task_store/, turn traces, the transcript).

  GET  /api/runs/{chat}                                  runs (turns) of the chat, oldest first
  GET  /api/runs/{chat}/message/{message_id}             the run that contains this message
  GET  /api/runs/{chat}/run/{run_id}                     one run
  GET  /api/runs/{chat}/run/{run_id}/export              the run as a JSON file
  GET  /api/runs/{chat}/run/{run_id}/task-state          handoff: the durable task state as a JSON file
  POST /api/runs/{chat}/run/{run_id}/reproduce           same request in a new chat, same model/options/effort
  POST /api/runs/import                                  handoff: import a task state (new chat, "Continue" card)
  GET  /api/runs/{chat}/trace                            per-chat trace mode (override of agent.trace)
  PUT  /api/runs/{chat}/trace                            set it ("default" = follow the setting; owner only)
  GET  /api/runs/trajectories                            labelled coding turns as JSON Lines (owner only; ?since, ?label)
  GET  /api/runs/{chat}/turn-kind-votes                  the user's thumbs on the kind (conversation / coding) of the
                                                         chat's turns: {"enabled", "votes": {run id: up | down}}
  PUT  /api/runs/{chat}/run/{run_id}/turn-kind-vote      {"vote": "up" | "down" | null}: a labelled example of the
                                                         user (engine/coding/turn/turn_kind_votes.py); null undoes it

Runs recorded before this feature (or with the store unavailable) are rebuilt from the transcript and from the
trace files written in the same time window: the page shows what is available and says what is missing.
Run ids of rebuilt turns are "msg-<id of the user message>".
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from functools import lru_cache
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from engine.agents.runs import task_store as runs
from engine.agents.chat.runner import ChatAccessError, ChatRunner, ChatTurnRequest
from engine.agents.runs import phase_split
from engine.agents.review import resume_report
from engine.coding.verification import proof as proof_block
from engine.agents.runs.turn_trace import normalize_mode, read_records, trace_file, traces_in_window, traces_root
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation, require_owner
from engine.security.auth.access_policy import Access
from engine.core import log_context
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.api.contracts.chat import RunList, RunView, TurnPhases
from engine.api.contracts.runs import Reproduction, TaskStateImported, TraceMode, TurnKindVote, TurnKindVotes
from engine.api.contracts import typed
from engine.core.service_views import ChatAgenda, ChatMemory, Scheduling, SettingsView, UnattendedRun

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/runs", tags=["runs"])

DERIVED_PREFIX = "msg-"
INTERJECTION_PREFIX = "[Message sent while you were working]"
STOP_MARKERS = (("*[answer interrupted]*", runs.USER_STOP), ("*[interrupted]*", runs.CRASH),
                ("I reached the limit of", runs.STEP_LIMIT), ("I stopped because I was not making progress", runs.STUCK),
                ("I stopped: the same problem persisted", runs.STRATEGY_STOP))
MAIN_TRACE = re.compile(r"^\d{8}-\d{6}_[0-9a-f]{6}\.jsonl$")     # the main agent's file (a sub-agent's has a label)
TRACE_DECISIONS = {"strategy_reset", "strategy_stop", "compaction", "compaction_skipped", "compaction_failed",
                   "context_almost_full", "truncated_tool_calls", "slow_first_token"}


def _epoch(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _store(services: Scheduling) -> runs.TaskStore | None:
    return getattr(services, "task_store", None)


# --------------------------------------------------------------------------- #
# Turns of a chat: stored runs + turns rebuilt from the transcript
# --------------------------------------------------------------------------- #

def _turn_starts(messages: list[dict]) -> list[dict]:
    """User messages that start a turn (messages written while the agent worked belong to the running turn)."""
    return [m for m in messages if m["role"] == "user" and not str(m.get("content") or "").startswith(INTERJECTION_PREFIX)]


def _turn_messages(messages: list[dict], start_seq: int) -> list[dict]:
    starts = [m["seq"] for m in _turn_starts(messages) if m["seq"] > start_seq]
    end = starts[0] if starts else None
    return [m for m in messages if m["seq"] >= start_seq and (end is None or m["seq"] < end)]


def list_runs(services: ChatAgenda, conversation_id: str) -> list[dict]:
    """Summaries of the turns of the chat (stored ones first-class, the older ones rebuilt), oldest first."""
    messages = services.conversations.list_messages(conversation_id)
    store = _store(services)
    stored = store.runs(conversation_id) if store is not None else []
    covered = {r.get("request_message_id") for r in stored}
    items = [{"id": r["id"], "source": "store", "status": r["status"], "request": (r.get("request_text") or "")[:200],
              "started_at": r["started_at"], "ended_at": r.get("ended_at"), "model": r.get("model"),
              "request_message_id": r.get("request_message_id")} for r in stored]
    for message in _turn_starts(messages):
        if message["id"] in covered:
            continue
        items.append({"id": DERIVED_PREFIX + message["id"], "source": "transcript", "status": _derived_status(
            _turn_messages(messages, message["seq"])), "request": str(message.get("content") or "")[:200],
            "started_at": message.get("created_at"), "ended_at": None, "model": None,
            "request_message_id": message["id"]})
    return sorted(items, key=lambda item: item["started_at"] or "")


@lru_cache(maxsize=1)
def _step_limit_prefixes() -> tuple[str, ...]:
    from engine.agents.loop.common import STEP_LIMIT_NOTICE
    from engine.core.i18n import translations

    return tuple(text.split("{steps}")[0] for text in translations(STEP_LIMIT_NOTICE) if "{steps}" in text)


def _derived_status(turn: list[dict]) -> str:
    last = next((m for m in reversed(turn) if m["role"] == "assistant"), None)
    if last is None:
        return "unknown"
    content = str(last.get("content") or "")
    for marker, status in STOP_MARKERS:
        if marker in content:
            return status
    if any(prefix and content.startswith(prefix) for prefix in _step_limit_prefixes()):
        return runs.STEP_LIMIT                       # the notice shown in the person's language
    return runs.FINISHED if not last.get("tool_calls") else "unknown"


def run_id_for_message(services: ChatAgenda, conversation_id: str, message_id: str) -> str | None:
    messages = services.conversations.list_messages(conversation_id)
    message = next((m for m in messages if m["id"] == message_id), None)
    if message is None:
        return None
    store = _store(services)
    stored = store.run_for_seq(conversation_id, message["seq"]) if store is not None else None
    starts = [m for m in _turn_starts(messages) if m["seq"] <= message["seq"]]
    start = starts[-1] if starts else None
    if stored is not None and (start is None or (stored.get("request_seq") or -1) >= start["seq"]):
        return stored["id"]
    return DERIVED_PREFIX + start["id"] if start else None


# --------------------------------------------------------------------------- #
# One run
# --------------------------------------------------------------------------- #

def _trace_timeline(services: SettingsView, conversation_id: str, names: list[str]) -> list[dict]:
    """Model calls, tool calls and decisions read from trace files (old turns, or turns without a store)."""
    root = traces_root(services.settings)
    events = []
    for name in names:
        path = trace_file(root, conversation_id, name)
        if path is None:
            continue
        for record in read_records(path):
            kind, at = record.get("type"), record.get("time") or 0
            if kind == "call":
                durations = record.get("durations_ns") or {}
                eval_s = (durations.get("eval_duration") or 0) / 1e9
                tokens = record.get("eval_count") or 0
                events.append({"kind": "model_call", "at": at, "call_kind": record.get("kind"), "model": record.get("model"),
                               "num_ctx": (record.get("options") or {}).get("num_ctx"),
                               "prompt_tokens": record.get("prompt_eval_count"), "eval_tokens": tokens,
                               "duration_s": record.get("wall_s"), "first_token_s": record.get("first_token_s"),
                               "tokens_per_s": round(tokens / eval_s, 1) if eval_s > 0 else None,
                               "done_reason": record.get("done_reason"),
                               "tool_calls": [c.get("name") for c in record.get("tool_calls") or []],
                               "error": record.get("error") or "", "origin": "trace"})
            elif kind == "tool":
                events.append({"kind": "tool", "at": at, "name": record.get("name"), "arguments": record.get("arguments"),
                               "ok": record.get("ok"), "denied": record.get("denied"), "duration_s": record.get("duration_s"),
                               "output_chars": record.get("output_chars"), "origin": "trace"})
            elif kind == "event":
                if record.get("kind") == "error":
                    events.append({"kind": "error", "at": at, "text": record.get("text"), "origin": "trace"})
                else:
                    events.append({"kind": "decision", "at": at, "type": record.get("kind"), "text": record.get("text"),
                                   "problem": record.get("kind") not in TRACE_DECISIONS or record.get("kind") in (
                                       "context_almost_full", "truncated_tool_calls", "strategy_stop", "compaction_failed"),
                                   "origin": "trace"})
    return events


def _transcript_timeline(turn: list[dict]) -> list[dict]:
    events, results = [], {m.get("tool_call_id"): m for m in turn if m["role"] == "tool"}
    for message in turn:
        at = _epoch(message.get("created_at")) or 0
        if message["role"] != "assistant":
            continue
        stats = message.get("stats") or {}
        events.append({"kind": "model_call", "at": at, "model": message.get("model"), "origin": "transcript",
                       "content_chars": len(message.get("content") or ""),
                       "tool_calls": [c.get("name") for c in message.get("tool_calls") or []],
                       "stats": stats.get("turn") or None})
        for call in message.get("tool_calls") or []:
            result = results.get(call.get("id")) or {}
            output = str(result.get("content") or "")
            events.append({"kind": "tool", "at": at, "name": call.get("name"), "origin": "transcript",
                           "arguments": runs.short_json(call.get("arguments") or {}),
                           "ok": result.get("tool_ok") if result else None, "output_chars": len(output),
                           "output_head": output[:runs.MAX_OUTPUT_HEAD]})
    return events


def _summary(timeline: list[dict]) -> dict:
    calls = [e for e in timeline if e["kind"] == "model_call"]
    tools = [e for e in timeline if e["kind"] == "tool"]
    return {
        "model_calls": len(calls), "tool_calls": len(tools),
        "tool_errors": sum(1 for e in tools if e.get("ok") is False),
        "prompt_tokens": sum(e.get("prompt_tokens") or 0 for e in calls),
        "eval_tokens": sum(e.get("eval_tokens") or 0 for e in calls),
        "model_seconds": round(sum(e.get("duration_s") or 0 for e in calls), 2),
        "patches": sum(1 for e in timeline if e["kind"] == "patch"),
        "tests": sum(1 for e in timeline if e["kind"] == "test"),
        "errors": sum(1 for e in timeline if e["kind"] == "error"),
        "decisions": sum(1 for e in timeline if e["kind"] == "decision"),
    }


def _phases(services: SettingsView, conversation_id: str, state: dict, traces: list[str], timeline: list[dict]):
    """C4: where the turn's time went: kept with the run, else from its main trace file, else from the timeline."""
    try:                                         # an imported task state is untrusted: a malformed part is ignored
        if isinstance(state.get("phases"), dict) and TurnPhases.model_validate(state["phases"]):
            return state["phases"]
    except ValidationError:
        pass
    main = [name for name in traces if MAIN_TRACE.match(name)] or traces[:1]
    path = trace_file(traces_root(services.settings), conversation_id, main[0]) if main else None
    return (phase_split.of_records(read_records(path)) if path is not None else None) or phase_split.of_timeline(timeline)


def _verification_cards(turn: list[dict]) -> list[dict]:
    return [a for m in turn if m["role"] == "assistant" for a in (m.get("attachments") or [])
            if isinstance(a, dict) and a.get("kind") in ("verification", "delivery_report")]


def run_view(services: ChatAgenda, conversation_id: str, run_id: str) -> dict | None:
    """Everything the Run page shows for one run (None when it does not exist in this chat)."""
    messages = services.conversations.list_messages(conversation_id)
    store = _store(services)
    notes: list[str] = []
    if run_id.startswith(DERIVED_PREFIX):
        start = next((m for m in messages if m["id"] == run_id[len(DERIVED_PREFIX):] and m["role"] == "user"), None)
        if start is None:
            return None
        turn = _turn_messages(messages, start["seq"])
        following = [m for m in _turn_starts(messages) if m["seq"] > start["seq"]]
        window_end = _epoch(following[0].get("created_at")) if following else None
        traces = traces_in_window(traces_root(services.settings), conversation_id, _epoch(start.get("created_at")) or 0,
                                  window_end)
        timeline = _trace_timeline(services, conversation_id, traces)
        transcript = _transcript_timeline(turn)
        if any(e["kind"] == "model_call" for e in timeline):
            timeline += [e for e in transcript if e["kind"] == "tool" and not any(t["kind"] == "tool" for t in timeline)]
        else:
            timeline += transcript
        notes.append(msg("This turn was not recorded in detail (older turn): the page is rebuilt from the "
                         "conversation and its trace files.") if traces else
                     msg("This turn was not recorded in detail (older turn): the page is rebuilt from the conversation."))
        last_assistant = next((m for m in reversed(turn) if m["role"] == "assistant"), None)
        run = {"id": run_id, "source": "transcript", "status": _derived_status(turn), "stop_detail": "",
               "request": start.get("content") or "", "request_message_id": start["id"],
               "started_at": start.get("created_at"),
               "ended_at": last_assistant.get("created_at") if last_assistant else None,
               "options": {}, "model": last_assistant.get("model") if last_assistant else None,
               "coding": False, "steps": sum(1 for e in timeline if e["kind"] == "model_call"), "checkpoint": None,
               "resumed_from": None}
        state: dict = {}
        cards = _verification_cards(turn)
    else:
        stored = store.run(run_id) if store is not None else None
        if stored is None or stored["conversation_id"] != conversation_id:
            return None
        state = store.state(run_id)
        timeline = store.events(run_id)
        traces = list(stored.get("trace_files") or [])
        if not traces:
            notes.append(msg("No trace file for this turn (trace off, or no problem in errors-only mode): model calls "
                             "come from the run record."))
        start_seq = stored.get("request_seq")
        turn = _turn_messages(messages, start_seq) if start_seq is not None else []
        cards = _verification_cards(turn)
        run = {"id": run_id, "source": "store", "status": stored["status"], "stop_detail": stored.get("stop_detail") or "",
               "request": stored.get("request_text") or "", "request_message_id": stored.get("request_message_id"),
               "started_at": stored["started_at"], "ended_at": stored.get("ended_at"), "options": stored["options"],
               "model": stored.get("model"), "coding": stored["coding"], "steps": stored.get("steps") or 0,
               "checkpoint": (state.get("checkpoint") or {}).get("id"), "resumed_from": stored.get("resumed_from")}
    timeline.sort(key=lambda e: (e.get("at") or 0, e.get("seq", 0)))
    report = state.get("report") or next((c for c in cards if c.get("kind") == "delivery_report"), None)
    latest = [m["id"] for m in _turn_starts(messages)][-1:] == [run.get("request_message_id")]   # Continue: the last turn
    return {
        "run": run, "timeline": timeline, "state": state, "summary": _summary(timeline), "traces": traces,
        "cards": cards, "report": report,
        # CA-3: the evidence bound to the tree it was proven on, with its state when the turn ended (current / stale)
        "proof": state.get("proof") or (report or {}).get("proof"),
        "available": {"store": run["source"] == "store", "trace": bool(traces), "transcript": True},
        "phases": _phases(services, conversation_id, state, traces, timeline),
        "resume": resume_report.build(run, state, timeline, (report or {}).get("tests"), latest=latest),   # point 6
        "notes": [str(n) for n in notes],
    }


# --------------------------------------------------------------------------- #
# Reproduce and handoff
# --------------------------------------------------------------------------- #

async def _drain(stream) -> None:
    async for _ in stream:
        pass


async def start_reproduction(services: UnattendedRun, runner: ChatRunner, conversation_id: str, run_id: str, *, user_id: str | None,
                             display_name: str | None = None, restricted: bool = False,
                             restore_files: bool = False) -> tuple[dict, asyncio.Task]:
    """
    The same request in a NEW chat with the same model / options / effort, started in the background (the
    interface opens the chat and follows the turn). Project state: restored to the restore point of the run
    only when asked (restore_files); otherwise a warning says the files may differ from the original run.
    """
    view = run_view(services, conversation_id, run_id)
    if view is None:
        raise LookupError("run not found")
    source = services.conversations.get_conversation(conversation_id)
    run, options = view["run"], dict(view["run"].get("options") or {})
    request_text = run["request"]
    warnings: list[str] = []
    checkpoint = run.get("checkpoint")
    points = services.checkpoints.list(conversation_id) if getattr(services, "checkpoints", None) else []
    point = next((p for p in points if p["id"] == checkpoint), None) if checkpoint else None
    if point is not None and restore_files:
        restored = services.checkpoints.restore(conversation_id, point["id"])
        warnings.append(str(msg("Project files restored to the state before the original run ({count} files)",
                                count=len(restored))))
    elif point is not None:
        warnings.append(str(msg("The project files are in their current state: restore point #{id} of the original "
                                "chat holds them as they were before the run", id=point["id"])))
    elif source.get("code_folder") or source.get("project_id"):
        warnings.append(str(msg("No restore point for this run: the project files may differ from the original run")))
    start = services.conversations.get_message(run.get("request_message_id")) if run.get("request_message_id") else None
    if start and start.get("attachments"):
        warnings.append(str(msg("The attachments of the original request are not copied to the new chat")))
    if not options:
        warnings.append(str(msg("The options of this older turn were not recorded: the chat's model is used")))
    model = options.get("model") or run.get("model") or source.get("model")
    created = services.conversations.create_conversation(model=model, user_id=user_id,
                                                         project_id=source.get("project_id"))
    services.conversations.update_conversation(created["id"], title=f"{source.get('title') or ''} (reproduced)"[:200],
                                               code_folder=source.get("code_folder"))
    request = ChatTurnRequest(
        conversation_id=created["id"], message=request_text, model=model, think=bool(options.get("think")),
        profile=options.get("profile") or source.get("profile"), effort=options.get("effort") or "normal",
        language=options.get("language"), persona=options.get("persona"), output_style=options.get("output_style"),
        voice_mode=bool(options.get("voice_mode")),
        plan_mode=bool(options.get("plan_mode")), hints=bool(options.get("hints")),
        verification=options.get("verification"),
        computer_access=bool(options.get("computer_access", True)) and not restricted,
        user_id=user_id, user_display_name=display_name, restricted=restricted)
    runner.validate(request)
    job = log_context.DETACHED_JOB + created["id"]       # its turn inherits it: "Stop everything of mine" reaches it
    task = runner._spawn_background(log_context.bound(_drain(runner.stream_turn(request)), job_id=job))
    return ({"conversation_id": created["id"], "warnings": warnings, "checkpoint": checkpoint,
             "options": {key: getattr(request, key) for key in ("model", "effort", "think", "persona", "plan_mode",
                                                                 "verification", "language")}}, task)


def import_task_state(services: ChatAgenda, runner: ChatRunner, data: dict, user_id: str | None,
                      conversation_id: str | None = None) -> dict:
    """A handoff JSON: a new chat (or the given one) with the request and a "Continue" card that resumes from it."""
    store = _store(services)
    if store is None:
        raise ValueError("task store not available")
    options = data.get("options") if isinstance(data, dict) and isinstance(data.get("options"), dict) else {}
    if conversation_id is None:
        conversation = services.conversations.create_conversation(model=options.get("model"), user_id=user_id)
        conversation_id = conversation["id"]
        request = str(data.get("request") or "") if isinstance(data, dict) else ""
        services.conversations.update_conversation(conversation_id, title=(request.splitlines() or ["Imported task"])[0][:80]
                                                   or "Imported task")
    run_id = store.import_state(conversation_id, user_id, data)
    request_text = str(data.get("request") or "")
    if request_text:
        services.conversations.add_message(conversation_id, "user", request_text)
    runner.journal.record_handoff(conversation_id, user_id, request_text,
                                  {k: v for k, v in options.items() if k != "restricted"})
    return {"conversation_id": conversation_id, "run_id": run_id}


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

class ReproduceBody(BaseModel):
    restore_files: bool = False


class ImportBody(BaseModel):
    state: dict
    conversation_id: str | None = None


class TurnKindVoteBody(BaseModel):
    vote: str | None = None              # "up" | "down" | None (undoes the vote)


class TraceBody(BaseModel):
    mode: str = "default"                 # default | off | errors | always


def _view_or_404(services: ChatAgenda, conversation_id: str, run_id: str) -> dict:
    view = run_view(services, conversation_id, run_id)
    if view is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    return view


async def _served(services: ChatAgenda, conversation_id: str, run_id: str) -> dict:
    """The Run view with its proof checked against the files NOW (CA-3: a later edit never keeps the old green)."""
    view = _view_or_404(services, conversation_id, run_id)
    return await asyncio.to_thread(proof_block.served_view, view, conversation_id)


def _download(data: Any, filename: str) -> JSONResponse:
    return JSONResponse(content=json.loads(json.dumps(data, default=str)),
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/import", **typed(TaskStateImported))
async def import_route(body: ImportBody, access: Access = Depends(get_access), runner: ChatRunner = Depends(get_chat_runner),
                       services: ChatAgenda = Depends(get_services)):
    if body.conversation_id:
        owned_conversation(services, body.conversation_id, access.user_id)
    try:
        return import_task_state(services, runner, body.state, access.user_id, body.conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Not a valid task state: {error}", error=str(exc))) from exc


@router.get("/trajectories", dependencies=[Depends(require_owner)])
async def labelled_trajectories(since: str | None = None, label: str | None = None,
                                services: ChatAgenda = Depends(get_services)):
    """
    Owner only: the labelled coding turns (agent.trajectory_labels, engine/agents/runs/trajectory_labels.py) as JSON Lines,
    secrets masked, only the owner's chats. A summary line ({"summary": ...}) comes first. Nothing is trained.
    """
    from fastapi.responses import Response
    from engine.agents.runs import trajectory_labels

    store = _store(services)
    if store is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    labels = tuple(part for part in (label or "").split(",") if part in trajectory_labels.LABELS) or trajectory_labels.LABELS
    lines, summary = await asyncio.to_thread(trajectory_labels.export_labelled, services, store, since=since, labels=labels)
    body = "".join(json.dumps(item, ensure_ascii=False, default=str) + "\n" for item in [{"summary": summary}, *lines])
    return Response(body, media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="carlegid-trajectories.jsonl"'})


@router.get("/{conversation_id}", **typed(RunList))
async def runs_of_chat(conversation_id: str, access: Access = Depends(get_access),
                       services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return {"runs": list_runs(services, conversation_id)}


@router.get("/{conversation_id}/trace", **typed(TraceMode))
async def chat_trace(conversation_id: str, access: Access = Depends(get_access), services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    store = _store(services)
    return {"mode": store.trace_mode(conversation_id) if store else None,
            "default": normalize_mode(getattr(services.settings.agent, "trace", "errors"))}


@router.put("/{conversation_id}/trace", dependencies=[Depends(require_owner)], **typed(TraceMode))
async def set_chat_trace(conversation_id: str, body: TraceBody, access: Access = Depends(get_access),
                         services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    store = _store(services)
    if store is None:
        raise HTTPException(status_code=503, detail=msg("Run records are not available"))
    if body.mode not in ("default", *runs.TRACE_MODES):
        raise HTTPException(status_code=400, detail=msg("Unknown trace mode"))
    return {"mode": store.set_trace_mode(conversation_id, None if body.mode == "default" else body.mode)}


@router.get("/{conversation_id}/message/{message_id}", **typed(RunView))
async def run_of_message(conversation_id: str, message_id: str, access: Access = Depends(get_access),
                         services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    run_id = run_id_for_message(services, conversation_id, message_id)
    if run_id is None:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    return await _served(services, conversation_id, run_id)


@router.get("/{conversation_id}/run/{run_id}", **typed(RunView))
async def run_route(conversation_id: str, run_id: str, access: Access = Depends(get_access),
                    services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return await _served(services, conversation_id, run_id)


@router.get("/{conversation_id}/run/{run_id}/export")
async def export_run(conversation_id: str, run_id: str, access: Access = Depends(get_access),
                     services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return _download(await _served(services, conversation_id, run_id), f"run_{run_id[:16]}.json")


@router.get("/{conversation_id}/run/{run_id}/bundle")
async def diagnostic_bundle(conversation_id: str, run_id: str, access: Access = Depends(get_access),
                            services: ChatAgenda = Depends(get_services)):
    """Everything needed to diagnose a turn elsewhere (run, timeline, state, cards), with the secrets masked."""
    from engine.coding.verification.security.secret_scan import mask_secrets

    owned_conversation(services, conversation_id, access.user_id)
    view = await _served(services, conversation_id, run_id)
    bundle = {"carlegid": "diagnostic bundle", "conversation_id": conversation_id, "generated_at": utc_now_iso(), **view}
    masked, hits = mask_secrets(json.dumps(bundle, ensure_ascii=False, default=str))
    data = json.loads(masked)
    data["secrets_masked"] = len(hits)
    return _download(data, f"carlegid-run-{run_id}-bundle.json")


@router.get("/{conversation_id}/run/{run_id}/task-state")
async def export_task_state(conversation_id: str, run_id: str, access: Access = Depends(get_access),
                            services: ChatAgenda = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    store = _store(services)
    run = store.run(run_id) if store is not None and not run_id.startswith(DERIVED_PREFIX) else None
    if run is None or run["conversation_id"] != conversation_id:
        raise HTTPException(status_code=404, detail=msg("No saved task state for this turn"))
    return _download(store.export_state(run_id), f"task_state_{run_id[:16]}.json")


@router.post("/{conversation_id}/run/{run_id}/reproduce", **typed(Reproduction))
async def reproduce_route(conversation_id: str, run_id: str, body: ReproduceBody, access: Access = Depends(get_access),
                          runner: ChatRunner = Depends(get_chat_runner), services: UnattendedRun = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    try:
        result, _ = await start_reproduction(
            services, runner, conversation_id, run_id, user_id=access.user_id,
            display_name=access.user["display_name"] if access.user else None, restricted=access.restricted,
            restore_files=body.restore_files and not access.restricted)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=msg("Run not found")) from exc
    except ChatAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc
    return result


# --------------------------------------------------------------------------- #
# Thumbs on the kind of a turn (per user: a user votes only on the turns of their own chats)
# --------------------------------------------------------------------------- #

@router.get("/{conversation_id}/turn-kind-votes", **typed(TurnKindVotes))
async def turn_kind_votes(conversation_id: str, access: Access = Depends(get_access),
                          services: ChatMemory = Depends(get_services)):
    from engine.coding.turn import turn_kind_votes as votes

    owned_conversation(services, conversation_id, access.user_id)
    enabled = votes.enabled(services.settings)
    store = votes.store_for(services) if enabled else None
    return {"enabled": enabled, "votes": store.votes_for(access.user_id, conversation_id) if store else {}}


@router.put("/{conversation_id}/run/{run_id}/turn-kind-vote", **typed(TurnKindVote))
async def vote_turn_kind(conversation_id: str, run_id: str, body: TurnKindVoteBody, access: Access = Depends(get_access),
                         services: ChatAgenda = Depends(get_services)):
    from engine.coding.turn import turn_kind_votes as votes
    from engine.coding.turn.conversation_detection import PART

    owned_conversation(services, conversation_id, access.user_id)
    if not votes.enabled(services.settings):
        raise HTTPException(status_code=409, detail=msg("Votes on the turn kind are off"))
    if body.vote not in (None, votes.UP, votes.DOWN):
        raise HTTPException(status_code=400, detail=msg("Unknown vote"))
    runs_store = _store(services)
    run = runs_store.run(run_id) if runs_store is not None and not run_id.startswith(DERIVED_PREFIX) else None
    if run is None or run["conversation_id"] != conversation_id:
        raise HTTPException(status_code=404, detail=msg("Run not found"))
    part = runs_store.state(run_id).get(PART) or {}
    shown = str(part.get("kind") or "")
    if shown not in votes.VOTABLE:
        raise HTTPException(status_code=400, detail=msg("This turn has no conversation or coding kind"))
    store = votes.store_for(services)
    if store is None:
        raise HTTPException(status_code=503, detail=msg("Run records are not available"))
    # Coding decided by one ambiguous word alone: a thumbs down marks it "not a code word" for this user
    ambiguous = [str(word) for word in part.get("ambiguous_words") or []][:8]
    vote = store.vote(access.user_id, conversation_id, run_id, run.get("request_text") or "", shown, body.vote,
                      ambiguous_words=ambiguous)
    return {"vote": vote, "kind": shown, "labelled_kind": votes.labelled_kind(shown, vote) if vote else None}
