"""
Settings > Models and engines (the owner's page, engine selector block E3a): one row per task, gathered from the
services that already exist, CHEAPLY: no model is loaded, nothing runs on the GPU, nothing is downloaded or probed
over the network. What is read: the settings, the model list and Ollama's loaded models the registry and the client
already cache, the engine preferences file (a stat), and a few file checks (stat). The reranker's own detection is
the only scan (its models folder, cached for 5 minutes by the reranker itself) and is waited for at most
DETECT_WAIT_S: a page drawn before it ends says "not known yet".

  chat, coding    router.fast_model / router.agent_model (ollama.default_model without the router): the engine of
                  today's code or the owner's own choice (data/engine_preferences.json: the SAME choice the chat bar
                  shows, written by PUT /api/models/{model}/engine)
  vision          ollama.vision_model (+ vision_model_quality when the VRAM allows it)
  embedding       memory.embedding_model on Ollama or on memory.embedding_server
  reranker        knowledge.reranker (+ reranker_model, reranker_gpu_layers)
  pdf             knowledge.pdf_extractor, knowledge.ocr, knowledge.granite_docling
  transcription   speech.stt_parakeet: faster-whisper or Parakeet-TDT (speech.stt_model / stt_model_accurate)
  voice           speech.tts_default_voice (Piper or Kokoro) and the saved voices' engines that are installed
  separation      audio.separation_device; BS-RoFormer vocals and htdemucs (the weights' licence is unclear)
  image, video    comfyui.image_model / video_model (ComfyUI)
  music           comfyui.music_model: ACE-Step v1 or 1.5 (the song generator choice, data/music_model.json)

WRITABLE lists the choices this page may change; each one is written through the guarded path of the other settings
pages (engine/core/settings/local_edit.py: only that line of config/settings.local.yaml, a backup first, the new text
parsed again) and applied to the running settings at once (every reader reads it at its next use; the reranker is
made again with the new mode).

coding_proposal: a coding model the coding bench measured on this computer that clearly beats router.agent_model
(engine/api/coding_model_proposal.py; read only when the page asks, None without bench results); accepting it writes
router.agent_model through the same guarded path and gives it to the running router.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine.core.service_views import (MediaBackends, MemoryKnowledge, ModelAccess, ModelMemory, SettingsView,
    TaskEngines)

logger = logging.getLogger(__name__)

DETECT_WAIT_S = 1.0                 # the reranker's first detection: waited for at most this long (then "not known")
OLLAMA_WAIT_S = 1.5                 # Ollama's model list / loaded models when nothing is cached yet
TASKS = ("chat", "coding", "vision", "embedding", "reranker", "pdf", "transcription", "voice", "separation", "image",
         "video", "music")
BOOL = (True, False)
# key -> the values it accepts (the settings' own vocabularies)
WRITABLE: dict[str, tuple] = {
    "engines.selector": BOOL,
    "knowledge.reranker": ("auto", "llamacpp", "local", "ollama", "off"),
    "knowledge.pdf_extractor": ("auto", "pypdf", "pdftotext", "docling", "granite_docling"),
    "knowledge.ocr": ("auto", "tesseract", "vision", "granite_docling", "off"),
    "knowledge.granite_docling": BOOL,
    "speech.stt_parakeet": ("off", "fast", "accurate", "both"),
    "audio.separation_device": ("auto", "cpu", "cuda"),
    "comfyui.music_generator": ("ace_step_v1", "ace_step_15"),     # data/music_model.json (music_choice.save)
}
ENGINE_CHOICE = "engine"            # a chat model's engine: the per-user preference of the engine selector
PDF_LABELS = {"auto": "pypdf", "pypdf": "pypdf", "pdftotext": "Poppler pdftotext", "docling": "Docling",
              "granite_docling": "Granite-Docling v2"}
RERANKER_LABELS = {"llamacpp": "llama.cpp (llama-server --reranking)", "local": "sentence-transformers",
                   "ollama": "Ollama"}
_detections: dict[int, asyncio.Task] = {}       # the reranker detection a page started, kept when it outlives a page


def _row(task: str, **fields: Any) -> dict[str, Any]:
    row = {"task": task, "model": "", "also": [], "engine": "", "choices": [], "installed": None, "in_use": None,
           "measured": None, "detail": "", "licence": False, "available": True}
    row.update(fields)
    return row


def _choice(key: str, value: Any, *, editable: bool = True, reason: str = "", model: str = "",
            options: tuple | None = None) -> dict[str, Any]:
    values = WRITABLE.get(key, options or ())
    return {"key": key, "value": value, "options": list(values), "auto": value == "auto", "editable": editable,
            "reason": reason, "model": model}


def _section(settings: Any, name: str) -> Any:
    if name == "audio":
        from engine.tools.media.audio import audio_settings

        return audio_settings(settings)
    return getattr(settings, name, None)


def current(settings: Any, key: str) -> Any:
    """The running value of a WRITABLE key."""
    if key == "comfyui.music_generator":
        from engine.integrations.comfyui.music import music_family

        config = getattr(settings.comfyui, "music_model", None) or {}
        return music_family(config) if config else ""
    section, name = key.split(".", 1)
    return getattr(_section(settings, section), name, None)


def _exists(path: Any) -> bool:
    try:
        return bool(path) and Path(str(path)).expanduser().exists()
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# What the services already know (cached by them)
# --------------------------------------------------------------------------- #

class Known:
    """The model list and the loaded models, read once per page: from the caches when they are warm."""

    def __init__(self, services: ModelAccess):
        self.services = services
        self.models: dict[str, Any] = {}
        self.listed = False
        self.loaded: set[str] | None = None

    async def read(self) -> "Known":
        registry = getattr(self.services, "models", None)
        if registry is not None:
            try:
                infos = await asyncio.wait_for(registry.list_models(), OLLAMA_WAIT_S)
                self.models, self.listed = {info.name: info for info in infos}, True
            except Exception as exc:                       # Ollama down or slow: "not known"
                logger.debug("Models and engines: model list not read: %s", exc)
        ollama = getattr(self.services, "ollama", None)
        if ollama is not None:
            try:
                loaded = await asyncio.wait_for(ollama.loaded_models(), OLLAMA_WAIT_S)
                self.loaded = {str(item.get("name") or item.get("model") or "") for item in loaded}
            except Exception as exc:
                logger.debug("Models and engines: loaded models not read: %s", exc)
        server = getattr(getattr(self.services, "llamacpp", None), "_server", None)
        if server is not None and getattr(server, "alive", False) and self.loaded is not None:
            self.loaded.add(str(getattr(server, "model", "") or ""))
        return self

    def installed(self, model: str) -> bool | None:
        if not model:
            return None
        return model in self.models if self.listed else None

    def in_use(self, model: str) -> bool | None:
        return (model in self.loaded) if self.loaded is not None and model else None


# --------------------------------------------------------------------------- #
# The language models: chat, coding, vision, embedding
# --------------------------------------------------------------------------- #

def chat_models(settings: Any) -> tuple[str, str]:
    """(the chat's model, the coding model) of the "auto" model: the router's, else ollama.default_model."""
    default = str(settings.ollama.default_model or "")
    router = getattr(settings, "router", None)
    if router is None or not router.enabled:
        return default, default
    return str(router.fast_model or default), str(router.agent_model or router.fast_model or default)


async def _engine_of(services: ModelAccess, known: Known, model: str, user_id: str | None) -> tuple[str, str, bool]:
    """(the engine serving `model` now, the user's choice, the selector is on)."""
    from engine.llm.engines import AUTO, LABELS
    from engine.llm.engines.registry import selector_of

    selector = selector_of(services)
    info = known.models.get(model) or SimpleNamespace(source="")     # never a registry refresh from this page
    kind = await selector.kind(model, info)
    today = selector.today(model, kind) if kind else ""
    preference = await asyncio.to_thread(selector.preferences.get, user_id, model)
    engine = preference if selector.on and preference != AUTO else today
    return LABELS.get(engine, ""), preference, selector.on


async def _speeds(services: ModelAccess, model: str) -> dict[str, dict[str, float]]:
    """The engines the calibration measured for `model` on this computer (read only while the selector is on, like the
    calibration file itself); {} when none or not readable: the page then shows no speed."""
    from engine.llm.engines.calibration import calibrator_of

    try:
        return await calibrator_of(services).measured(model)
    except Exception as exc:                     # a page that opens matters more than its speeds
        logger.debug("Models and engines: the measured speeds of %s not read: %s", model, exc)
        return {}


async def language_rows(services: ModelAccess, known: Known, user_id: str | None) -> list[dict[str, Any]]:
    from engine.llm.engines.routing import calibrated

    settings = services.settings
    rows = []
    chat, coding = chat_models(settings)
    for task, model in (("chat", chat), ("coding", coding)):
        engine, preference, selector = await _engine_of(services, known, model, user_id)
        choice = _choice(ENGINE_CHOICE, preference, editable=selector, reason="" if selector else "selector_off",
                         model=model, options=("auto", "ollama", "llamacpp", "colibri", "vllm", "strata"))
        rows.append(_row(task, model=model, engine=engine, choices=[choice], installed=known.installed(model),
                         in_use=known.in_use(model), measured=calibrated(),
                         speeds=await _speeds(services, model) if selector else {}))
    vision = str(settings.ollama.vision_model or "")
    quality = str(getattr(settings.ollama, "vision_model_quality", "") or "")
    engine, _, _ = await _engine_of(services, known, vision, user_id)
    rows.append(_row("vision", model=vision, also=[quality] if quality and quality != vision else [], engine=engine,
                     installed=known.installed(vision), in_use=known.in_use(vision)))
    memory = settings.memory
    server = str(getattr(memory, "embedding_server", "") or "")
    model = str(memory.embedding_model or "")
    rows.append(_row("embedding", model=model, engine="llama-server (--embeddings)" if server else "Ollama",
                     detail=server, installed=None if server else known.installed(model),
                     in_use=None if server else known.in_use(model)))
    return rows


# --------------------------------------------------------------------------- #
# Document search: reranker, PDF reading
# --------------------------------------------------------------------------- #

async def _reranker_status(reranker: Any) -> Any:
    """The reranker's own detection (cached by it for 5 minutes); a first one longer than DETECT_WAIT_S goes on in
    the background (the next page reads its result) and this page says "not known yet"."""
    task = _detections.get(id(reranker))
    if task is None or task.done():
        task = asyncio.ensure_future(reranker.status())
        _detections.clear()
        _detections[id(reranker)] = task
    try:
        return await asyncio.wait_for(asyncio.shield(task), DETECT_WAIT_S)
    except asyncio.TimeoutError:
        return None


async def reranker_row(services: MemoryKnowledge) -> dict[str, Any]:
    options = services.settings.knowledge
    mode = str(options.reranker or "auto")
    knowledge = getattr(services, "knowledge", None)
    choice = _choice("knowledge.reranker", mode, editable=knowledge is not None,
                     reason="" if knowledge is not None else "feature_off")
    if knowledge is None:
        return _row("reranker", choices=[choice], available=False)
    if mode == "off":
        return _row("reranker", choices=[choice])
    reranker = knowledge.reranker
    status = await _reranker_status(reranker)
    if status is None:
        return _row("reranker", model=str(options.reranker_model or ""), choices=[choice], detail="checking")
    device = status.device or ("cpu" if int(getattr(options, "reranker_gpu_layers", 0) or 0) == 0 else "gpu")
    return _row("reranker", model=status.model or str(options.reranker_model or ""), choices=[choice],
                engine=RERANKER_LABELS.get(str(status.backend or ""), ""), installed=status.available,
                in_use=bool(getattr(reranker, "server_running", False)) if status.backend == "llamacpp" else None,
                detail=(f"{device}" if status.available else status.reason))


def pdf_row(settings: Any) -> dict[str, Any]:
    from engine.core.platform.program_paths import which
    from engine.knowledge import granite_docling

    options = settings.knowledge
    extractor, ocr = str(options.pdf_extractor or "auto"), str(options.ocr or "auto")
    granite_on = bool(getattr(options, "granite_docling", False))
    granite_wanted = extractor == "granite_docling" or ocr == "granite_docling" or granite_on
    granite_ready = _exists(granite_docling.python_path(settings)) and \
        (granite_docling.model_path(settings) / "config.json").is_file()
    ready = {"auto": True, "pypdf": True, "pdftotext": bool(which("pdftotext")),
             "docling": importlib.util.find_spec("docling") is not None, "granite_docling": granite_ready}
    engine = PDF_LABELS.get(extractor, extractor)
    if extractor == "auto" and granite_on and granite_ready:
        engine += " + Granite-Docling v2"
    ocr_engine = {"tesseract": "Tesseract", "vision": "vision model", "granite_docling": "Granite-Docling v2",
                  "off": "off"}.get(ocr) or ("Tesseract" if which("tesseract") else "vision model")
    installed = ready.get(extractor, False) and (ocr != "granite_docling" or granite_ready)
    detail = f"OCR: {ocr_engine}"
    if granite_wanted and not granite_ready:
        detail += f"; Granite-Docling missing: {granite_docling.model_path(settings)}"
    return _row("pdf", model=granite_docling.MODEL_FOLDER if granite_wanted else "", engine=engine, detail=detail,
                choices=[_choice("knowledge.pdf_extractor", extractor), _choice("knowledge.ocr", ocr),
                         _choice("knowledge.granite_docling", granite_on)],
                installed=bool(installed))


# --------------------------------------------------------------------------- #
# Speech: transcription, voice, audio separation
# --------------------------------------------------------------------------- #

def transcription_row(services: MediaBackends) -> dict[str, Any]:
    from engine.assistant.speech import parakeet_worker
    from engine.assistant.speech.speech_to_text import ACCURATE, FAST, PARAKEET

    speech = services.settings.speech
    choice = _choice("speech.stt_parakeet", str(getattr(speech, "stt_parakeet", "off") or "off"))
    stt = getattr(services, "stt", None)
    if stt is None:
        return _row("transcription", choices=[choice], available=False)
    engine = stt.engine(FAST)
    fast, accurate = stt.model_name(FAST), stt.model_name(ACCURATE)
    factor, measured = stt.real_time_factor(FAST)
    detail = ""
    if stt.parakeet_wanted(FAST) or stt.parakeet_wanted(ACCURATE):
        missing = stt.parakeet_worker().missing()
        detail = f"Parakeet not usable here ({missing} missing): faster-whisper is used" if missing else ""
    elif measured:
        detail = f"{factor:.2f} s per second of audio"
    return _row("transcription", model=fast, also=[accurate] if accurate and accurate != fast else [],
                engine=parakeet_worker.LABEL if engine == PARAKEET else "faster-whisper", choices=[choice],
                installed=bool(stt.fast_model_on_disk()), measured=bool(measured), detail=detail)


def voice_row(services: SettingsView) -> dict[str, Any]:
    from engine.assistant.speech import clone_engines

    speech = services.settings.speech
    voice = str(getattr(speech, "tts_default_voice", "") or "")
    piper = (getattr(speech, "tts_voices", None) or {}).get(voice)
    kokoro = (getattr(speech, "kokoro_voices", None) or {}).get(voice)
    engine = "Piper" if piper else ("Kokoro" if kokoro else "")
    installed = _exists(piper) if piper else None
    saved = [(clone_engines.LABELS[clone_engines.QWEN3TTS], clone_engines.qwen3tts_python(speech)),
             (clone_engines.LABELS[clone_engines.CHATTERBOX],
              Path(str(getattr(speech, "voice_python", "") or "~/miniforge3/envs/carlegid_voice/bin/python"))),
             (clone_engines.LABELS[clone_engines.WHISPERSPEECH], clone_engines.whisperspeech_python(speech))]
    return _row("voice", model=voice, engine=engine, installed=installed,
                also=[label for label, python in saved if _exists(python)])


def separation_row(settings: Any) -> dict[str, Any]:
    from engine.tools.media import separation

    device = str(getattr(_section(settings, "audio"), "separation_device", "auto") or "auto")
    vocals, stems = separation.problem(settings, "vocals"), separation.problem(settings, "stems")
    return _row("separation", model=separation.model_for(settings, "vocals").label,
                also=[separation.model_for(settings, "stems").label], engine="audio-separator",
                choices=[_choice("audio.separation_device", device)], installed=not vocals or not stems,
                detail=vocals or stems, licence=True)


# --------------------------------------------------------------------------- #
# Generation: image, video, music (ComfyUI)
# --------------------------------------------------------------------------- #

def generation_rows(services: MediaBackends) -> list[dict[str, Any]]:
    comfyui = services.settings.comfyui
    if getattr(services, "comfy", None) is None:
        return [_row(task, available=False) for task in ("image", "video", "music")]
    from engine.integrations.comfyui import music_choice

    manager = getattr(services, "comfy_server", None)
    running = True if manager is not None and manager.started_here() else None
    rows = []
    for task, config, key, folder in (("image", comfyui.image_model, "unet", "diffusion_models"),
                                      ("video", comfyui.video_model, "unet_gguf", "diffusion_models")):
        name = str((config or {}).get(key) or "")
        found = any((place / name).is_file() for place in music_choice.model_folders(comfyui.root_dir, folder)) \
            if name else None
        rows.append(_row(task, model=name, engine="ComfyUI", installed=found, in_use=running if name else None))
    view = music_choice.view(comfyui)
    chosen = next((item for item in view["generators"] if item["id"] == view["current"]), None)
    installed = [item["id"] for item in view["generators"] if item["installed"]]
    choice = _choice("comfyui.music_generator", view["current"] or "", editable=bool(view["configured"]),
                     reason="" if view["configured"] else "not_configured")
    choice["installed"] = installed
    rows.append(_row("music", model=chosen["checkpoint"] if chosen else "", engine="ComfyUI", choices=[choice],
                     installed=chosen["installed"] if chosen else None, in_use=running if chosen else None,
                     detail=", ".join(chosen["missing"]) if chosen and chosen["missing"] else ""))
    return rows


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

def _safe(task: str, build) -> list[dict[str, Any]]:
    try:
        built = build()
        return built if isinstance(built, list) else [built]
    except Exception as exc:                              # one service that fails never hides the other rows
        logger.warning("Models and engines: the %s row failed: %s", task, exc)
        return [_row(task, detail=f"not read: {exc}")]


async def _safe_async(task: str, build) -> list[dict[str, Any]]:
    try:
        built = await build()
        return built if isinstance(built, list) else [built]
    except Exception as exc:
        logger.warning("Models and engines: the %s row failed: %s", task, exc)
        return [_row(task, detail=f"not read: {exc}")]


async def page(services: TaskEngines, user_id: str | None) -> dict[str, Any]:
    """Every task's row (TASKS order) and the selector's state."""
    from engine.llm.engines.routing import calibrated

    settings = services.settings
    proposal: list[dict[str, Any] | None] = [None]

    async def language() -> list[dict[str, Any]]:
        known = await Known(services).read()
        rows = await _safe_async("chat", lambda: language_rows(services, known, user_id))
        proposal[0] = await coding_proposal(services, known)
        return rows

    parts = await asyncio.gather(                         # side by side: the page waits for the slowest part only
        language(), _safe_async("reranker", lambda: reranker_row(services)),
        asyncio.to_thread(lambda: [
            *_safe("pdf", lambda: pdf_row(settings)), *_safe("transcription", lambda: transcription_row(services)),
            *_safe("voice", lambda: voice_row(services)), *_safe("separation", lambda: separation_row(settings)),
            *_safe("image", lambda: generation_rows(services))]))
    rows = [row for part in parts for row in part]
    order = {task: index for index, task in enumerate(TASKS)}
    rows.sort(key=lambda row: order.get(row["task"], len(order)))
    selector = bool(getattr(getattr(settings, "engines", None), "selector", False))
    return {"selector": selector, "calibrated": calibrated(), "tasks": rows, "coding_proposal": proposal[0]}


async def coding_proposal(services: ModelAccess, known: Known) -> dict[str, Any] | None:
    """The coding model measured better on this computer (coding_model_proposal.py); None on any failure."""
    from engine.api import coding_model_proposal

    try:
        return await coding_model_proposal.proposal(services, known.models if known.listed else None,
                                                    chat_models(services.settings)[1])
    except Exception as exc:                              # never a reason for the page not to open
        logger.warning("Models and engines: the coding model proposal failed: %s", exc)
        return None


# --------------------------------------------------------------------------- #
# A choice
# --------------------------------------------------------------------------- #

def checked(key: str, value: Any) -> Any:
    """The value to write; ValueError when the key is not one of this page's or the value not one it accepts."""
    if key not in WRITABLE:
        raise KeyError(key)
    accepted = WRITABLE[key]
    if accepted is BOOL:
        if not isinstance(value, bool):
            raise ValueError(key)
        return value
    if not isinstance(value, str) or value not in accepted:
        raise ValueError(key)
    return value


def write(settings: Any, key: str, value: Any, local_path: Path, backup_dir: Path) -> str | None:
    """Writes one choice through the guarded path (a backup of the old file first) and applies it to the running
    settings; the backup's path (None when nothing changed). ValueError: the file cannot be edited safely or the
    music generator cannot be chosen (its files missing)."""
    if key == "comfyui.music_generator":
        from engine.integrations.comfyui import music_choice

        music_choice.save(settings.paths.data_dir, settings.comfyui, value)     # MusicChoiceError is a ValueError
        return None
    if current(settings, key) == value:
        return None
    from engine.core.settings.local_edit import write_local_values

    section, name = key.split(".", 1)
    backup = write_local_values([((section, name), value)], local_path, backup_dir, "models_engines")
    setattr(_section(settings, section), name, value)
    return str(backup) if backup else None


async def after_write(services: ModelMemory, key: str) -> None:
    """What a running service must do for a choice to apply now: the reranker is made again with the new mode; the
    router takes the new coding model (it keeps its own copy of router.agent_model)."""
    knowledge = getattr(services, "knowledge", None)
    if key == "knowledge.reranker" and knowledge is not None:
        _detections.clear()
        await knowledge.reset_reranker()
    router = getattr(services, "router", None)
    if key == "router.agent_model" and router is not None:
        router.agent_model = services.settings.router.agent_model


__all__ = ["ENGINE_CHOICE", "TASKS", "WRITABLE", "after_write", "checked", "coding_proposal", "current", "page",
           "write"]
