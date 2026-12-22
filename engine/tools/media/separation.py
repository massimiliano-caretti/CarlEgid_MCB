"""
Audio source separation (owner, 2026-12-08: a general CarlEgid tool, usable from any chat): a song or a recording
split into NEW audio files, with python-audio-separator (MIT) in its own environment and models already on disk.

  mode vocals   the voice alone + the instrumental (backing track): BS-RoFormer, the UVR checkpoint
                model_bs_roformer_ep_317_sdr_12.9755.ckpt (+ its .yaml), the best vocals of the free models
  mode stems    vocals, drums, bass, other: htdemucs (Demucs v4: htdemucs.yaml + 955717e8-8726e21a.th)

The models live in <audio.separation_models_dir or paths.models_dir>/BS-RoFormer-vocals/ and .../htdemucs/;
CarlEgid never downloads them (engine/sandbox/helpers/audio_separation.py loads the files it is given and refuses
any download; the task sandbox runs it with the network off). The interpreter is audio.separation_python.

LICENCE: the code is MIT, the WEIGHTS have no clear licence (htdemucs was trained with MUSDB18, research-only data
according to its maintainer; the UVR BS-RoFormer checkpoint publishes none). The tool's description says it, the
first separation of each account returns the full warning, every result a short reminder; the Media studio's
"Separate" action and the music agent show it too (docs/THIRD_PARTY_NOTICES.md).

The core (run_separation) is synchronous and takes the program runner of its caller: the separate_audio tool below
(the GPU only with room beside the chat model, else the CPU; status lines while it works) and the music agent's stems /
karaoke (engine/domains/arts/music/tools/audio.py) run the same code. A failed, timed-out or stopped run removes the new
folder it made (only that folder: nothing of the user is ever touched). The tool opens its own ProcessScope, nested
in its caller's (a model's turn, or invoke_tool for the Media studio and the scheduled calls: engine/agents/loop/
invoke.py), so that a stopped separation ends its program before its shared GPU use is given back (up to an hour of
CPU / GPU otherwise).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.core.i18n import msg
from engine.core.platform.processes import ProcessScope
from engine.core.service_views import ModelAccess, SettingsView
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "audio_separation.py"
DEFAULT_PYTHON = "~/miniforge3/envs/carlegid_media/bin/python"
RESULT_PREFIX = "@@RESULT "
MODES = ("vocals", "stems")
STEM_NAMES = {"vocals": ("vocals", "instrumental"), "stems": ("vocals", "drums", "bass", "other")}  # = helper STEMS
QUALITIES = ("auto", "fast", "best")
DEVICES = ("auto", "cpu", "cuda")
HEARTBEAT_S = 15.0
LICENCE_SHORT = "model weights' licence unclear: personal, non-commercial use only"
LICENCE_WARNING = (
    "LICENCE WARNING (tell the user once): the separation code is MIT, but the model weights have no clear licence. "
    "htdemucs (Demucs) was trained with MUSDB18 data, which its maintainer says are for research only (the 6-stem "
    "model is likely CC BY-NC); the BS-RoFormer vocals checkpoint (UVR) has no published licence. Use the separated "
    "tracks for personal, non-commercial purposes; check the rights before publishing or selling them (and the "
    "song's own copyright always applies).")
LICENCE_STORE = "audio_separation"        # its store of the data folder (engine/maintenance/backup_manifest.py)
LICENCE_MARKER = (LICENCE_STORE, "licence_shown.json")


class SeparationError(Exception):
    """A separation that cannot run or failed: the reason is for the user."""


@dataclass(frozen=True)
class Model:
    mode: str
    label: str
    file: Path                    # what the helper loads (the checkpoint / the Demucs bag .yaml)
    needed: tuple[Path, ...]      # every file that must be on disk
    stems: tuple[str, ...]
    vram_mb: int                  # free VRAM below which "auto" stays on the CPU


# --------------------------------------------------------------------------- #
# Settings, models, what is missing
# --------------------------------------------------------------------------- #

def _audio(settings):
    from engine.tools.media.audio import audio_settings

    return audio_settings(settings)


def separation_python(settings) -> Path:
    from engine.core.settings import resolve_executable

    configured = str(getattr(_audio(settings), "separation_python", "") or "").strip()
    return resolve_executable(configured or DEFAULT_PYTHON)


def models_folder(settings) -> Path:
    configured = str(getattr(_audio(settings), "separation_models_dir", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(getattr(getattr(settings, "paths", None), "models_dir", "") or Path.home() / "models").expanduser()


def model_for(settings, mode: str) -> Model:
    root = models_folder(settings)
    if mode == "vocals":
        folder = root / "BS-RoFormer-vocals"
        checkpoint = folder / "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
        return Model("vocals", "BS-RoFormer vocals (UVR checkpoint, audio-separator)", checkpoint,
                     (checkpoint, checkpoint.with_suffix(".yaml")), STEM_NAMES["vocals"], 3000)
    folder = root / "htdemucs"
    bag = folder / "htdemucs.yaml"
    return Model("stems", "htdemucs (Demucs v4, audio-separator)", bag, (bag, folder / "955717e8-8726e21a.th"),
                 STEM_NAMES["stems"], 2000)


def problem(settings, mode: str) -> str:
    """'' when this mode can run here, else what is missing (CarlEgid never downloads or installs it)."""
    python = separation_python(settings)
    if not python.exists():
        return (f"The audio separation environment is not installed (audio.separation_python: {python}). It is a "
                "Python environment with audio-separator (MIT); CarlEgid never installs it by itself.")
    absent = [str(path) for path in model_for(settings, mode).needed if not path.is_file()]
    if absent:
        return (f"The separation model is not on this computer (missing {', '.join(absent)}) and CarlEgid never "
                "downloads it by itself: ask the user to put the files there (audio.separation_models_dir / "
                "paths.models_dir).")
    return ""


def quality_for(quality: str, device: str) -> str:
    return quality if quality in ("fast", "best") else ("best" if device == "cuda" else "fast")


# --------------------------------------------------------------------------- #
# The run (synchronous: the caller's runner starts the program)
# --------------------------------------------------------------------------- #

def stem_of(source: Path) -> str:
    from engine.storage.output_names import clean_stem

    return clean_stem(source.stem, "audio", limit=60, dots=False)


def new_folder(outputs: Path, source: Path, mode: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    folder = unique_output(outputs, f"{stem_of(source)}_{'vocals' if mode == 'vocals' else 'stems'}", "")
    folder.mkdir(parents=True)
    return folder


def readable_paths(python: Path, model: Model, source: Path) -> list[Path]:
    """What the sandboxed helper reads besides the engine's code: the source, the environment, the model files."""
    found = [source, python.parent.parent, Path(os.path.realpath(python)).parent.parent, model.file.parent]
    found += [Path(os.path.realpath(path)).parent for path in model.needed if path.is_symlink()]
    return list(dict.fromkeys(found))


