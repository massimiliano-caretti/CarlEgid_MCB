"""
What each Media studio action needs and whether it is here now (UNS-11): cheap checks only (a program on PATH, a
setting, a file on disk), so opening the page never loads a model, starts ComfyUI or downloads anything. The tools
keep their own checks: an action the page offers can still be refused, with the tool's reason.

  tool_for(services, operation, context)   the tool instance the action calls, or None when it does not exist for
                                           this account (its feature off, its domain agent off or owner-only)
  report(services, context)                {operation id: {"available", "missing": [texts], "consent"}}; "consent" =
                                           "speech_model" when only the one-time speech model download (with the
                                           owner's OK, the microphone's own path) is missing
  voices(services, context)                the standard voices (Piper / Kokoro) and the account's saved voices
"""

from __future__ import annotations

from typing import Any

from engine.api.media_studio.operations import OPERATIONS, Operation
from engine.core.i18n import localization_fields, msg
from engine.core.service_views import Channels, MediaBackends, ToolCatalogue

SPEECH_MODEL = "speech_model"


def tool_for(services: ToolCatalogue, operation: Operation, context: Any) -> Any:
    if not operation.agent:
        return services.tools.get(operation.tool)
    from engine.core.features import gated
    from engine.domains.framework import registry
    from engine.tools.framework.tool_variants import apply_variants

    settings = services.settings
    if registry.enabled(settings):
        registry.load_optional(settings)
    agent = registry.get(operation.agent)
    if agent is None or not registry.usable(agent, settings, bool(context.restricted), context.user_id):
        return None
    for factory in gated(agent.agent_tools, settings):
        if getattr(factory, "name", None) == operation.tool:
            tool = factory()
            apply_variants([tool], settings)
            return tool
    return None


def _text(text: str) -> dict:
    return {"text": str(text), **localization_fields(text)}


def model_files_missing(comfyui: Any, need: str) -> list[str]:
    """The files of the configured music / video model that none of ComfyUI's model folders holds ("<folder>/<file>"):
    the music generator in force (engine/integrations/comfyui/music_choice.py), the Wan model's three files. A file
    lookup only (live 2026-12-01: the default ACE-Step v1 checkpoint was absent and the page still offered Music)."""
    from engine.integrations.comfyui import music_choice
    from engine.integrations.comfyui.music import music_family

    config = dict(getattr(comfyui, need, None) or {})
    root = getattr(comfyui, "root_dir", "") or ""
    if need == "music_model":
        return music_choice.missing_files(config, root, music_family(config))
    wanted = [("diffusion_models", config.get("unet_gguf") or config.get("unet")), ("text_encoders", config.get("clip")),
              ("vae", config.get("vae"))]
    return [f"{folder}/{name}" for folder, name in wanted if name and not any(
        (place / str(name)).is_file() for place in music_choice.model_folders(root, folder))]


def _missing(services: MediaBackends, need: str) -> str:
    """'' when the need is met here, else what is missing (translatable)."""
    from engine.core.platform import os_support

    settings = services.settings
    if need == "ffmpeg":
        return "" if os_support.find_program("ffmpeg") else msg("ffmpeg is not installed on this computer")
    if need in ("music_model", "video_model"):
        if getattr(services, "comfy", None) is None:
            return msg("Image and video generation (ComfyUI) is turned off")
        configured = getattr(settings.comfyui, need, None)
        if not configured:
            return msg("No model is set for this in the settings (comfyui.{name})", name=need)
        absent = model_files_missing(settings.comfyui, need)
        return msg("The model set for this is not on this computer (missing {files})",
                   files=", ".join(absent)) if absent else ""
    if need == SPEECH_MODEL:
        stt = services.stt
        on_disk = getattr(stt, "fast_model_on_disk", None)
        return "" if not callable(on_disk) or on_disk() else msg("The speech recognition model is not on this computer")
    if need == "voice_env":
        from engine.tools.media.voices import voice_python

        return "" if voice_python(settings).exists() else msg("The voice cloning environment is not installed")
    if need == "piper":
        return "" if services.tts.available_voices() else msg("No voice for reading aloud is installed")
    if need in ("separation_stems", "separation_vocals"):
        from engine.tools.media.separation import problem

        absent = problem(settings, need.split("_", 1)[1])
        return msg("The audio separation environment or its model is not on this computer") if absent else ""
    if need == "mt_engine":
        translation = getattr(settings, "translation", None)
        engine = str(getattr(translation, "mt_engine", "auto") or "auto")
        return msg("Machine translation is turned off (translation.mt_engine: none)") if engine == "none" else ""
    return ""


def report(services: Channels, context: Any) -> dict[str, dict]:
    """Blocking (a program lookup, a file check): call it in a worker thread."""
    checked: dict[str, str] = {}
    found: dict[str, dict] = {}
    for operation in OPERATIONS.values():
        available = tool_for(services, operation, context) is not None
        missing = []
        for need in operation.needs if available else ():
            if need not in checked:
                try:
                    checked[need] = _missing(services, need)
                except Exception:                       # cannot tell here: the tool says it when it runs
                    checked[need] = ""
            if checked[need]:
                missing.append(need)
        consent = SPEECH_MODEL if missing == [SPEECH_MODEL] and not context.restricted else ""
        found[operation.id] = {"available": available, "missing": [_text(checked[need]) for need in missing],
                               "consent": consent}
    return found


def voices(services: Channels, context: Any) -> dict[str, list[str]]:
    """Blocking (the Kokoro check, the voices folder): call it in a worker thread."""
    from engine.tools.media.voices import has_consent, saved_names

    try:
        standard = list(services.tts.available_voices())
    except Exception:                                   # no voice engine: the page offers none
        standard = []
    saved = []
    if services.tools.get("speak_with_voice") is not None:
        saved = sorted(name for name, folder in saved_names(context).items() if has_consent(folder, name))
    return {"standard": standard, "saved": saved}
