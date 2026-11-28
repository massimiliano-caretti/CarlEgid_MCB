"""
The engines a SAVED voice can be spoken with (the saved voice is the same for all of them: data/voices/<user>/<name>.wav
+ .json with its declaration of consent, see engine/tools/media/voices.py).

  qwen3tts               Qwen3-TTS-12Hz-0.6B-Base (Alibaba Qwen, Apache-2.0) in its own carlegid_qwen3tts environment,
                         helper qwen3tts_tts.py; the best Italian speaker similarity among these engines in its
                         published report. The DEFAULT for a new voice (the owner, 2026-11-16). Its reference is a
                         short clip of the voice with its transcript (qwen3tts_reference.py, cached next to it)
  chatterbox             multilingual Chatterbox (Resemble AI, MIT) in the carlegid_voice environment, helper
                         voice_clone.py; its audio always carries Chatterbox's watermark. The fallback of the others
  whisperspeech          WhisperSpeech small (Collabora, MIT) in its own carlegid_whisperspeech environment, helper
                         whisperspeech_tts.py; experimental, best in English
  whisperspeech_medium   the same with the medium text-to-semantic model (t2s-v1.95-medium-7lang); experimental
  The speaker embedding of a voice for WhisperSpeech (both sizes) is cached next to it (<name>.whisperspeech.npy).
  An engine is offered only when its environment AND its models are on this computer (missing() says what is not).

  clean(value, default)          a known engine id, else default
  whisperspeech_python(settings) speech.whisperspeech_python, WHISPERSPEECH_PYTHON when it is empty
  qwen3tts_python(settings)      speech.qwen3tts_python, QWEN3TTS_PYTHON when it is empty
  missing(engine, settings)      "" when the engine can speak now, else why not: ENVIRONMENT | HELPER | MODELS (the
                                 voice studio says it in the viewer's language)
  status(settings)               [{"id", "available", "reason", "best_for", "default", "experimental"}]
  first_usable(ids)              the default engine when it is in `ids`, else the next in ENGINES' order
  preferred(folder, name)        the engine recorded with the saved voice ("engine" in its .json), else chatterbox
                                 (a voice saved before the engines were recorded was made for Chatterbox)
  embedding_cache(reference)     where WhisperSpeech keeps the voice's speaker embedding
  caches(reference)              every per-engine file kept next to a saved voice (they go with it when deleted)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

QWEN3TTS, CHATTERBOX = "qwen3tts", "chatterbox"
WHISPERSPEECH, WHISPERSPEECH_MEDIUM = "whisperspeech", "whisperspeech_medium"
ENVIRONMENT, HELPER, MODELS = "environment", "helper", "models"      # why an engine is missing
ENGINES = (QWEN3TTS, CHATTERBOX, WHISPERSPEECH, WHISPERSPEECH_MEDIUM)  # the order the voice studio lists them
DEFAULT = QWEN3TTS
EXPERIMENTAL = frozenset({WHISPERSPEECH, WHISPERSPEECH_MEDIUM})
LABELS = {QWEN3TTS: "Qwen3-TTS", CHATTERBOX: "Chatterbox", WHISPERSPEECH: "WhisperSpeech small",
          WHISPERSPEECH_MEDIUM: "WhisperSpeech medium"}
BEST_FOR = {QWEN3TTS: "", CHATTERBOX: "", WHISPERSPEECH: "en", WHISPERSPEECH_MEDIUM: "en"}
HELPERS = Path(__file__).resolve().parents[2] / "sandbox" / "helpers"
ENVIRONMENTS = Path.home() / "miniforge3" / "envs"

WHISPERSPEECH_HELPER = HELPERS / "whisperspeech_tts.py"
WHISPERSPEECH_PYTHON = ENVIRONMENTS / "carlegid_whisperspeech" / "bin" / "python"
EMBEDDING_SUFFIX = ".whisperspeech.npy"
WHISPERSPEECH_REPO = "models--collabora--whisperspeech"
# The text-to-semantic model of each size (the helper's --t2s argument); the rest is shared by both
WHISPERSPEECH_T2S = {WHISPERSPEECH: "t2s-v1.95-small-8lang.model", WHISPERSPEECH_MEDIUM: "t2s-v1.95-medium-7lang.model"}
# The files WhisperSpeech reads at run time besides its T2S (the S2A, the Vocos vocoder, SpeechBrain's ECAPA speaker
# model): (Hugging Face cache folder, file name in a snapshot)
WHISPERSPEECH_SHARED = (
    (WHISPERSPEECH_REPO, "s2a-v1.9-base-7lang.model"),
    ("models--charactr--vocos-encodec-24khz", "pytorch_model.bin"),
    ("models--speechbrain--spkrec-ecapa-voxceleb", "embedding_model.ckpt"),
)
WHISPERSPEECH_FILES = ((WHISPERSPEECH_REPO, WHISPERSPEECH_T2S[WHISPERSPEECH]),) + WHISPERSPEECH_SHARED
ENCODEC_FILE = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "encodec_24khz-d7cc33bc.th"

QWEN3TTS_HELPER = HELPERS / "qwen3tts_tts.py"
QWEN3TTS_PYTHON = ENVIRONMENTS / "carlegid_qwen3tts" / "bin" / "python"
QWEN3TTS_MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
QWEN3TTS_FILES = (("models--Qwen--Qwen3-TTS-12Hz-0.6B-Base", "model.safetensors"),
                  ("models--Qwen--Qwen3-TTS-12Hz-0.6B-Base", "speech_tokenizer/model.safetensors"))
QWEN3TTS_CLIP_SUFFIX, QWEN3TTS_TEXT_SUFFIX = ".qwen3tts.wav", ".qwen3tts.txt"


def clean(value: Any, default: str = CHATTERBOX) -> str:
    text = str(value or "").strip().lower()
    return text if text in ENGINES else default


def _python(settings: Any, name: str, fallback: Path) -> Path:
    from engine.core.settings import resolve_executable

    speech = getattr(settings, "speech", settings)
    configured = str(getattr(speech, name, "") or "").strip()
    return resolve_executable(configured) if configured else fallback


def whisperspeech_python(settings: Any) -> Path:
    """The interpreter of the WhisperSpeech environment (setting speech.whisperspeech_python; a bare name is looked up
    on the PATH)."""
    return _python(settings, "whisperspeech_python", WHISPERSPEECH_PYTHON)


def qwen3tts_python(settings: Any) -> Path:
    """The interpreter of the Qwen3-TTS environment (setting speech.qwen3tts_python)."""
    return _python(settings, "qwen3tts_python", QWEN3TTS_PYTHON)


def _cached(folder: str, name: str, roots: list[Path]) -> bool:
    return any(any((root / folder / "snapshots").glob(f"*/{name}")) for root in roots)


def _roots(roots: list[Path] | None) -> list[Path]:
    from engine.assistant.artifacts.runtime.speech_voices import hub_caches

    return hub_caches() if roots is None else roots


def missing_models(roots: list[Path] | None = None, extra: tuple[Path, ...] | None = None,
                   engine: str = WHISPERSPEECH) -> list[str]:
    """The WhisperSpeech model files (of that size) that are not on this computer (blocking file checks)."""
    found = _roots(roots)
    files = ((WHISPERSPEECH_REPO, WHISPERSPEECH_T2S.get(engine, WHISPERSPEECH_T2S[WHISPERSPEECH])),) \
        + WHISPERSPEECH_SHARED
    absent = [name for folder, name in files if not _cached(folder, name, found)]
    return absent + [path.name for path in ((ENCODEC_FILE,) if extra is None else extra) if not path.is_file()]


def whisperspeech_missing(python: Path, roots: list[Path] | None = None, extra: tuple[Path, ...] | None = None,
                          engine: str = WHISPERSPEECH) -> str:
    """"" when WhisperSpeech (that size) can speak offline, else ENVIRONMENT / HELPER / MODELS."""
    if not Path(python).exists():
        return ENVIRONMENT
    if not WHISPERSPEECH_HELPER.is_file():
        return HELPER
    return MODELS if missing_models(roots, extra, engine) else ""


def qwen3tts_missing(python: Path, roots: list[Path] | None = None) -> str:
    """"" when Qwen3-TTS can speak offline, else ENVIRONMENT / HELPER / MODELS."""
    if not Path(python).exists():
        return ENVIRONMENT
    if not QWEN3TTS_HELPER.is_file():
        return HELPER
    found = _roots(roots)
    return MODELS if any(not _cached(folder, name, found) for folder, name in QWEN3TTS_FILES) else ""


def missing(engine: str, settings: Any, chatterbox_installed: bool | None = None) -> str:
    if engine in EXPERIMENTAL:
        return whisperspeech_missing(whisperspeech_python(settings), engine=engine)
    if engine == QWEN3TTS:
        return qwen3tts_missing(qwen3tts_python(settings))
    if chatterbox_installed is None:
        from engine.tools.media.voices import HELPER as CHATTERBOX_HELPER, voice_python
        chatterbox_installed = voice_python(settings).exists() and CHATTERBOX_HELPER.exists()
    return "" if chatterbox_installed else ENVIRONMENT


def row(engine: str, reason: str) -> dict[str, Any]:
    """The voice studio's row of an engine."""
    return {"id": engine, "available": not reason, "reason": reason, "best_for": BEST_FOR[engine],
            "default": engine == DEFAULT, "experimental": engine in EXPERIMENTAL}


def status(settings: Any, chatterbox_installed: bool | None = None) -> list[dict[str, Any]]:
    return [row(engine, missing(engine, settings, chatterbox_installed)) for engine in ENGINES]


def first_usable(ids: tuple[str, ...] | list[str]) -> str:
    """The engine a new voice is made for when none is asked: the default when it is here, else the first of ENGINES
    that is (Chatterbox when none is)."""
    return next((engine for engine in ENGINES if engine in ids), CHATTERBOX)


def preferred(folder: Path, name: str) -> str:
    try:
        record = json.loads((Path(folder) / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return CHATTERBOX
    return clean(record.get("engine") if isinstance(record, dict) else "")


def embedding_cache(reference: Path) -> Path:
    return Path(reference).with_name(Path(reference).stem + EMBEDDING_SUFFIX)


def caches(reference: Path) -> list[Path]:
    """The per-engine files kept next to a saved voice: WhisperSpeech's embedding, Qwen3-TTS's clip and transcript."""
    stem = Path(reference).stem
    return [embedding_cache(reference)] + [Path(reference).with_name(stem + suffix)
                                           for suffix in (QWEN3TTS_CLIP_SUFFIX, QWEN3TTS_TEXT_SUFFIX)]
