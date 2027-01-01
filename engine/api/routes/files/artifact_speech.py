"""
Routes of the artifacts' `speech` capability (engine/assistant/artifacts/runtime/speech.py), called by the interface's
bridge for a page's `carlegid.speech` (interface/js/components/artifact_speech_bridge.js). Every route starts from the
runtime's check (artifact_runtime.runtime_artifact: the viewer may open the artifact, else 404); the capability must be
declared (403); cloning, deleting a voice and the sharing decision are the artifact owner's only.

  GET    .../runtime/speech/voices                 the voices this viewer may use and the limits
  POST   .../runtime/speech/speak                  a queued synthesis job
  GET    .../runtime/speech/jobs/{job_id}          the job's progress and, when done, the audio in the asset store
  DELETE .../runtime/speech/jobs/{job_id}          the viewer's own job cancelled (waiting: never runs; running: stops
                                                   after its current sentence)
  POST   .../runtime/speech/preview                a voice's preview sentence (a data: address)
  POST   .../runtime/speech/voices                 multipart name, consent, file, engine: a cloned voice (owner,
                                                   consent; engine chatterbox | whisperspeech)
  DELETE .../runtime/speech/voices/{name}          a saved voice moved to its folder's trash (owner)
  PUT    .../runtime/permissions/speech            whether shared viewers may generate audio (owner)
  GET    .../runtime/speech/audio/{asset_id}       a generated file as ?format=wav|mp3, to download
  GET    .../runtime/speech/samples                the owner's samples: his voices' WAVs and his recordings (owner)
  GET    .../runtime/speech/samples/{sample_id}    one of them as audio/wav, to choose as a clone sample (owner)
  POST   .../runtime/speech/samples                multipart file: a recording of "Record" kept in
                                                   data/voices/<user>/recordings/ (owner; speech_samples.py)
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.artifact_runtime import PermissionState
from engine.api.contracts.artifact_speech import ClonedVoice, SpeechJob, SpeechPreview, SpeechSample, SpeechSamples, \
    SpeechVoices, VoiceDeleted
from engine.api.dependencies import get_services, read_upload
from engine.api.routes.files.artifact_runtime import answering, runtime_artifact
from engine.assistant.artifacts.runtime import speech, speech_samples
from engine.assistant.artifacts.runtime.access import Opened
from engine.assistant.artifacts.runtime.speech_audio import MAX_SAMPLE_BYTES
from engine.core.service_views import ChatMedia

router = APIRouter(prefix="/api/artifacts/{artifact_id}/runtime", tags=["artifacts"])


class SpeakBody(BaseModel):
    text: str
    voice: str
    speed: float | None = None
    pitch: float | None = None
    exaggeration: float | None = None          # cloned voices: expressiveness 0-1
    cfg: float | None = None                   # cloned voices: how closely it follows the sample's pace 0-1
    language: str | None = None
    format: str = "wav"                        # wav | mp3 (mp3 only with ffmpeg)
    engine: str | None = None                  # cloned voices: chatterbox | whisperspeech (None = the voice's own)
    base: str | None = None                    # one paragraph said again: the audio asset it is spliced into,
    paragraphs: list[list[float]] | None = None  # that audio's paragraphs [start, end] s,
    paragraph: int | None = None               # and which one the text replaces
    pronunciation: list[dict] | None = None    # the page's own list: [{word, say, whole_word, match_case, on}]


class PreviewBody(BaseModel):
    voice: str
    engine: str | None = None


class SharedBody(BaseModel):
    allowed: bool


@router.get("/speech/voices", **typed(SpeechVoices))
async def voices(opened: Opened = Depends(runtime_artifact), services: ChatMedia = Depends(get_services)):
    with answering():
        return await speech.voices(services, opened)


@router.post("/speech/speak", **typed(SpeechJob))
async def speak(body: SpeakBody, opened: Opened = Depends(runtime_artifact), services: ChatMedia = Depends(get_services)):
    with answering():
        return await speech.speak(services, opened, body.model_dump())


@router.get("/speech/jobs/{job_id}", **typed(SpeechJob))
async def job(job_id: str, opened: Opened = Depends(runtime_artifact)):
    with answering():
        return speech.job(opened, job_id)


@router.delete("/speech/jobs/{job_id}", **typed(SpeechJob))
async def cancel(job_id: str, opened: Opened = Depends(runtime_artifact)):
    with answering():
        return speech.cancel(opened, job_id)


@router.post("/speech/preview", **typed(SpeechPreview))
async def preview(body: PreviewBody, opened: Opened = Depends(runtime_artifact),
                  services: ChatMedia = Depends(get_services)):
    with answering():
        return await speech.preview(services, opened, body.voice, engine=body.engine)


@router.post("/speech/voices", **typed(ClonedVoice))
async def clone(name: str = Form(...), consent: bool = Form(False), file: UploadFile = File(...),
                engine: str = Form(""), opened: Opened = Depends(runtime_artifact),
                services: ChatMedia = Depends(get_services)):
    with answering():
        speech.require(opened, speech.SPEECH)
        speech.require_owner(opened)
        data = await read_upload(file, MAX_SAMPLE_BYTES)
        return await speech.clone(services, opened, name, consent, file.filename, file.content_type, data,
                                  engine=engine)


@router.delete("/speech/voices/{name}", **typed(VoiceDeleted))
async def delete_voice(name: str, opened: Opened = Depends(runtime_artifact),
                       services: ChatMedia = Depends(get_services)):
    with answering():
        return await asyncio.to_thread(speech.delete_voice, services, opened, name)


@router.put("/permissions/speech", **typed(PermissionState))
async def decide_shared(body: SharedBody, opened: Opened = Depends(runtime_artifact),
                        services: ChatMedia = Depends(get_services)):
    """The owner's decision: may the people he shares the artifact with generate audio (never with his voices)."""
    with answering():
        return speech.decide_shared(services.database, opened, body.allowed)


@router.get("/speech/audio/{asset_id}")
async def audio(asset_id: str, format: str = "wav", opened: Opened = Depends(runtime_artifact),
                services: ChatMedia = Depends(get_services)):
    with answering():
        data, mime, name = await asyncio.to_thread(speech.audio, services, opened, asset_id, format.lower())
    return Response(content=data, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"})


# ----- the owner's samples and recordings (speech_samples.py) ------------------------------------------------------

@router.get("/speech/samples", **typed(SpeechSamples))
async def samples(opened: Opened = Depends(runtime_artifact), services: ChatMedia = Depends(get_services)):
    with answering():
        return await asyncio.to_thread(speech_samples.listing, services.settings.paths.data_dir, opened)


@router.get("/speech/samples/{sample_id}")
async def sample(sample_id: str, opened: Opened = Depends(runtime_artifact),
                 services: ChatMedia = Depends(get_services)):
    with answering():
        data, name = await asyncio.to_thread(speech_samples.read, services.settings.paths.data_dir, opened, sample_id)
    return Response(content=data, media_type="audio/wav",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff",
                             "Cache-Control": "no-store"})


@router.post("/speech/samples", **typed(SpeechSample))
async def keep_recording(file: UploadFile = File(...), opened: Opened = Depends(runtime_artifact),
                         services: ChatMedia = Depends(get_services)):
    with answering():
        speech_samples.check(opened)
        data = await read_upload(file, MAX_SAMPLE_BYTES)
        return await asyncio.to_thread(speech_samples.save_recording, services.settings.paths.data_dir, opened,
                                       file.filename, file.content_type, data)
