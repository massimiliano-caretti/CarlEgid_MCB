"""
Speech routes: transcription from the microphone and speech synthesis of the answers.

Per-chat speech override ("speak slower / faster / shorter", engine/assistant/speech/speech_override.py):
  POST /override      applies a command to a chat of the user and returns the new override
  /synthesize with the chat's id reads at the chat's speed (no override = the persona's speed, as before)
Her pace chosen by the listener (engine/assistant/speech/voice_tempo.py): GET / POST /tempo, applied on top of every
reading of /synthesize (a saved voice's clip time-stretched); a preview with explicit values is never changed.
With her animated photograph's visemes on (integrations.avatar_photo.visemes, owner only), /synthesize also keeps the
clip for her mouth (engine/integrations/lipsync/store.py; a Kokoro voice tells its phonemes' timings too).
The pronunciation dictionary (UNS-24, engine/assistant/speech/pronunciation.py) applies to every reading: the shared
entries and the reader's own; `pronunciation` carries the editor's unsaved entries for its "listen".
With personality.voice_prosody on (R15.14, engine/assistant/speech/voice_prosody.py), her own voice follows her core
affect (rate, pitch, range, loudness, a saved voice's expressiveness) and starts without a silence of the engine's
own; the response says what was applied in X-Prosody.
Speaker "carlegid" asks for the Entity's own voice (speech.carlegid_voice, engine/assistant/speech/answering_voice.py;
his companion window for VS Code, interface/companion.html), unless the persona has a voice of its own, without
prosody; any other reading uses the persona's or the requested voice.

Dictation for coding: /transcribe with the chat's conversation_id fixes the text to the user's custom words and, in a
chat with a code folder, to the spoken punctuation and the project's symbols (engine/assistant/speech/code_dictation.py).

Speech model (D80): the fast recognition model is never downloaded without the user's OK. /transcribe answers 409
with the header X-Speech-Model: missing while it is not on this computer; the interface asks the owner and calls
  POST /model/download  (owner only) records the consent and downloads it once (then it works offline)
"""

import asyncio
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel

from engine.api.contracts.device_inputs import SpeechModelDownload, SpeechOverride, SpeechTempo
from engine.api.dependencies import (current_user_id, get_access, get_services, owned_conversation, read_upload,
                                     require_owner)
from engine.api.network_limits import audio_max_bytes, check_tts_text, heavy_slot
from engine.security.auth.access_policy import Access
from engine.core.i18n import localization_fields, msg
from engine.assistant.speech.text_to_speech import lexicon, markdown_to_speech_text
from engine.api.routes.devices.pronunciation import checked as checked_pronunciation
from engine.assistant.speech import speech_override
from engine.assistant.speech import answering_voice, clone_engines, voice_prosody, voice_tempo
from engine.assistant.speech.cloned_voice import ClonedVoiceError, consented_reference, speak_saved
from engine.assistant.style.personas import SAVED_VOICE_PREFIX, voice_settings
from engine.api.contracts.records import SpeechReady, Transcript
from engine.api.contracts import typed
from engine.core.service_views import ChatMedia, ConversationStorage, MediaBackends, SandboxMedia, SpokenAnswer
from engine.integrations import avatar_photo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/speech", tags=["speech"])


class SynthesisRequest(BaseModel):
    text: str
    voice: str | None = None
    persona: str | None = None          # voice personality: its voice, speed, pitch and expressiveness
    language: str | None = None         # language of the text (used by the saved voices)
    # Overrides of the persona's values (persona editor preview); None = the persona's or the natural ones
    speed: float | None = None
    pitch: float | None = None
    expressiveness: float | None = None
    conversation_id: str | None = None  # the chat being read: its speech override applies (speech_override.py)
    speaker: str | None = None          # "carlegid": CarlEgid's own voice whatever the self (his companion window)
    pronunciation: dict | None = None   # the dictionary editor's unsaved entries {scope, entries} (its "listen")