def helper_command(python: Path, source: Path, folder: Path, model: Model, device: str, quality: str) -> list[str]:
    """Real paths: the sandbox binds the targets of symbolic links, not the links (HOME itself is hidden there)."""
    real = [os.path.realpath(path) for path in (source, folder, model.file)]
    return [str(python), str(HELPER), real[0], real[1], model.mode, real[2], device, quality, stem_of(source)]


def parse_result(stdout: str) -> dict | None:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(RESULT_PREFIX):
            try:
                found = json.loads(line[len(RESULT_PREFIX):])
            except ValueError:
                return None
            return found if isinstance(found, dict) else None
    return None


def remove_folder(folder: Path) -> None:
    """The run's own new folder (made by new_folder for this run): never a folder of the user."""
    shutil.rmtree(folder, ignore_errors=True)


Runner = Callable[[list[str]], subprocess.CompletedProcess]


def run_separation(source: Path, folder: Path, mode: str, settings, device: str, quality: str,
                   runner: Runner) -> dict:
    """Separates `source` into `folder` (new, empty); the result dict, or SeparationError (the folder removed)."""
    model = model_for(settings, mode)
    python = separation_python(settings)
    chosen = quality_for(quality, device)
    started = time.monotonic()
    try:
        run = runner(helper_command(python, source, folder, model, device, chosen))
    except subprocess.TimeoutExpired as exc:
        remove_folder(folder)
        raise SeparationError(f"the separation did not finish in {exc.timeout:.0f} s") from exc
    except OSError as exc:
        remove_folder(folder)
        raise SeparationError(f"the separation program did not start: {exc}") from exc
    except BaseException:                      # stopped (the program tree is killed by its runner): nothing left
        remove_folder(folder)
        raise
    result = parse_result(run.stdout) or {}
    files = [Path(path) for path in result.get("files") or [] if Path(path).is_file()]
    if run.returncode != 0 or not result.get("ok") or not files:
        remove_folder(folder)
        reason = result.get("error") or (run.stderr or run.stdout or "").strip()[-600:] or f"exit {run.returncode}"
        raise SeparationError(f"the separation failed: {reason}")
    by_stem = {name: str(path) for name in model.stems for path in files if path.stem.endswith(f"_{name}")}
    return {"folder": str(folder), "stems": by_stem or {path.stem: str(path) for path in files},
            "model": model.label, "device": device, "quality": chosen,
            "seconds": round(time.monotonic() - started, 1), "licence": LICENCE_SHORT}


