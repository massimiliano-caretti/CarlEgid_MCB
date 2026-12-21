"""
The desktop app capture on this computer, owner only (engine/tools/desktop/app_capture.py, A63-17): Settings shows it
next to the camera and screen settings. And the chat's Desktop chip (desktop_agent.enabled, DESK-02).

  GET /api/system/desktop-capture        the switches (agent.desktop_app_capture, agent.desktop_background_input) and,
                                         for the window picture, the app's text and the background input: available /
                                         unavailable / not_verified with why. Read only: probing changes nothing
  GET /api/system/desktop-agent/chat     ?conversation_id=: the chat's Desktop chip (on / off), its mode and its running
                                         session. The chip and the mode are kept across restarts (chat_store.py:
                                         data/desktop_chats.json); after a restart no session runs
  PUT /api/system/desktop-agent/chat     {conversation_id, on}: on = the chat may open a desktop session (every action
                                         still through engine/tools/desktop/gate.py); off = its session stops at once
                                         (inputs released) and no new one starts. The local owner only (this computer);
                                         404 while desktop_agent.enabled is off. engine/tools/desktop/session.py is
                                         imported here, on use: never at start-up (chat_mode.py with it)
  PUT /api/system/desktop-agent/mode     {conversation_id, mode}: the mode picker next to the chip (guide | simulation |
                                         background | direct), the local owner only; the model never sets it. Direct
                                         where it is not offered: 409 with why. A running session of another mode
                                         ends at once; the chat's next desktop step opens one in the new mode
  WS  /api/system/desktop-agent/voice    ?conversation_id=&mode=ptt|continuous&language=: the Desktop voice (DESK-10,
                                         desktop_agent.voice): 16-bit PCM 16 kHz mono in, JSON events out
                                         (engine/tools/desktop/voice_control.py). The local owner only, the chip on;
                                         checked in its body (a WebSocket gets no router dependency), closed 4403 /
                                         4404 / 4409 otherwise. Client messages: {"type": "press" | "release" |
                                         "cancel" | "resume" | "said_end"}, {"type": "mute", "on"}, {"type": "said",
                                         "text"} (what CarlEgid's voice is saying: its echo is never a command),
                                         {"type": "mode", "mode"}
  POST /api/system/desktop-agent/voice/file   an audio file through the same path (form: conversation_id, audio,
                                         language): the events, each final's decision and goal
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import DesktopAgentChat, DesktopCaptureState, DesktopVoiceFile
from engine.api.dependencies import get_chat_runner, get_services, owned_conversation, read_upload, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, MediaBackends, SettingsView
from engine.security.auth.access_policy import Access

logger = logging.getLogger(__name__)
# the HTTP routes are the owner's (route by route: a WebSocket cannot take the dependency, it checks in its body)
router = APIRouter(prefix="/api/system", tags=["system"])
OWNER = [Depends(require_owner)]
VOICE_FILE_BYTES = 20 * 1024 * 1024          # an audio file for the Desktop voice: a few minutes at most
CLOSE_FORBIDDEN, CLOSE_OFF, CLOSE_CHIP = 4403, 4404, 4409


class DesktopChatBody(BaseModel):
    conversation_id: str
    on: bool


class DesktopModeBody(BaseModel):
    conversation_id: str
    mode: str


@router.get("/desktop-capture", **typed(DesktopCaptureState), dependencies=OWNER)
async def desktop_capture_state(services: SettingsView = Depends(get_services)):
    from engine.tools.desktop.app_capture import capability

    return await capability(services.settings)


# --------------------------------------------------------------------------- #
# The chat's Desktop chip (DESK-02)
# --------------------------------------------------------------------------- #

def _desktop_chat(services: ConversationStorage, access: Access, conversation_id: str) -> str:
    if not getattr(getattr(services.settings, "desktop_agent", None), "enabled", False):
        raise HTTPException(status_code=404, detail=msg("The desktop agent is off (desktop_agent.enabled)."))
    if not access.local:
        raise HTTPException(status_code=403, detail=msg("The desktop agent is controlled from this computer only."))
    chat = owned_conversation(services, conversation_id, access.user_id)["id"]
    from engine.tools.desktop import chat_store

    chat_store.bind(services.settings)                   # the chips and modes saved across restarts
    return chat


@router.get("/desktop-agent/chat", **typed(DesktopAgentChat), dependencies=OWNER)
async def desktop_agent_chat(conversation_id: str, access: Access = Depends(require_owner),
                             services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, conversation_id)
    from engine.tools.desktop import chat_mode

    return chat_mode.chat_state(chat, services.settings.desktop_agent)


@router.put("/desktop-agent/chat", **typed(DesktopAgentChat), dependencies=OWNER)
async def set_desktop_agent_chat(body: DesktopChatBody, access: Access = Depends(require_owner),
                                 services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, body.conversation_id)
    from engine.tools.desktop import chat_mode, session

    session.set_chat(chat, body.on)
    return chat_mode.chat_state(chat, services.settings.desktop_agent)


@router.put("/desktop-agent/mode", **typed(DesktopAgentChat), dependencies=OWNER)
async def set_desktop_agent_mode(body: DesktopModeBody, access: Access = Depends(require_owner),
                                 services: ConversationStorage = Depends(get_services)):
    chat = _desktop_chat(services, access, body.conversation_id)
    from engine.tools.desktop import chat_mode, modes, session

    if body.mode not in modes.MODES:
        raise HTTPException(status_code=422, detail=msg("Unknown desktop mode."))
    try:
        return chat_mode.set_mode(chat, body.mode, services.settings.desktop_agent)
    except session.SessionRefused:
        raise HTTPException(status_code=409, detail=msg("Direct control is not available on this desktop.")) from None


# --------------------------------------------------------------------------- #
# The Desktop voice (DESK-10)
# --------------------------------------------------------------------------- #

def _voice_on(settings) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, "voice", False) is True


def _chip_on(settings, chat: str) -> bool:
    from engine.tools.desktop import chat_store

    chat_store.bind(settings)
    return chat_store.on(chat)


@router.post("/desktop-agent/voice/file", dependencies=OWNER, **typed(DesktopVoiceFile))
async def desktop_voice_file(conversation_id: str = Form(...), audio: UploadFile = File(...),
                             language: str | None = Form(None), access: Access = Depends(require_owner),
                             services: ConversationStorage = Depends(get_services), runner=Depends(get_chat_runner)):
    """An audio file as the Desktop voice hears it (partials at the same offsets as live, the endpoints, the final
    decisions); nothing is sent to the desktop here: a goal is the interface's next message, a stop is the stop."""
    chat = _desktop_chat(services, access, conversation_id)
    if not _voice_on(services.settings):
        raise HTTPException(status_code=404, detail=msg("The Desktop voice is off (desktop_agent.voice)."))
    if not _chip_on(services.settings, chat):
        raise HTTPException(status_code=409, detail=msg("Turn on Desktop in the chat's top bar first."))
    data = await read_upload(audio, VOICE_FILE_BYTES)
    if not data:
        raise HTTPException(status_code=400, detail=msg("Empty audio"))
    if not services.stt.fast_model_on_disk():
        raise HTTPException(status_code=409, headers={"X-Speech-Model": "missing"}, detail=msg(
            "The speech recognition model {model} is not on this computer yet. CarlEgid downloads it once, only with "
            "your OK; then it works offline.", model=services.stt.model_name()))
    from engine.assistant.speech.speech_to_text import decode_audio
    from engine.tools.desktop import voice_control, voice_stream

    try:
        samples = await asyncio.to_thread(decode_audio, data)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=msg("The audio could not be read: {error}", error=str(exc)[:200]))
    events: list[dict] = []

    async def emit(event: dict) -> None:
        events.append(event)
    voice = voice_control.VoiceChat(services.settings, runner, chat, emit, language=language)
    recogniser = voice.recogniser(voice_stream.stt_transcriber(services.stt), voice_stream.FILE, offline=True)
    try:
        await voice_stream.recognise_file(samples, recogniser)
    finally:
        recogniser.close()
        voice.close()
    return {"events": events, "heard": any(event.get("event") == "final" for event in events)}


