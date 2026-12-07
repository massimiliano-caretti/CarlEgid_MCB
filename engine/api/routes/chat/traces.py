"""
Turn traces (engine/agents/runs/turn_trace.py): list and download the JSONL files of a chat, or read one as a JSON
timeline without the prompts (GET /api/traces/{chat}/{name}/timeline: carlegid_sdk.trace in notebooks, S4), with
the turn's phases (where its time went: engine/agents/runs/phase_split.py, C4).

Reserved for the owner: a trace holds the exact prompts sent to the model (system prompt,
memories, tool results), which is diagnostic material for whoever runs CarlEgid.
"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from engine.agents.runs.phase_split import of_records
from engine.agents.runs.turn_trace import list_traces, timeline, trace_file, traces_root
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.api.contracts import typed
from engine.api.contracts.chat import TraceFile, TraceTimeline
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/traces", tags=["traces"], dependencies=[Depends(require_owner)])


@router.get("/{conversation_id}", **typed(list[TraceFile]))
async def traces_of_chat(conversation_id: str, services: SettingsView = Depends(get_services)):
    """Trace files of a chat, newest first (name, size, modification time)."""
    return list_traces(traces_root(services.settings), conversation_id)


@router.get("/{conversation_id}/{name}/timeline", **typed(TraceTimeline))
async def trace_timeline(conversation_id: str, name: str, services: SettingsView = Depends(get_services)):
    """
    One trace file ("latest" = the newest) as its records without the prompts: calls, tools, events, timings, and
    its phases (seconds of waiting, prefill, decode, tools, overhead; null when the file has no call).
    """
    path = trace_file(traces_root(services.settings), conversation_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail=msg("Trace not found"))
    records = timeline(path)
    return {"name": path.name, "records": records, "phases": of_records(records)}


@router.get("/{conversation_id}/{name}")
async def download_trace(conversation_id: str, name: str, services: SettingsView = Depends(get_services)):
    """One trace file ("latest" = the newest of the chat)."""
    path = trace_file(traces_root(services.settings), conversation_id, name)
    if path is None:
        raise HTTPException(status_code=404, detail=msg("Trace not found"))
    return FileResponse(path, filename=f"trace_{path.parent.name}_{path.name}", media_type="application/x-ndjson")