class TempoRequest(BaseModel):
    tempo: float                        # her pace, 0.5-2.0 (1 = natural)


class OverrideRequest(BaseModel):
    conversation_id: str
    command: str                        # slower | faster | shorter | longer | reset


MAX_AUDIO_BYTES = 200 * 1024 * 1024          # about an hour of uncompressed 16 kHz audio, many hours compressed


@router.post("/transcribe", **typed(Transcript))
async def transcribe(audio: UploadFile = File(...), language: str | None = Form(None),
                     services: ChatMedia = Depends(get_services), access: Access = Depends(get_access),
                     conversation_id: str | None = Form(None)):
    # network users: a smaller audio and one heavy request at a time (engine/api/network_limits.py)
    data = await read_upload(audio, audio_max_bytes(services.settings, access, MAX_AUDIO_BYTES))
    if not data:
        raise HTTPException(status_code=400, detail=msg("Empty audio"))
    if not services.stt.fast_model_on_disk():
        raise HTTPException(status_code=409, headers={"X-Speech-Model": "missing"}, detail=msg(
            "The speech recognition model {model} is not on this computer yet. CarlEgid downloads it once, only with "
            "your OK; then it works offline.", model=services.stt.model_name()))
    async with heavy_slot(services.settings, access):
        text = await asyncio.to_thread(services.stt.transcribe, data, language)
    return {"text": await _dictation_fixed(services, access, text, language, conversation_id)}


async def _dictation_fixed(services: ConversationStorage, access: Access, text: str, language: str | None,
                           conversation_id: str | None) -> str:
    """
    Dictation for coding (engine/assistant/speech/code_dictation.py): the custom words always, and in a chat of the
    user with a code folder the spoken punctuation and the project's symbols. Nothing to apply = the text unchanged.
    """
    from engine.assistant.speech import code_dictation, dictation_vocabulary

    speech = services.settings.speech
    if not text or not getattr(speech, "code_dictation", True):
        return text
    chat_id = conversation_id if isinstance(conversation_id, str) else None
    conversation = services.conversations.get_conversation(chat_id) if chat_id else None
    if conversation is not None and not services.conversations.belongs_to(conversation, access.user_id):
        conversation = None                          # another user's chat: only the custom words
    owner = not access.restricted
    if conversation is None and not dictation_vocabulary.custom_words(services.settings):
        return text
    try:
        vocabulary = await asyncio.to_thread(dictation_vocabulary.vocabulary_for, services.settings,
                                             services.conversations, conversation, owner)
        code = dictation_vocabulary.code_folder(conversation, owner) is not None
        return code_dictation.fix_dictation(text, vocabulary, language, code=code)
    except Exception as exc:                         # a help: the plain transcription is never lost
        logger.warning("Dictation not fixed: %s", exc)
        return text


@router.post("/prepare", **typed(SpeechReady))
async def prepare(services: MediaBackends = Depends(get_services)):
    """The microphone was pressed: the fast model loads now, while the person speaks (P2-6). {ready}."""
    if not services.stt.fast_model_on_disk():
        return {"ready": False}
    return {"ready": await asyncio.to_thread(services.stt.preload)}


@router.post("/model/download", dependencies=[Depends(require_owner)], **typed(SpeechModelDownload))
async def download_model(user_id: str | None = Depends(current_user_id),
                         services: SandboxMedia = Depends(get_services)):
    """The owner allowed the one-time download of the fast speech model (the microphone button's confirmation)."""
    from engine.assistant.speech.model_download import grant_download

    if services.stt.fast_model_on_disk():
        return {"ok": True, "downloaded": False}
    grant_download(services, user_id)
    try:
        await asyncio.to_thread(services.stt.download_fast_model)
    except Exception as exc:
        logger.warning("Speech model not downloaded: %s", exc)
        raise HTTPException(status_code=502, detail=msg("The speech recognition model could not be downloaded: "
                                                        "{error}", error=f"{type(exc).__name__}: {exc}"))
    return {"ok": True, "downloaded": True}