def first_licence_notice(settings, user_id: str | None) -> bool:
    """True the first time this account separates (then remembered in <data>/audio_separation/licence_shown.json)."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if not data_dir:
        return True
    marker = Path(data_dir) / LICENCE_STORE / LICENCE_MARKER[1]
    key = user_id or "owner"
    try:
        seen = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else []
    except (OSError, ValueError):
        seen = []
    seen = seen if isinstance(seen, list) else []
    if key in seen:
        return False
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps([*seen, key]), encoding="utf-8")
    except OSError:
        pass
    return True


# --------------------------------------------------------------------------- #
# GPU or CPU
# --------------------------------------------------------------------------- #

async def choose_device(services: ModelAccess, model: Model) -> tuple[str, contextlib.AbstractAsyncContextManager]:
    """
    ("cuda", shared GPU use) when the GPU may take the job, else ("cpu", nothing held). auto: the GPU only when no
    generation holds or awaits it, no background job (a fine-tuning run) leases it and its free VRAM covers the chat
    model's planned footprint plus model.vram_mb plus the planner's reserve (helper_gpu.room_here; never beside a split
    model; without the engine's services the free VRAM alone): a separation never evicts the chat's model. Shared use
    (GpuCoordinator.shared) keeps a ComfyUI generation from taking the VRAM under it, as for the chat's own model calls.
    """
    wanted = str(getattr(_audio(services.settings), "separation_device", "auto") or "auto").lower()
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if wanted == "cpu" or gpu is None:
        return "cpu", contextlib.nullcontext()
    if wanted == "auto" and (gpu.generation_busy or gpu.background_holders):
        return "cpu", contextlib.nullcontext()
    from engine.llm.residency.gpu_memory import query_gpu_memory

    memory = await query_gpu_memory()
    if not memory.available or (wanted == "auto" and memory.free_mb < model.vram_mb):
        return "cpu", contextlib.nullcontext()
    if wanted == "auto":
        from engine.llm.residency import helper_gpu

        why = await helper_gpu.room_here(model.vram_mb)
        if why:
            logger.info("Separation on the CPU (the GPU is the chat model's): %s", why)
            return "cpu", contextlib.nullcontext()
    return "cuda", gpu.shared()


async def _heartbeat(context: ToolContext, started: float) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        await context.status(msg("Separating the audio: {seconds} s so far", seconds=int(time.monotonic() - started)))


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

class SeparateAudioTool(Tool):
    name = "separate_audio"
    group = "media"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("file",)
    description = (
        "Splits a song or recording into NEW audio files in the chat's outputs folder (the source is unchanged): "
        "mode vocals = the voice alone + the instrumental / backing track (BS-RoFormer); mode stems = vocals, drums, "
        "bass, other (htdemucs). Runs here: GPU when free, else CPU (slow: about the song's length or more). Models "
        "already on disk, never downloaded. The weights' licence is unclear (research-only training data): the "
        "results are for personal, non-commercial use; say so to the user.")
    input_schema = {
        "type": "object",
        "properties": {
            "file": {"type": "string", "description": "Path of the song / recording (audio or video file)"},
            "mode": {"type": "string", "enum": list(MODES), "default": "vocals",
                     "description": "vocals = voice + instrumental; stems = vocals, drums, bass, other"},
            "quality": {"type": "string", "enum": list(QUALITIES), "default": "auto",
                        "description": "auto = best on the GPU, fast on the CPU"},
        },
        "required": ["file"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        mode = arguments.get("mode") or "vocals"
        return f"separate_audio: {mode} {arguments.get('file') or ''} (new files in outputs)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ModelAccess = context.services
        settings = services.settings
        mode = str(arguments.get("mode") or "vocals").strip().lower()
        quality = str(arguments.get("quality") or "auto").strip().lower()
        if mode not in MODES or quality not in QUALITIES:
            return ToolResult.failure(f"mode must be one of {', '.join(MODES)}; quality one of {', '.join(QUALITIES)}")
        raw = str(arguments.get("file") or "").strip()
        source = resolve_target(raw, context.code_root) if raw else None
        if source is None or not source.is_file():
            return ToolResult.failure(f"file not found: {raw or '(none given)'}")
        missing = problem(settings, mode)
        if missing:
            return ToolResult.failure(missing)
        model = model_for(settings, mode)
        device, slot = await choose_device(services, model)
        folder = new_folder(context.workspace / "outputs", source, mode)
        await context.status(msg("Separating the audio with {model} ({device})", model=model.label.split(" (")[0],
                                 device="GPU" if device == "cuda" else "CPU"))
        started = time.monotonic()
        beat = asyncio.create_task(_heartbeat(context, started))
        try:
            async with slot:
                with ProcessScope():              # stopped: the program ends before the GPU use is given back
                    result = await asyncio.to_thread(run_separation, source, folder, mode, settings, device,
                                                     quality, self._runner(context, model, source, folder, device))
        except SeparationError as exc:
            return ToolResult.failure(str(exc))
        except BaseException:
            remove_folder(folder)                 # stopped while it ran: its partial files go with it
            raise
        finally:
            beat.cancel()
        if first_licence_notice(settings, context.user_id):
            result["licence_warning"] = LICENCE_WARNING
        files = [Path(path) for path in result["stems"].values()]
        return ToolResult(json.dumps(result, ensure_ascii=False, indent=1), files=files)

    @staticmethod
    def _runner(context: ToolContext, model: Model, source: Path, folder: Path, device: str) -> Runner:
        from engine.core.platform import processes
        from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

        view: SettingsView = context.services
        settings = view.settings
        python = separation_python(settings)
        prefix = sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[folder], network=False,
                                    readable=readable_paths(python, model, source), gpu=device == "cuda")
        timeout = float(getattr(_audio(settings), "separation_timeout_s", 3600) or 3600)

        def runner(command: list[str]) -> subprocess.CompletedProcess:
            return processes.run([*(prefix or []), *command], capture_output=True, text=True, timeout=timeout,
                                 check=False)

        return runner
