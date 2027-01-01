"""
One photograph of an object becomes a 3D mesh with TripoSR (TODO_LIST OBJ-3, owner 2026-12-18; MIT code and weights),
behind model3d.photo_to_3d (off by default). The first builder of the photo route: everything goes through
engine/tools/media/photo3d.py reconstruct_from_photo (the likeness guard, the compulsory mark with the route "photo",
the strongest notice), so a reconstruction is always marked as invented geometry and never as a measurement.

  create_3d_model {"photo": "<path>"}   the tool's argument, NOT in its schema (no schema growth without the owner's
                                         OK): a call that names a photo takes this route; the tool's choice_words fills
                                         the required scene so a photo-only call passes the strict check

The model runs in its own program (engine/sandbox/helpers/triposr_mesh.py, the "carlegid_media" environment, the task
sandbox with the network off): the engine never imports torch for it, and the VRAM is freed when the program ends.
The GPU: refused with the reason when a generation runs or waits, or a background job (a fine-tuning run) holds a
lease (nothing is preempted); else the whole GPU is taken as for a ComfyUI generation (generation.exclusive_gpu: the
chat requests in progress finish first, never cut; the language models' VRAM freed), and refused again when less than
MIN_FREE_MB is free then (another program holds it). Measured on this 8 GB card (2026-12-19, resolution 256, a
synthetic mug): peak 2.0 GB reserved by torch (2.2 GB on nvidia-smi with the CUDA context), 11-15 s from the start of
the program (the model loaded from disk each time).

The background: no rembg (it would download another model). A photo with transparency keeps it; otherwise the object
is what differs from the border's colour: a photo of the object on a plain background is asked for, and the result
says when the border was not plain. Vertex colours, no texture. Weights and configs in <paths.models_dir>/TripoSR
(model.ckpt 1,677,246,742 bytes, config.yaml, dino-vitb16/config.json): never downloaded by CarlEgid.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess
from engine.tools.framework.base import ToolContext, ToolResult, resolve_target

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "triposr_mesh.py"
DEFAULT_PYTHON = "~/miniforge3/envs/carlegid_media/bin/python"
MODEL_FOLDER = "TripoSR"
MODEL_FILES = ("config.yaml", "model.ckpt", "dino-vitb16/config.json")
PHOTO_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
MIN_FREE_MB = 3000            # measured peak 2.2 GB (nvidia-smi, resolution 256) + room for the allocator
RESULT_PREFIX = "@@RESULT "
OFF = ("The reconstruction of a 3D model from a photograph is switched off (model3d.photo_to_3d: Settings > Models, "
       "or config/settings.local.yaml). It is never turned on by the chat.")
NOT_PLAIN = ("The photograph's background is not plain: the reconstruction may hold part of it. A photo of the object "
             "alone on a plain background (or with a transparent background) works best.")


class PhotoMeshRefused(Exception):
    """A reconstruction that must not start now: the reason is for the user."""


def _settings(context: ToolContext):
    from engine.tools.media.model3d import model3d_settings

    return model3d_settings(context)


def photo_python(settings) -> Path:
    from engine.core.settings import resolve_executable

    return resolve_executable(str(getattr(settings, "photo_python", "") or "").strip() or DEFAULT_PYTHON)


def model_folder(model3d, paths) -> Path:
    configured = str(getattr(model3d, "photo_model_dir", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(str(getattr(paths, "models_dir", "") or "~/models")).expanduser() / MODEL_FOLDER


def problem(model3d, paths) -> str:
    """'' when TripoSR can run here, else what is missing (CarlEgid never downloads or installs it)."""
    python = photo_python(model3d)
    if not python.exists():
        return (f"The media environment is not installed (model3d.photo_python: {python}); CarlEgid never installs "
                "it by itself (docs/INSTALL.md, the media environment).")
    folder = model_folder(model3d, paths)
    absent = [name for name in MODEL_FILES if not (folder / name).is_file()]
    if absent:
        return (f"TripoSR is not on this computer (missing {', '.join(absent)} in {folder}) and CarlEgid never "
                "downloads it: the owner puts the files there (docs/manual/3d-objects.md).")
    return ""


def gpu_busy(services: ModelAccess) -> str:
    """Why the GPU cannot take a reconstruction now ('' when it can): nothing running is ever preempted."""
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if gpu is None:
        return ""
    if gpu.generation_busy:
        return (f"the GPU is busy: {gpu.queued_generations} generation(s) running or waiting. Ask again when they "
                "have finished.")
    if gpu.background_holders:
        return (f"the GPU is held by a background job ({', '.join(gpu.background_holders)}): it is not paused for a "
                "reconstruction. Ask again when it has finished.")
    return ""


def photo_path(raw: str, context: ToolContext) -> Path:
    """The photo named by the call: an image inside the chat's folder or the open project (else PhotoMeshRefused)."""
    path = resolve_target(raw, context.code_root) if raw else None
    if path is None or not path.is_file():
        raise PhotoMeshRefused(f"photograph not found: {raw or '(none given)'}")
    if path.suffix.lower() not in PHOTO_SUFFIXES:
        raise PhotoMeshRefused(f"{path.name} is not a photograph ({', '.join(PHOTO_SUFFIXES)})")
    roots = [Path(os.path.realpath(root)) for root in (context.workspace, context.code_root) if root]
    real = Path(os.path.realpath(path))
    if not any(real == root or root in real.parents for root in roots):
        raise PhotoMeshRefused(f"{path.name} is outside this chat's folder: attach the photograph to the chat first")
    return real


