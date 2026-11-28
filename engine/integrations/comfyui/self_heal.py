"""
Self-repair of the ComfyUI CarlEgid started, when a model folder disappears under it.

ComfyUI caches the folders it scans for models (model_roots.py) with their modification times and checks them at
every prompt's validation: once a cached folder is deleted, os.path.getmtime raises FileNotFoundError and every prompt
with a loader node (UNETLoader, UnetLoaderGGUF, VAELoader...) is refused with prompt_outputs_failed_validation until
ComfyUI restarts (live 2026-11-25: image generation down for 25 minutes). Two repairs:

  queue_with_recovery()  the generation's POST /prompt (generation.py, called inside GpuCoordinator.exclusive: the chat
                         requests in progress have finished and new ones wait, like for any generation). Such a refusal
                         restarts a ComfyUI CarlEgid started, once (at most one restart a minute), waits until it
                         answers and submits the same prompt once more. A ComfyUI someone else started is never
                         touched; when the repair is not possible or the retry is refused too, the first refusal is
                         returned with a short explanation, also told on the status line.
  before_trash()         a Trash hook (storage/trash.py, registered by the container): a path CarlEgid moves to the
                         Trash that is, holds or lies in one of ComfyUI's model folders stops CarlEgid's own ComfyUI
                         first (after the generation in progress, when one runs); the next generation starts it again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.integrations.comfyui.comfyui_client import ComfyUIError, WorkflowRejected
from engine.integrations.comfyui.model_roots import model_roots, touches_models

if TYPE_CHECKING:
    from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)

RESTART_EVERY_S = 60.0          # at most one repair restart a minute: never a loop
STOP_WAIT_S = 30.0              # a repair restart waits this long for the old ComfyUI to exit
TRASH_STOP_WAIT_S = 5.0         # the Trash hook may run on the event loop: a short wait (then killed)
FAILED_VALIDATION = "prompt_outputs_failed_validation"
MISSING_FILE = re.compile(r"FileNotFoundError|No such file or directory|\[Errno 2\]")
MODELS_PATH = re.compile(r"models(?:[/\\'\"]|$)", re.IGNORECASE)

Status = Callable[[str], Awaitable[Any]]


@dataclass
class _State:
    last_restart: float = float("-inf")
    stopped: bool = False          # stopped by the Trash hook: started again before the next prompt
    stale: bool = False            # a model folder went while a generation ran: restarted before the next prompt


_STATES: "weakref.WeakKeyDictionary[Any, _State]" = weakref.WeakKeyDictionary()


def _state(manager: Any, create: bool = True) -> _State | None:
    try:
        state = _STATES.get(manager)
        if state is None and create:
            state = _STATES[manager] = _State()
        return state
    except TypeError:               # a stand-in that cannot be weakly referenced: no repair state
        return None


def _started_here(manager: Any) -> bool:
    started = getattr(manager, "started_here", None)
    return bool(started()) if callable(started) else False


# --------------------------------------------------------------------------- #
# The refusal
# --------------------------------------------------------------------------- #

def stale_model_folders(answer: str) -> bool:
    """ComfyUI's refusal says a model folder it cached is gone (a FileNotFoundError while validating a loader)."""
    try:
        data = json.loads(answer)
    except (TypeError, ValueError):
        return False
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict) or error.get("type") != FAILED_VALIDATION:
        return False
    nodes = data.get("node_errors") if isinstance(data.get("node_errors"), dict) else {}
    for node in nodes.values():
        node = node if isinstance(node, dict) else {}
        loader = "Loader" in str(node.get("class_type") or "")
        for item in [entry for entry in node.get("errors") or [] if isinstance(entry, dict)]:
            extra = item.get("extra_info") if isinstance(item.get("extra_info"), dict) else {}
            text = " ".join(str(part) for part in (extra.get("exception_type"), extra.get("exception_message"),
                                                    item.get("details")) if part)
            if MISSING_FILE.search(text) and (loader or MODELS_PATH.search(text)):
                return True
    details = str(error.get("details") or "")
    return bool(MISSING_FILE.search(details) and MODELS_PATH.search(details))


# --------------------------------------------------------------------------- #
# Restarting
# --------------------------------------------------------------------------- #

async def _restart(manager: Any, status: Status) -> None:
    await asyncio.to_thread(manager.stop_and_wait, STOP_WAIT_S)
    await manager.ensure_running(on_status=status)


