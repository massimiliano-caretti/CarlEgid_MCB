"""Response contracts of the artifacts' `speech` capability (engine/api/routes/files/artifact_speech.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class SpeechVoice(Contract):
    """A voice: piper / kokoro / cloned (the owner's saved voices only), its language ("multi": a cloned voice)."""

    id: str
    name: str
    engine: str
    language: str
    gender: str                       # female | male | "" (not known)
    preview: str                      # the sentence its preview button says
    engines: list[str] = []           # a cloned voice: the engines that can speak it here (chatterbox, whisperspeech)
    speaks_with: str = ""             # a cloned voice: its engine by default


class CloneEngine(Contract):
    """An engine for the saved voices and whether it is on this computer (reason: what is missing)."""

    id: str                           # chatterbox | whisperspeech
    available: bool
    reason: str
    best_for: str                     # a language it is best in ("en"), "" = no preference


class SpeechVoices(Contract):
    voices: list[SpeechVoice]
    is_owner: bool
    can_speak: bool                   # the owner, or a viewer the owner allowed ("speech:shared")
    can_clone: bool                   # the owner, with the voice environment on this computer
    clone_engines: list[CloneEngine] = []   # the owner only: the saved-voice engines
    shared: str                       # unset | allowed | denied
    max_chars: int
    mp3: bool                         # ffmpeg is there: mp3 can be made
    queue: int                        # generations waiting or running in the engine


class SpeechResult(Contract):
    asset_id: str
    url: str
    name: str
    format: str
    type: str
    size: int
    duration: Number
    peaks: list[Number]               # the waveform: loudness 0..1
    voice: str
    chars: int
    seconds: Number                   # how long the synthesis took
    created: str
    paragraphs: list[list[Number]]    # each paragraph's [start, end] seconds in the audio


class SpeechJob(Contract):
    job_id: str
    status: str                       # queued | running | done | failed
    done: int                         # pieces (sentences) synthesised
    total: int
    position: int                     # jobs ahead in the queue
    result: SpeechResult | None
    error: str


class SpeechPreview(Contract):
    voice: str
    audio: str                        # a data:audio/wav;base64 address
    duration: Number


class ClonedVoice(Contract):
    voice: dict[str, Any]
    sample_seconds: Number
    consent_declared_at: str


class VoiceDeleted(Contract):
    name: str
    deleted: bool


class SpeechSample(Contract):
    """A sample of the owner's voices folder: a saved voice's (kind "voice") or a recording of "Record"."""

    id: str                           # voice:<name> | recording:<time>
    kind: str                         # voice | recording
    name: str
    created: str                      # the file's time, ISO 8601 UTC
    seconds: Number | None            # None: not a readable WAV
    size: int


class SpeechSamples(Contract):
    samples: list[SpeechSample]       # newest first, at most speech_samples.MAX_LISTED
    total: int