@router.websocket("/desktop-agent/voice")
async def desktop_voice(websocket: WebSocket):
    """The Desktop voice's microphone stream (see the module's docstring). Reviewed as reachable: it refuses anyone
    but the local owner of the chat before accepting (tests/unit/api/network_reachable.py)."""
    services = websocket.app.state.services
    from engine.api.dependencies import session_token
    from engine.security.auth.access_policy import is_local_request

    access = Access(user=services.users.user_for_token(session_token(websocket)), local=is_local_request(websocket))
    if not (access.owner and access.local):
        await websocket.close(code=CLOSE_FORBIDDEN)
        return
    if not _voice_on(services.settings):
        await websocket.close(code=CLOSE_OFF)
        return
    params = websocket.query_params
    try:
        chat = owned_conversation(services, params.get("conversation_id") or "", access.user_id)["id"]
    except HTTPException:
        await websocket.close(code=CLOSE_OFF)
        return
    if not _chip_on(services.settings, chat):
        await websocket.close(code=CLOSE_CHIP)
        return
    await websocket.accept()
    from engine.tools.desktop import voice_stream

    if not services.stt.fast_model_on_disk():
        problem = msg("The speech recognition model {model} is not on this computer yet.", model=services.stt.model_name())
        await websocket.send_json({"event": "error", "code": "speech_model_missing", "message": problem})
        await websocket.close()
        return
    continuous = getattr(services.settings.desktop_agent, "voice_continuous", False) is True
    mode = voice_stream.CONTINUOUS if params.get("mode") == "continuous" and continuous else voice_stream.PTT
    await _voice_session(websocket, services, chat, mode, continuous, params.get("language") or None)