async def _repair(manager: Any, status: Status) -> str:
    """Restarts CarlEgid's own ComfyUI for a stale model folder; "" when done, else why not (for the user)."""
    if manager is None or not _started_here(manager):
        logger.warning("ComfyUI refused a prompt over a deleted model folder; it was not started by CarlEgid, so it "
                       "is not restarted")
        return msg("ComfyUI still lists a model folder that no longer exists. CarlEgid did not start this ComfyUI, "
                   "so it does not restart it: restart ComfyUI to make it read its model folders again.")
    state = _state(manager)
    now = time.monotonic()
    if state is not None and now - state.last_restart < RESTART_EVERY_S:
        logger.warning("ComfyUI refused a prompt over a deleted model folder again within %.0f s of a restart: not "
                       "restarted again", RESTART_EVERY_S)
        return msg("ComfyUI was restarted less than a minute ago and still lists a missing model folder: check "
                   "ComfyUI's model folders (extra_model_paths.yaml).")
    if state is not None:
        state.last_restart = now
    logger.warning("ComfyUI refused a prompt over a deleted model folder (its folder cache is stale): restarting the "
                   "ComfyUI CarlEgid started, once, and submitting the prompt again")
    await status(msg("A model folder of ComfyUI was deleted: restarting ComfyUI and trying again"))
    try:
        await _restart(manager, status)
    except (RuntimeError, OSError) as exc:
        logger.warning("ComfyUI restart after a deleted model folder failed: %s", exc)
        return msg("ComfyUI could not be restarted after a model folder was deleted: {reason}", reason=str(exc)[:200])
    return ""


async def _before_prompt(manager: Any, status: Status) -> None:
    """A ComfyUI the Trash hook stopped starts again; one that outlived a model folder's removal restarts."""
    state = _state(manager, create=False) if manager is not None else None
    if state is None or not (state.stopped or state.stale):
        return
    stale, state.stopped, state.stale = state.stale, False, False
    if stale and _started_here(manager):
        logger.warning("A model folder of ComfyUI went to the Trash during a generation: restarting CarlEgid's ComfyUI")
        state.last_restart = time.monotonic()
        await status(msg("A model folder of ComfyUI was moved to the Trash: restarting ComfyUI"))
        await _restart(manager, status)
    else:
        await manager.ensure_running(on_status=status)


async def queue_with_recovery(services: "MediaBackends", workflow: dict[str, Any], status: Status) -> str:
    """
    POST /prompt of a generation (the caller holds GpuCoordinator.exclusive). A refusal over a deleted model folder
    restarts CarlEgid's own ComfyUI once and resubmits the prompt once; every other refusal is raised as it was.
    """
    comfy, manager = services.comfy, getattr(services, "comfy_server", None)
    await _before_prompt(manager, status)
    try:
        return await comfy.queue_workflow(workflow)
    except WorkflowRejected as first:
        if not stale_model_folders(first.answer):
            raise
        reason = await _repair(manager, status)
        if reason:
            await status(reason)
            raise ComfyUIError(f"{first} {reason}") from first
        try:
            return await comfy.queue_workflow(workflow)
        except ComfyUIError as second:
            logger.warning("ComfyUI still refuses the prompt after the restart: %s", str(second)[:300])
            reason = msg("ComfyUI was restarted, but it still refuses the prompt: a model folder it needs is missing. "
                         "Check ComfyUI's model folders (extra_model_paths.yaml).")
            await status(reason)
            raise ComfyUIError(f"{first} {reason}") from second


# --------------------------------------------------------------------------- #
# Model folders leaving through the Trash
# --------------------------------------------------------------------------- #

def release_model_path(services: "MediaBackends", path: Path | str) -> bool:
    """
    Before CarlEgid removes `path`: when it touches one of ComfyUI's model folders, CarlEgid's own ComfyUI is stopped
    now (or restarted after the generation in progress); it starts again on next use. True when it was handled.
    Never stops a ComfyUI CarlEgid did not start. Thread-safe (the Trash runs in worker threads too).
    """
    manager = getattr(services, "comfy_server", None)
    settings = getattr(getattr(services, "settings", None), "comfyui", None)
    if manager is None or settings is None or not _started_here(manager):
        return False
    if not touches_models(path, model_roots(settings)):
        return False
    state = _state(manager)
    if state is None:
        return False
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if getattr(gpu, "generation_busy", False):
        state.stale = True
        logger.warning("%s touches ComfyUI's model folders: CarlEgid's ComfyUI restarts after the generation in "
                       "progress", path)
        return True
    logger.warning("%s touches ComfyUI's model folders: stopping CarlEgid's ComfyUI (it starts again on next use)",
                   path)
    state.stopped = True
    manager.stop_and_wait(TRASH_STOP_WAIT_S)
    return True


def before_trash(services: "MediaBackends", path: Path) -> None:
    """The Trash hook (engine/storage/trash.py add_keep_hook): release_model_path, its answer unused."""
    release_model_path(services, path)