@router.post("/synthesize")
async def synthesize(body: SynthesisRequest, user_id: str | None = Depends(current_user_id),
                     access: Access = Depends(get_access), services: SpokenAnswer = Depends(get_services)):
    check_tts_text(services.settings, access, body.text)          # network users: at most 20,000 characters
    draft = checked_pronunciation(body.pronunciation, access)
    async with heavy_slot(services.settings, access):
        lipsync = access.owner and avatar_photo.visemes_on(services.settings)
        explicit = any(getattr(body, key) is not None for key in ("speed", "pitch", "expressiveness"))
        his = body.speaker == "carlegid"          # CarlEgid himself reads: no felt state on his voice
        prosody = voice_prosody.for_request(services, user_id, access.owner, body.persona, explicit) \
            if voice_prosody.enabled(services.settings) and not his else None
        with lexicon().reading_for(user_id, draft):          # the reader's own entries (and the editor's draft)
            response = await _synthesize(body, user_id, services, lipsync=lipsync, prosody=prosody,
                                         self_on=False if his else None)
    return response


def _for_lips(settings, wav: bytes, text: str, language: str | None) -> None:
    """Her clip kept for the avatar's mouth (engine/integrations/lipsync/store.py: its track built meanwhile); a
    voice that does not tell its phonemes' timings only with visemes_aligned on (the text aligned to the audio)."""
    from engine.integrations.lipsync import store

    aligned = avatar_photo.visemes_aligned(settings)
    store.remember(wav, lexicon().spoken(markdown_to_speech_text(text, language), language), language, align=aligned)


async def _synthesize(body: SynthesisRequest, user_id: str | None, services: SpokenAnswer,
                      lipsync: bool = False, prosody: voice_prosody.Prosody | None = None,
                      self_on: bool | None = None) -> Response:
    persona = services.personas.get(body.persona, user_id) if services.personas and body.persona else None
    settings = voice_settings(persona)
    settings.update({key: value for key in ("speed", "pitch", "expressiveness")
                     if (value := getattr(body, key)) is not None})
    if body.conversation_id:
        # Only a chat of the user: another user's chat (or an unknown id) is ignored, the reading goes on as usual
        conversation = services.conversations.get_conversation(body.conversation_id)
        if conversation and services.conversations.belongs_to(conversation, user_id):
            settings["speed"] = speech_override.synthesis_speed(settings["speed"], conversation.get("speech_override"))
    explicit = any(getattr(body, key) is not None for key in ("speed", "pitch", "expressiveness"))
    tempo = 1.0 if explicit else voice_tempo.for_settings(services.settings, user_id)
    settings["speed"] = (settings["speed"] or 1.0) * tempo
    headers = {}
    if prosody is not None:                      # her feeling of the moment on her own voice (R15.14)
        settings["speed"] = (settings["speed"] or 1.0) * prosody.rate
        settings["pitch"] = (settings["pitch"] or 1.0) * prosody.pitch
        settings["expressiveness"] = voice_prosody.expressiveness(settings["expressiveness"], prosody)
        headers["X-Prosody"] = prosody.header()
    voice = settings["voice"] or body.voice
    # speaker "carlegid" (self_on False): the Entity's own voice, unless the persona has a voice of its own
    voice = answering_voice.voice_for(self_on, settings["voice"], getattr(services.settings, "speech", None),
                                      services.tts.available_voices) or voice
    if voice and voice.startswith(SAVED_VOICE_PREFIX):
        # Saved (cloned) voice of the persona: only with consent; if it cannot be used now, the Piper voice reads
        try:
            reference = consented_reference(services.settings.paths.data_dir, user_id, voice[len(SAVED_VOICE_PREFIX):])
            text = markdown_to_speech_text(body.text, body.language)
            if text:
                # with the engine it was saved for (Chatterbox when that one fails): the same path for every engine
                stt = getattr(services, "stt", None)                # the words of Qwen3-TTS's reference clip
                spoken = await speak_saved(reference, text, body.language or "en", settings["expressiveness"],
                                           clone_engines.preferred(reference.parent, reference.stem),
                                           transcribe=stt.transcribe if stt is not None else None)
                wav = await asyncio.to_thread(voice_tempo.stretch, spoken.wav, tempo)    # the clone's own pace
                wav = voice_prosody.shape(wav, prosody)[0] if prosody is not None else wav
                if lipsync:
                    _for_lips(services.settings, wav, body.text, body.language)
                return Response(content=wav, media_type="audio/wav",
                                headers={**headers, "X-Voice": "saved", "X-Voice-Engine": spoken.engine})
        except ClonedVoiceError as exc:
            logger.info("Saved voice not used: %s", exc)
            headers["X-Voice-Fallback"] = "1"
        voice = body.voice
    elif voice and voice not in services.tts.available_voices():
        voice = body.voice                       # voice of the persona not installed here: the user's voice reads
    try:
        timed = {"phoneme_timings": True} if lipsync else {}       # a Kokoro voice tells when it says each phoneme
        if prosody is not None:
            timed["prosody"] = prosody
        wav = await asyncio.to_thread(services.tts.synthesize, body.text, voice, settings["speed"], settings["pitch"],
                                      **timed)
        if lipsync:
            _for_lips(services.settings, wav, body.text, body.language)
    except FileNotFoundError as exc:
        # Voice not found: one text written by CarlEgid; an error of the operating system carries (errno, text)
        raise HTTPException(status_code=404, detail=exc.args[0] if len(exc.args) == 1 else str(exc)) from exc
    return Response(content=wav, media_type="audio/wav", headers=headers)


