"""
Record mode routes (engine/assistant/speech/recording.py): a long recording of a meeting or lecture in a chat.

  POST   /api/record/start                       {conversation_id, consent: true, language} -> the new recording
  POST   /api/record/{id}/chunk                  one audio chunk (multipart: audio, index): transcribed in background
  GET    /api/record/{id}                        state, live transcript, notes document, action items
  POST   /api/record/{id}/stop                   stops it: accurate pass (only if on disk), then the notes
  GET    /api/record/{id}/transcript             the transcript as a Markdown file
  GET    /api/record/{id}/timeline               each chunk's timed segments (and words): the player (GRK-15)
  GET    /api/record/{id}/chunks/{n}/audio       the audio of one chunk, as it was recorded (the player)
  POST   /api/record/{id}/actions/{n}            an action item -> reminder or calendar event (confirmed in a dialog)
  DELETE /api/record/{id}                        deletes the audio and the transcript (the user's own request)
  GET    /api/record/conversation/{chat_id}      the recordings of a chat

Per user: a recording belongs to the user who owns its chat; another user (also the owner of CarlEgid reaching a
network user's chat) gets 404, like for the chats themselves.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.devices import ActionScheduled, ChunkReceived, RecordTimeline, Recording, RecordingStarted
from engine.api.contracts.records import Deleted
from engine.api.dependencies import get_access, get_services, owned_conversation, read_upload
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.assistant.speech.recording import MAX_CHUNK_BYTES, RecordingError, public, recording_service
from engine.core.service_views import Recordings

router = APIRouter(prefix="/api/record", tags=["record"])


class StartBody(BaseModel):
    conversation_id: str
    consent: bool = False              # the user confirmed the consent notice (everyone present knows and agrees)
    language: str = ""


class StopBody(BaseModel):
    language: str = ""                 # interface language: the notes are written in it


class ActionBody(BaseModel):
    kind: str                          # reminder | event
    title: str
    at: str                            # local date and time YYYY-MM-DDTHH:MM
    minutes: int = 60                  # length of a calendar event


def _language_name(code: str) -> str:
    from engine.agents.prompts.prompts import LANGUAGE_NAMES
    return LANGUAGE_NAMES.get((code or "").strip().lower()[:2], "English")


def _owned(services: Recordings, recording_id: str, user_id: str | None) -> dict:
    """The recording if the user owns its chat (404 otherwise: its existence is not revealed)."""
    recording = recording_service(services).store.get(recording_id)
    if recording is None or recording.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("Recording not found"))
    owned_conversation(services, recording["conversation_id"], user_id)
    return recording


@router.post("/start", **typed(RecordingStarted))
async def start(body: StartBody, access: Access = Depends(get_access), services: Recordings = Depends(get_services)):
    conversation = owned_conversation(services, body.conversation_id, access.user_id)
    if conversation.get("temporary"):           # its audio, transcript and notes would be kept beyond the chat
        raise HTTPException(status_code=409, detail=msg(
            "A temporary chat cannot record: a recording is kept beyond the chat. Use an ordinary chat."))
    if not body.consent:
        raise HTTPException(status_code=400, detail=msg("Confirm that everyone present knows they are being recorded"))
    service = recording_service(services)
    recording = service.start(body.conversation_id, access.user_id, body.language)
    return {**public(recording), "max_minutes": service.max_minutes}


@router.post("/{recording_id}/chunk", **typed(ChunkReceived))
async def upload_chunk(recording_id: str, audio: UploadFile = File(...), index: int = Form(...),
                       access: Access = Depends(get_access), services: Recordings = Depends(get_services)):
    recording = _owned(services, recording_id, access.user_id)
    data = await read_upload(audio, MAX_CHUNK_BYTES)
    try:
        updated = await recording_service(services).add_chunk_async(recording, index, data, audio.content_type or "")
    except RecordingError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    return {"index": index, "chunks": len(updated["chunks"]) if updated else 0}


@router.get("/conversation/{conversation_id}")
async def list_recordings(conversation_id: str, access: Access = Depends(get_access),
                          services: Recordings = Depends(get_services)):
    owned_conversation(services, conversation_id, access.user_id)
    return [public(item) for item in recording_service(services).store.list_for_conversation(conversation_id)
            if item.get("user_id") == access.user_id]


@router.get("/{recording_id}", **typed(Recording))
async def get_recording(recording_id: str, access: Access = Depends(get_access),
                        services: Recordings = Depends(get_services)):
    return public(_owned(services, recording_id, access.user_id))


@router.post("/{recording_id}/stop", **typed(Recording))
async def stop(recording_id: str, body: StopBody | None = None, access: Access = Depends(get_access),
               services: Recordings = Depends(get_services)):
    recording = _owned(services, recording_id, access.user_id)
    language = (body.language if body else "") or recording.get("language") or ""
    try:
        return public(recording_service(services).finish(recording, _language_name(language)))
    except RecordingError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc


@router.get("/{recording_id}/transcript")
async def transcript(recording_id: str, access: Access = Depends(get_access), services: Recordings = Depends(get_services)):
    from engine.assistant.speech.recording import transcript_markdown
    recording = _owned(services, recording_id, access.user_id)
    text = transcript_markdown(recording["chunks"], float(recording.get("chunk_s") or 30))
    return Response(content=text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="transcript-{recording_id[:8]}.md"'})


@router.get("/{recording_id}/timeline", **typed(RecordTimeline))
async def timeline(recording_id: str, access: Access = Depends(get_access), services: Recordings = Depends(get_services)):
    from engine.assistant.speech.record_timeline import timeline as chunks_timeline
    recording = _owned(services, recording_id, access.user_id)
    return {"chunk_s": float(recording.get("chunk_s") or 30),
            "chunks": chunks_timeline(recording["chunks"], float(recording.get("chunk_s") or 30))}


AUDIO_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
               ".wav": "audio/wav", ".mp3": "audio/mpeg"}


@router.get("/{recording_id}/chunks/{index}/audio")
async def chunk_audio(recording_id: str, index: int, access: Access = Depends(get_access),
                      services: Recordings = Depends(get_services)):
    from pathlib import Path

    recording = _owned(services, recording_id, access.user_id)
    chunk = next((c for c in recording["chunks"] if c["index"] == index and c.get("file")), None)
    if chunk is None:
        raise HTTPException(status_code=404, detail=msg("Recording not found"))
    suffix = Path(chunk["file"]).suffix.lower()
    path = recording_service(services).store.chunk_path(recording, index, suffix)
    if suffix not in AUDIO_TYPES or not path.is_file():
        raise HTTPException(status_code=404, detail=msg("Recording not found"))
    return FileResponse(path, media_type=AUDIO_TYPES[suffix], headers={"Cache-Control": "private, max-age=3600"})


@router.post("/{recording_id}/actions/{number}", **typed(ActionScheduled))
async def action_to_schedule(recording_id: str, number: int, body: ActionBody, access: Access = Depends(get_access),
                             services: Recordings = Depends(get_services)):
    """
    An action item of the notes becomes a reminder (the same store as schedule_task) or a calendar event (the same
    as calendar_add_event): the user confirmed the title and the time in the dialog of the record panel.
    """
    from engine.assistant.personal.calendar_store import CalendarError
    from engine.assistant.scheduler.schedule_rules import ScheduleError

    recording = _owned(services, recording_id, access.user_id)
    actions = list(recording.get("actions") or [])
    if not 0 <= number < len(actions):
        raise HTTPException(status_code=404, detail=msg("Action item not found"))
    title = body.title.strip()[:200] or actions[number]["text"][:200]
    try:
        if body.kind == "reminder":
            created = services.scheduler.tasks.create(access.user_id, title, "reminder", actions[number]["text"],
                                                      "once", {"at": body.at})
        elif body.kind == "event":
            start_at = datetime.strptime(body.at.strip()[:16], "%Y-%m-%dT%H:%M")
            end_at = start_at + timedelta(minutes=max(5, min(body.minutes, 24 * 60)))
            created = await services.calendar.add_event_async(
                access.user_id, title, start_at.strftime("%Y-%m-%dT%H:%M"), end_at.strftime("%Y-%m-%dT%H:%M"), "",
                actions[number]["text"], sync_external=access.owner)
        else:
            raise HTTPException(status_code=400, detail=msg("Unknown kind"))
    except (ScheduleError, CalendarError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc)) from exc
    actions[number] = {**actions[number], "done": body.kind, "ref": created.get("id")}
    recording_service(services).store.update(recording_id, actions=actions)
    return {"action": actions[number]}


@router.delete("/{recording_id}", **typed(Deleted))
async def delete_recording(recording_id: str, access: Access = Depends(get_access),
                           services: Recordings = Depends(get_services)):
    """Deletes the audio and the transcript of the recording (the notes document of the chat stays)."""
    recording = _owned(services, recording_id, access.user_id)
    if recording["state"] not in ("recording", "done", "error"):
        raise HTTPException(status_code=409, detail=msg("Wait until the notes are written"))
    return {"deleted": recording_service(services).store.delete(recording)}
