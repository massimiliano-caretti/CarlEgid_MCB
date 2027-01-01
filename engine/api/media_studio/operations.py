"""
The Media studio's catalogue (UNS-11): each page action names the chat tool it calls and how.

  Operation.tool / agent   a registered tool (services.tools: its feature and its settings decide whether it exists),
                           or, with `agent`, a tool that exists only in that domain agent's runs (music_audio of
                           "music", translation_mt of "translation"), offered only when the agent is usable here
  Operation.fixed          arguments always sent (the tool's own action, e.g. music_audio action=stems)
  Operation.fields         page field -> (tool argument, kind): ONLY these reach the tool, empty ones are left out
                           (the tool's own default), and the tool's strict argument check validates the rest
  Operation.files          page file field -> path argument: a file id of the studio chat becomes its path there
  Operation.gpu            "" CPU only | GENERATION (ComfyUI: waits for the chat turns in progress, then the tool holds
                           GpuCoordinator.exclusive) | SHARED (the cloned voice: waits for the chat turns, then
                           shared GPU use) | RECOGNITION (speech recognition: shared use when it runs on CUDA);
                           separate_audio picks the GPU or the CPU and holds its own slot
                           (engine/tools/media/separation.py)
  Operation.needs          what readiness.py checks before the page offers it

arguments(operation, args, paths) builds the tool's arguments; ValueError names the field a person must fix.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

AUDIO, TRANSLATE, VIDEO = "audio", "translate", "video"
GENERATION, SHARED, RECOGNITION = "generation", "shared", "recognition"
TEXT, INT, NUMBER, BOOL, OBJECT = "text", "int", "number", "bool", "object"

MAX_TEXT_CHARS = 100_000
MAX_SEGMENTS = 200                      # translate_text: paragraphs in one call
CLEAN_OPTIONS = {"highpass_hz": NUMBER, "lowpass_hz": NUMBER, "declick": BOOL, "declip": BOOL, "denoise": TEXT,
                 "limit_db": NUMBER}
TAG_FIELDS = ("title", "artist", "album", "albumartist", "date", "genre", "tracknumber", "comment")
SOUNDTRACK = {"audio": ("audio", TEXT), "narration_text": ("narration_text", TEXT), "audio_style": ("audio_style", TEXT)}
OPTIONAL_FILES = frozenset({"start_image"})          # video_generate: a text-only clip without it
TRANSLATE_FIELDS = {"source_language": ("source_language", TEXT), "target_language": ("target_language", TEXT),
                    "engine": ("engine", TEXT)}


@dataclass(frozen=True)
class Operation:
    id: str
    tab: str
    tool: str
    agent: str = ""
    fixed: dict[str, Any] = field(default_factory=dict)
    fields: dict[str, tuple[str, str]] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    gpu: str = ""
    needs: tuple[str, ...] = ()


def _same(*names: str, kind: str = TEXT) -> dict[str, tuple[str, str]]:
    return {name: (name, kind) for name in names}


OPERATIONS: dict[str, Operation] = {op.id: op for op in (
    # ---------------------------------------------------------------- Audio
    Operation("speak", AUDIO, "text_to_audio", fields=_same("text", "format", "voice", "filename"),
              needs=("piper",)),
    Operation("speak_voice", AUDIO, "speak_with_voice", fields={**_same("text", "voice", "language", "format"),
                                                                "expressiveness": ("expressiveness", NUMBER)},
              gpu=SHARED, needs=("voice_env",)),
    Operation("clone", AUDIO, "save_voice", fields={"name": ("name", TEXT), "consent": ("consent", BOOL)},
              files={"sample": "sample_path"}, needs=("ffmpeg",)),
    Operation("music", AUDIO, "generate_music", fields={**_same("style", "lyrics"), "seconds": ("seconds", NUMBER)},
              gpu=GENERATION, needs=("music_model",)),
    Operation("transcribe", AUDIO, "transcribe_audio", fields=_same("language", "quality"), files={"file": "path"},
              gpu=RECOGNITION, needs=("speech_model",)),
    Operation("subtitles", AUDIO, "subtitles", fixed={"action": "transcribe"},
              fields=_same("format", "language", "quality"), files={"file": "path"}, gpu=RECOGNITION,
              needs=("speech_model",)),
    Operation("edit_trim", AUDIO, "music_audio", agent="music", fixed={"action": "practice"},
              fields={**_same("start", "end", "tempo", "semitones", kind=NUMBER), "repeat": ("repeat", INT),
                      "format": ("format", TEXT)}, files={"file": "path"}, needs=("ffmpeg",)),
    Operation("edit_clean", AUDIO, "music_audio", agent="music", fixed={"action": "process"},
              fields={"options": ("options", OBJECT), "platform": ("platform", TEXT), "lufs": ("lufs", NUMBER),
                      "format": ("format", TEXT)}, files={"file": "path"}, needs=("ffmpeg",)),
    Operation("edit_loudness", AUDIO, "music_audio", agent="music", fixed={"action": "master"},
              fields={"platform": ("platform", TEXT), "lufs": ("lufs", NUMBER), "format": ("format", TEXT)},
              files={"file": "path"}, needs=("ffmpeg",)),
    Operation("edit_tags", AUDIO, "audio_file", fixed={"action": "edit_tags"}, fields={"tags": ("tags", OBJECT)},
              files={"file": "path"}),
    Operation("waveform", AUDIO, "audio_file", fixed={"action": "waveform"}, files={"file": "path"}),
    Operation("spectrogram", AUDIO, "audio_file", fixed={"action": "spectrogram"}, files={"file": "path"}),
    Operation("separate_stems", AUDIO, "separate_audio", fixed={"mode": "stems"}, fields=_same("quality"),
              files={"file": "file"}, needs=("separation_stems",)),
    Operation("separate_karaoke", AUDIO, "separate_audio", fixed={"mode": "vocals"}, fields=_same("quality"),
              files={"file": "file"}, needs=("separation_vocals",)),
    Operation("convert", AUDIO, "audio_file", fixed={"action": "convert"},
              fields={"format": ("format", TEXT), "bitrate_kbps": ("bitrate_kbps", INT),
                      "sample_rate": ("sample_rate", INT), "channels": ("channels", INT),
                      "start": ("start", NUMBER), "end": ("end", NUMBER), "normalize": ("normalize", BOOL),
                      "filename": ("filename", TEXT)},
              files={"file": "path"}, needs=("ffmpeg",)),
    # ---------------------------------------------------------------- Translate
    Operation("translate_status", TRANSLATE, "translation_mt", agent="translation", fixed={"action": "status"}),
    Operation("translate_text", TRANSLATE, "translation_mt", agent="translation", fixed={"action": "translate"},
              fields={"text": ("texts", TEXT), **TRANSLATE_FIELDS}, needs=("mt_engine",)),
    Operation("translate_file", TRANSLATE, "translation_mt", agent="translation", fixed={"action": "translate"},
              fields=TRANSLATE_FIELDS, files={"file": "path"}, needs=("mt_engine",)),
    # ---------------------------------------------------------------- Video
    Operation("video_generate", VIDEO, "generate_video",
              fields={"prompt": ("prompt", TEXT), "duration_seconds": ("duration_seconds", NUMBER), **SOUNDTRACK},
              files={"start_image": "start_image_path"}, gpu=GENERATION, needs=("ffmpeg", "video_model")),
    Operation("video_extend", VIDEO, "extend_video",
              fields={"prompt": ("prompt", TEXT), "times": ("times", INT), **SOUNDTRACK}, files={"file": "path"},
              gpu=GENERATION, needs=("ffmpeg", "video_model")),
    Operation("video_soundtrack", VIDEO, "add_audio_to_video",
              fields={**SOUNDTRACK, "voice": ("voice", TEXT), "keep_original_audio": ("keep_original_audio", BOOL)},
              files={"file": "path"}, gpu=GENERATION, needs=("ffmpeg", "music_model")),
    Operation("video_resize", VIDEO, "resize_video", fields=_same("resolution", "fit"), files={"file": "path"},
              needs=("ffmpeg",)),
    Operation("video_subtitles", VIDEO, "subtitles", fixed={"action": "transcribe"},
              fields=_same("format", "language", "quality"), files={"file": "path"}, gpu=RECOGNITION,
              needs=("speech_model",)),
)}


# --------------------------------------------------------------------------- #
# The tool's arguments
# --------------------------------------------------------------------------- #

def _coerce(value: Any, kind: str, name: str) -> Any:
    if kind == TEXT:
        text = str(value).strip() if not isinstance(value, (dict, list)) else ""
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"{name}: at most {MAX_TEXT_CHARS} characters")
        return text
    if kind == BOOL:
        return value is True or str(value).strip().lower() in ("true", "1", "yes", "on")
    if kind in (INT, NUMBER):
        try:
            number = float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError(f"{name}: a number is needed") from None
        return int(number) if kind == INT else number
    if kind == OBJECT:
        if not isinstance(value, dict):
            raise ValueError(f"{name}: an object is needed")
        return value
    raise ValueError(f"unknown kind {kind!r}")


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _clean_options(value: dict) -> dict:
    return {key: _coerce(item, CLEAN_OPTIONS[key], key) for key, item in value.items()
            if key in CLEAN_OPTIONS and not _empty(item) and item is not False}


def _tags(value: dict) -> dict:
    return {key: str(item) for key, item in value.items() if key in TAG_FIELDS and item is not None}


def segments(text: str) -> list[str]:
    """translate_text: the paragraphs (blank-line separated) of the page's text, at most MAX_SEGMENTS."""
    parts = [part.strip() for part in text.replace("\r\n", "\n").split("\n\n")]
    found = [part for part in parts if part]
    if len(found) > MAX_SEGMENTS:
        raise ValueError(f"text: at most {MAX_SEGMENTS} paragraphs at a time")
    return found


def arguments(operation: Operation, args: dict, paths: dict[str, str]) -> dict:
    """The tool's arguments: the fixed ones, the page's known fields (coerced, empty ones dropped), the file paths."""
    built: dict[str, Any] = dict(operation.fixed)
    for page_key, (tool_key, kind) in operation.fields.items():
        value = args.get(page_key)
        if _empty(value):
            continue
        value = _coerce(value, kind, page_key)
        if tool_key == "options":
            value = _clean_options(value)
        elif tool_key == "tags":
            value = _tags(value)
        elif tool_key == "texts":
            value = segments(value)
        if not _empty(value):
            built[tool_key] = value
    for page_key, tool_key in operation.files.items():
        if page_key in paths:
            built[tool_key] = paths[page_key]
        elif page_key not in OPTIONAL_FILES:
            raise ValueError(f"{page_key}: choose a file")
    return built


def public(operation: Operation) -> dict:
    """What the page reads of an operation (the catalogue route)."""
    return {"id": operation.id, "tab": operation.tab, "tool": operation.tool, "gpu": operation.gpu,
            "files": list(operation.files)}