@router.post("/override", **typed(SpeechOverride))
async def set_speech_override(body: OverrideRequest, user_id: str | None = Depends(current_user_id),
                              services: ConversationStorage = Depends(get_services)):
    """A voice command for the chat ("speak slower" ...): the new override, remembered with the chat."""
    conversation = owned_conversation(services, body.conversation_id, user_id)
    try:
        override = speech_override.apply_command(conversation.get("speech_override"), body.command)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Unknown speech command")) from exc
    services.conversations.update_conversation(body.conversation_id, speech_override=override)
    return {"speech_override": override}


@router.get("/tempo", **typed(SpeechTempo))
async def get_tempo(user_id: str | None = Depends(current_user_id), services: SpokenAnswer = Depends(get_services)):
    """Her pace as this user chose it (1 = natural)."""
    return {"tempo": voice_tempo.get(services.settings.paths.data_dir, user_id)}


@router.post("/tempo", **typed(SpeechTempo))
async def set_tempo(body: TempoRequest, user_id: str | None = Depends(current_user_id),
                    services: SpokenAnswer = Depends(get_services)):
    """The slider of her window: her pace for this user, from the next sentence she says."""
    return {"tempo": await asyncio.to_thread(voice_tempo.set_tempo, services.settings.paths.data_dir, user_id,
                                             body.tempo)}


@router.websocket("/wake")
async def wake_word_stream(websocket: WebSocket):
    """
    Listening for the wake word: the browser sends 16-bit PCM audio, 16 kHz, mono;
    the engine answers {"event": "wake"} when it hears "CarlEgid". Everything runs locally (Vosk).
    """
    services = websocket.app.state.services
    await websocket.accept()
    detector = services.wake_word
    if not detector.available:
        problem = msg("Vosk model for the wake word not found")
        await websocket.send_json({"event": "error", "message": problem, **localization_fields(problem)})
        await websocket.close()
        return
    recognizer = await asyncio.to_thread(detector.new_recognizer)
    await websocket.send_json({"event": "ready"})
    try:
        while True:
            audio = await websocket.receive_bytes()
            if await asyncio.to_thread(detector.detect, recognizer, audio):
                await websocket.send_json({"event": "wake"})
                recognizer.Reset()
    except WebSocketDisconnect:
        pass