async def _voice_session(websocket: WebSocket, services: MediaBackends, chat: str, mode: str, continuous: bool,
                         language: str | None) -> None:
    from engine.tools.desktop import voice_control, voice_stream
    from engine.tools.desktop.voice_endpoint import pcm16_to_float

    lock = asyncio.Lock()

    async def emit(event: dict) -> None:
        async with lock:
            try:
                await websocket.send_json(event)
            except Exception:                        # the page went away: the session ends below
                pass
    voice = voice_control.VoiceChat(services.settings, websocket.app.state.chat_runner, chat, emit, language=language)
    recogniser = voice.recogniser(voice_stream.stt_transcriber(services.stt), mode)
    queue: asyncio.Queue = asyncio.Queue(maxsize=2000)

    async def work() -> None:
        while True:
            kind, value = await queue.get()
            try:
                if kind == "audio":
                    await recogniser.feed(value)
                elif kind == "press":
                    await recogniser.press()
                elif kind == "release":
                    await recogniser.release()
            except Exception as exc:                 # one bad piece never ends the microphone
                logger.warning("Desktop voice: %s", exc)
    worker = asyncio.create_task(work())
    await emit({"event": "ready", "mode": mode, "continuous": continuous})
    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes") is not None:
                if not voice.muted and not queue.full():
                    queue.put_nowait(("audio", pcm16_to_float(message["bytes"])))
                continue
            try:
                body = json.loads(message.get("text") or "{}")
            except ValueError:
                continue
            kind = body.get("type") if isinstance(body, dict) else None
            if kind in ("press", "release"):
                await queue.put((kind, None))            # never dropped (audio may be, past 200 s queued)
            elif kind == "cancel":
                recogniser.active = False
            elif kind == "mute":
                await voice.mute(bool(body.get("on")))
            elif kind == "said":
                voice.said(str(body.get("text") or ""))
            elif kind == "said_end":
                voice.said_end()
            elif kind == "resume":
                await voice.resume()
            elif kind == "mode" and body.get("mode") in (voice_stream.PTT, voice_stream.CONTINUOUS):
                recogniser.mode = body["mode"] if continuous else voice_stream.PTT
                await emit({"event": "mode", "mode": recogniser.mode})
    except WebSocketDisconnect:
        pass
    finally:
        worker.cancel()
        recogniser.close()
        voice.close()
