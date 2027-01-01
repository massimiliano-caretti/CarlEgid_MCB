"""
What the session containers tell: the model (once per chat, why a command did not run in the container), Settings >
Programming (GET /api/system/session-container: the setting, the runtime, each project's image and its state) and the
live monitor (the machine group's line of the running containers).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.sandbox.session import binding as _binding
from engine.sandbox.session import manager as _manager

MAX_PROJECTS = 12
# Reasons the model is told about (once per chat): they say how the person gets the container
TOLD = {
    _manager.IMAGE_MISSING: ("the project's container image {image} is not on this computer ({size}). CarlEgid never "
                             "downloads images: the user can get it once with `{detail}`"),
    _manager.BUILD_NEEDED: ("the project's devcontainer builds its image from a Dockerfile, which CarlEgid never does: "
                            "the user can build it once with `{detail}`"),
    _manager.NO_RUNTIME: "neither Podman nor Docker is installed (Podman is preferred: rootless)",
    _manager.DECLARATION_ERROR: "the project's container declaration cannot be used: {detail}",
    _manager.START_FAILED: "the session container did not start: {detail}",
    _manager.SETUP_FAILED: "the setup of the session container failed: {detail}",
    _binding.NO_BASH: "the image {image} has no bash, which the persistent terminal needs",
}


def size_text(image: str) -> str:
    from engine.sandbox.core.container import image_size_mb

    size = image_size_mb(image)
    return f"about {size} MB to download" if size else "its size is not known in advance"


def session_note(plan: Any) -> str:
    """Once per chat and reason: why this command ran in bubblewrap instead of the session container ("" = nothing)."""
    binding = getattr(plan, "session", None)
    if binding is None or binding.active or binding.reason not in TOLD:
        return ""
    told = (binding.chat, binding.reason)
    if told in _manager.MANAGER.told:
        return ""
    _manager.MANAGER.told.add(told)
    text = TOLD[binding.reason].format(image=binding.image, size=size_text(binding.image), detail=binding.detail)
    return f"[sandbox: this command ran in bubblewrap, not in the session container: {text}]"


# --------------------------------------------------------------------------- #
# Settings > Programming
# --------------------------------------------------------------------------- #

def _runtime(agent: Any) -> dict[str, Any]:
    from engine.sandbox.core.container import engine_for, engine_rootless

    engine = engine_for(agent)
    if not engine:
        return {"name": "", "path": "", "rootless": None}
    return {"name": Path(engine).name, "path": engine, "rootless": engine_rootless(engine)}


def project_row(root: str, agent: Any, engine: str) -> dict[str, Any]:
    """One project: the image it declares, where from, and whether it is on this computer."""
    from engine.sandbox.core.container import image_of, image_size_mb
    from engine.sandbox.session.declared import declaration

    declared = declaration(Path(root), image_of(agent), list, Path(engine).name if engine else "podman")
    present = bool(engine) and not declared.error and _manager.MANAGER.image_present(engine, declared.image)
    get = "" if present or declared.error or not engine else \
        declared.build or (f"{Path(engine).name} pull {declared.image}" if declared.image else "")
    return {"name": Path(root).name, "path": root, **declared.public(), "present": present,
            "size_mb": image_size_mb(declared.image), "get": get}


def status(settings: Any, roots: list[str]) -> dict[str, Any]:
    """GET /api/system/session-container (owner only): read only, nothing is started or pulled."""
    agent, sandbox = settings.agent, getattr(settings, "sandbox", None)
    runtime = _runtime(agent)
    from engine.sandbox.core.container import image_of

    projects = [project_row(root, agent, runtime["path"]) for root in roots[:MAX_PROJECTS] if os.path.isdir(root)]
    return {"on": _binding.enabled(settings), "idle_s": int(getattr(sandbox, "container_idle_s", 900) or 0),
            "setup_timeout_s": int(getattr(sandbox, "container_setup_timeout_s", 600) or 0),
            "runtime": runtime, "default_image": image_of(agent), "projects": projects,
            "running": _manager.MANAGER.snapshot()}


# --------------------------------------------------------------------------- #
# Live monitor
# --------------------------------------------------------------------------- #

def monitor_part(settings: Any) -> dict[str, Any] | None:
    """The machine group's line: the running session containers (None while the feature is off and none runs)."""
    running = _manager.MANAGER.snapshot()
    if not _binding.enabled(settings) and not running:
        return None
    return {"on": _binding.enabled(settings), "count": len(running), "busy": sum(1 for item in running if item["busy"]),
            "containers": running}


__all__ = ["monitor_part", "project_row", "session_note", "status"]