def helper_command(python: Path, photo: Path, target: Path, folder: Path, resolution: int) -> list[str]:
    """Real paths: the sandbox binds the targets of symbolic links (the models folder is one)."""
    return [str(python), str(HELPER), os.path.realpath(photo), os.path.realpath(target), os.path.realpath(folder),
            str(int(resolution)), "cuda"]


def readable_paths(python: Path, folder: Path, photo: Path) -> list[Path]:
    found = [photo, python.parent.parent, Path(os.path.realpath(python)).parent.parent, Path(os.path.realpath(folder))]
    return list(dict.fromkeys(found))


def parse_result(stdout: str) -> dict:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith(RESULT_PREFIX):
            try:
                found = json.loads(line[len(RESULT_PREFIX):])
            except ValueError:
                return {}
            return found if isinstance(found, dict) else {}
    return {}


def _runner(context: ToolContext, readable: list[Path], writable: Path, timeout: float):
    """The helper's program in the task sandbox, network off, the GPU visible (replaced by the tests)."""
    from engine.core.platform import processes
    from engine.sandbox.core import PURPOSE_SCRIPT, sandbox_prefix_for

    prefix = sandbox_prefix_for(context, purpose=PURPOSE_SCRIPT, extra_writable=[writable], network=False,
                                readable=readable, gpu=True)

    def run(command: list[str]) -> subprocess.CompletedProcess:
        return processes.run([*(prefix or []), *command], capture_output=True, text=True, timeout=timeout,
                             check=False)
    return run


async def _free_vram() -> str:
    from engine.llm.residency.gpu_memory import query_gpu_memory

    memory = await query_gpu_memory()
    if not memory.available:
        return "no NVIDIA GPU answers here (TripoSR runs on the GPU only)"
    if memory.free_mb < MIN_FREE_MB:
        return (f"the GPU is busy: only {int(memory.free_mb)} MiB free after freeing the language models (TripoSR "
                f"needs about {MIN_FREE_MB} MiB); another program holds the rest. Ask again later.")
    return ""


async def photo_to_mesh(context: ToolContext, arguments: dict) -> ToolResult:
    """create_3d_model with a photo (module docstring): checks, then reconstruct_from_photo with the TripoSR builder."""
    from engine.tools.media.photo3d import reconstruct_from_photo

    model3d = _settings(context)
    if not getattr(model3d, "photo_to_3d", False):
        return ToolResult.failure(OFF)
    services: ModelAccess = context.services
    paths = getattr(services.settings, "paths", None)
    try:
        photo = photo_path(str(arguments.get("photo") or "").strip(), context)
        missing = problem(model3d, paths) or gpu_busy(services)
        if missing:
            raise PhotoMeshRefused(missing)
    except PhotoMeshRefused as exc:
        return ToolResult.failure(f"No 3D model from the photograph: {exc}")
    found: dict = {}

    async def build(source: Path, outputs: Path) -> list[Path]:
        return await _build(context, model3d, paths, source, outputs, str(arguments.get("filename") or ""), found)

    result = await reconstruct_from_photo(context, photo, build, str(arguments.get("filename") or ""))
    if found and result.ok:
        result.output += "\n" + _measures(found)
        result.structured = {**(result.structured or {}), "triposr": found}
    return result


async def _build(context: ToolContext, model3d, paths, photo: Path, outputs: Path, filename: str,
                 found: dict) -> list[Path]:
    from engine.core.platform.processes import ProcessScope
    from engine.formats.mesh3d.preview import render_file
    from engine.security.guards.user_files import free_stem
    from engine.tools.media.generation import exclusive_gpu
    from engine.tools.media.model3d import _preview_size, _stem

    stem = free_stem(outputs, _stem(filename or f"{photo.stem}_3d"), [".glb", "_preview.png"])
    target, folder, python = outputs / f"{stem}.glb", model_folder(model3d, paths), photo_python(model3d)
    run = _runner(context, readable_paths(python, folder, photo), outputs, float(model3d.photo_timeout_s or 600))
    started = time.monotonic()
    async with exclusive_gpu(context, free_llm=True):
        short = await _free_vram()
        if short:
            raise PhotoMeshRefused(short)
        await context.status(msg("Reconstructing a 3D model from the photograph {photo}", photo=photo.name))
        with ProcessScope():                      # stopped: the program ends before the GPU is given back
            done = await asyncio.to_thread(run, helper_command(python, photo, target, folder,
                                                               int(model3d.photo_resolution or 256)))
    result = parse_result(done.stdout)
    if done.returncode != 0 or not result.get("ok") or not target.is_file():
        target.unlink(missing_ok=True)
        reason = result.get("error") or (done.stderr or done.stdout or "").strip()[-600:] or f"exit {done.returncode}"
        raise PhotoMeshRefused(f"TripoSR failed: {reason}")
    found.update(result, wall_seconds=round(time.monotonic() - started, 1))
    preview = await asyncio.to_thread(render_file, target, outputs / f"{stem}_preview.png", *_preview_size(model3d))
    return [target, preview]


def _measures(found: dict) -> str:
    peak = found.get("peak_vram_mb") or {}
    lines = [f"TripoSR: {found.get('vertices')} vertices, {found.get('triangles')} triangles (vertex colours, no "
             f"texture), {found.get('wall_seconds')} s, peak GPU memory {peak.get('reserved', '?')} MiB."]
    if found.get("background") == "not plain":
        lines.append(NOT_PLAIN)
    return "\n".join(lines)
