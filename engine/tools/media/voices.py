"""
Custom voices (speech synthesis from a reference sample, multilingual Chatterbox).

  save_voice        saves a voice sample as a reusable voice; it requires the user to
                    declare that it is their own voice or that they have the person's consent
  list_voices       lists the saved voices
  speak_with_voice  creates an audio file with a saved voice (wav/mp3)

The model runs in a separate Python environment (carlegid_voice; its interpreter is the setting
speech.voice_python). It uses the GPU only when the free VRAM covers the chat model's planned footprint plus its own
need (engine/llm/residency/helper_gpu.py: the chat model comes first, never while a generation or a fine-tuning run
holds the GPU), otherwise the CPU (slower); on the GPU the synthesis is a shared GPU use (a generation waits for it).
A voice cloned in the voice studio for Qwen3-TTS or WhisperSpeech small / medium ("engine" in its .json) is spoken
with that engine when it is on this computer (engine/assistant/speech/clone_engines.py), else with Chatterbox; when
that engine fails, Chatterbox reads.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from engine.core.platform import os_support
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.llm.residency.memory_planner import query_gpu_memory
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import MEDIA
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.code.execution import run_process
from engine.core.service_views import MediaBackends, SettingsView

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "voice_clone.py"
VOICE_PYTHON = Path.home() / "miniforge3" / "envs" / "carlegid_voice" / "bin" / "python"   # speech.voice_python ""


MIN_FREE_VRAM_FOR_GPU_MB = 4000
SYNTHESIS_TIMEOUT_S = 1800
MP3_TIMEOUT_S = 300


async def synthesis_device(need_mb: float = MIN_FREE_VRAM_FOR_GPU_MB) -> str:
    """cuda only with room beside the chat model (module docstring); without a running engine the free VRAM alone."""
    from engine.llm.residency import helper_gpu

    why = helper_gpu.refused("auto")
    if not why:
        why = await helper_gpu.room_here(need_mb)
        if why is None:
            gpu = await query_gpu_memory()
            return "cuda" if gpu.available and gpu.free_mb >= need_mb else "cpu"
    return "cpu" if why else "cuda"


def voice_python(settings) -> Path:
    """The interpreter of the voice environment: the setting speech.voice_python, VOICE_PYTHON when it is empty."""
    from engine.core.settings import resolve_executable

    configured = str(getattr(getattr(settings, "speech", None), "voice_python", "") or "").strip()
    return resolve_executable(configured) if configured else VOICE_PYTHON


def voices_dir(context: ToolContext, name: str = "") -> Path:
    """The folder of this user's voice `name` (engine/assistant/speech/voice_store.py: his account's, a person's or
    the place of before); without a name, where his new voices go (created)."""
    from engine.assistant.speech import voice_store

    services: SettingsView = context.services
    data_dir = services.settings.paths.data_dir
    if name:
        return voice_store.folder_of(data_dir, context.user_id, name)
    folder = voice_store.folder(data_dir, context.user_id)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def saved_names(context: ToolContext) -> dict[str, Path]:
    """name -> folder of every saved voice of this user."""
    from engine.assistant.speech import voice_store

    services: SettingsView = context.services
    return voice_store.names(services.settings.paths.data_dir, context.user_id)


def voice_name(raw: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "_", (raw or "").lower()).strip("_")[:40]


def expressiveness_of(arguments: dict) -> float:
    try:
        return min(1.0, max(0.0, float(arguments.get("expressiveness", 0.5))))
    except (TypeError, ValueError):
        return 0.5


def has_consent(folder: Path, name: str) -> bool:
    """A saved voice may be used only if it was saved with a declaration of consent (its .json record)."""
    try:
        record = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(record.get("consent_declared_at"))


class SaveVoiceTool(Tool):
    name = "save_voice"
    path_scope = "file_read"
    path_arguments = ("sample_path",)
    paths_from_process_cwd = True
    group = "media"
    description = (
        "Saves an audio sample (5-30 seconds of clean speech) as a reusable custom voice; a voice with the same name "
        "is replaced. Use it ONLY with the voice of the user themselves or of people who have given their consent: "
        "ask for explicit confirmation and set consent=true only if the user declares it."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Voice name, e.g. 'my_voice'"},
            "sample_path": {"type": "string", "description": "Reference audio file"},
            "consent": {"type": "boolean", "description": "The user declares it is their voice or has consent"},
        },
        "required": ["name", "sample_path", "consent"],
    }
    # a saved voice with the same name is overwritten; nothing leaves this computer
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Save the voice '{name}' from the sample {sample}.\n"
                   "Do you confirm that it is your own voice or that you have the person's consent?",
                   name=arguments.get("name"), sample=arguments.get("sample_path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not arguments.get("consent"):
            return ToolResult.failure("a declaration of consent is needed: ask the user whether it is their own voice "
                                      "or whether they have the consent")
        name = voice_name(str(arguments.get("name", "")))
        sample = Path(os.path.expanduser(str(arguments.get("sample_path", "")))).resolve()
        if not name or not sample.is_file():
            return ToolResult.failure("invalid name or sample not found")
        target = voices_dir(context) / f"{name}.wav"
        code, output = await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-i", str(sample), "-ac", "1", "-ar", "24000",
                                          "-t", "30", str(target)], context.workspace, 120)
        if code != 0:
            return ToolResult.failure(f"conversion of the sample failed: {output[-300:]}")
        (voices_dir(context) / f"{name}.json").write_text(json.dumps(
            {"name": name, "user_id": context.user_id, "consent_declared_at": utc_now_iso(), "source": sample.name}), encoding="utf-8")
        return ToolResult(f"Voice '{name}' saved. Use it with speak_with_voice.")


class ListVoicesTool(Tool):
    name = "list_voices"
    read_only = True
    group = "media"
    description = "Lists the saved custom voices."
    input_schema = {"type": "object", "properties": {}, "required": []}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        names = sorted(saved_names(context))
        return ToolResult("Saved voices: " + (", ".join(names) if names else "none"))


class SpeakWithVoiceTool(Tool):
    name = "speak_with_voice"
    # its files checked: not empty, the format their name says, a sound / video longer than 0 s (SG-2)
    file_receipts = MEDIA
    group = "media"
    description = (
        "Creates a spoken audio file with a saved CUSTOM VOICE (save_voice), very natural. Slower than "
        "text_to_audio (use that one for the standard voice)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Text"},
            "voice": {"type": "string", "description": "Saved voice"},
            "language": {"type": "string", "description": "Language code"},
            "format": {"type": "string", "default": "mp3", "description": "mp3 or wav"},
            "expressiveness": {"type": "number", "default": 0.5, "description": "Emotion 0-1, clamped"},
        },
        "required": ["text", "voice"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    @staticmethod
    def _engine(context: ToolContext, folder: Path, name: str) -> tuple[Path, Path, list[str]]:
        """(interpreter, helper, the helper's last arguments): the engine the voice was saved for when it is on this
        computer - WhisperSpeech (the embedding cache, then the medium T2S for that size), Qwen3-TTS (its clip and
        transcript are added by run()) - else Chatterbox (expressiveness)."""
        from engine.assistant.speech import clone_engines

        services: SettingsView = context.services
        settings = services.settings
        engine = clone_engines.preferred(folder, name) if name else clone_engines.CHATTERBOX
        if engine in clone_engines.EXPERIMENTAL:
            python = clone_engines.whisperspeech_python(settings)
            if not clone_engines.whisperspeech_missing(python, engine=engine):
                cache = clone_engines.embedding_cache(folder / f"{name}.wav")
                size = [clone_engines.WHISPERSPEECH_T2S[engine]] if engine == clone_engines.WHISPERSPEECH_MEDIUM else []
                return python, clone_engines.WHISPERSPEECH_HELPER, [str(cache), *size]
        if engine == clone_engines.QWEN3TTS:
            python = clone_engines.qwen3tts_python(settings)
            if not clone_engines.qwen3tts_missing(python):
                return python, clone_engines.QWEN3TTS_HELPER, []
        return voice_python(settings), HELPER, []

    @staticmethod
    async def _qwen3tts_reference(context: ToolContext, reference: Path) -> tuple[Path, list[str]]:
        """(the clip Qwen3-TTS speaks from, [its transcript file] when there is one): qwen3tts_reference.py."""
        import asyncio

        from engine.assistant.speech import clone_engines, qwen3tts_reference

        services: MediaBackends = context.services
        stt = getattr(services, "stt", None)
        clip, text = await asyncio.to_thread(qwen3tts_reference.prepare, reference,
                                             stt.transcribe if stt is not None else None)
        transcript = reference.with_name(reference.stem + clone_engines.QWEN3TTS_TEXT_SUFFIX)
        return clip, [str(transcript)] if text and transcript.is_file() else []

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = voice_name(str(arguments.get("voice", "")))
        folder = voices_dir(context, name)
        python, helper, extra = self._engine(context, folder, name)
        if not python.exists():
            return ToolResult.failure(f"voice environment not installed (speech.voice_python: {python})")
        reference = folder / f"{name}.wav"
        if not name or not reference.exists():
            return ToolResult.failure("voice not found: use list_voices or save it with save_voice")
        if not has_consent(folder, name):                # e.g. a .wav copied into the folder by hand
            return ToolResult.failure("this voice has no declaration of consent: save it again with save_voice "
                                      "(only the user's own voice or a voice whose owner gave consent)")
        text = str(arguments.get("text", "")).strip()
        if not text:
            return ToolResult.failure("empty text")
        from engine.tools.media.subtitles import unique_output

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        scripts = context.workspace / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        # New names: a second call within the same second never replaces the first one's audio
        text_file = unique_output(scripts, f"voice_{stamp}", ".txt")
        wav = unique_output(context.workspace / "outputs", f"voice_{stamp}", ".wav")
        text_file.write_text(text, encoding="utf-8")
        try:
            device = await synthesis_device()
            if device == "cuda":
                await context.status(msg("Synthesizing with the voice '{voice}' (GPU)", voice=reference.stem))
            else:
                await context.status(msg("Synthesizing with the voice '{voice}' (CPU, slower)", voice=reference.stem))
            language = str(arguments.get("language") or context.language or "en")
            spoken_from = reference
            if helper.name == "qwen3tts_tts.py":                    # its clip and transcript, made once
                spoken_from, extra = await self._qwen3tts_reference(context, reference)
            last = extra if helper != HELPER else [str(expressiveness_of(arguments))]
            from engine.llm.residency.helper_gpu import HelperLease

            async with HelperLease("speak_with_voice", lambda: 0).use_async(device):     # a generation waits for it
                code, output = await run_process([str(python), str(helper), str(text_file), str(spoken_from),
                                                  str(wav), language, device, *last], context.workspace,
                                                 SYNTHESIS_TIMEOUT_S)
                settings_view: SettingsView = context.services
                chatterbox = voice_python(settings_view.settings)
                if (code != 0 or not wav.exists()) and helper != HELPER and chatterbox.exists():
                    # the engine the voice was saved for failed: Chatterbox reads (as everywhere else)
                    code, output = await run_process([str(chatterbox), str(HELPER),
                                                      str(text_file), str(reference), str(wav), language, device,
                                                      str(expressiveness_of(arguments))], context.workspace,
                                                     SYNTHESIS_TIMEOUT_S)
        finally:
            text_file.unlink(missing_ok=True)           # scratch input of the helper
        if code != 0 or not wav.exists():
            return ToolResult.failure(f"synthesis failed: {output[-600:]}")
        if str(arguments.get("format") or "mp3").strip().lower() == "mp3" and os_support.find_program("ffmpeg"):
            mp3 = unique_output(wav.parent, wav.stem, ".mp3")
            converted, _ = await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-i", str(wav),
                                              str(mp3)], context.workspace, MP3_TIMEOUT_S)
            if converted == 0 and mp3.is_file():
                wav.unlink(missing_ok=True)
                wav = mp3
            else:
                mp3.unlink(missing_ok=True)             # a half-written MP3: the WAV is the result
        from engine.storage import ai_mark                  # metadata only: the engine's own watermark stays as it is
        await ai_mark.mark_for(context, [wav])
        return ToolResult(f"Audio created with the voice '{reference.stem}': {wav}", files=[wav])
