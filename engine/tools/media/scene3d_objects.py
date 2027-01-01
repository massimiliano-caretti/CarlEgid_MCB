"""
The objects of a 3D scene the library does not know, built from Blender code the chat's model writes (TODO_LIST
OBJ-1, strategy C approved by the owner 2026-12-17; scene3d.object_code, off by default): create_3d_scene composes
the scene first (library, installed and downloaded assets); each name still drawn as a simple shape is then built by
engine/formats/scene3d/object_build.py with the real model, Blender and vision model bound here, and the scene is
composed again with the objects that passed.

    unknown(plan) -> [names]                                 the composer's simple shapes, in order, once each
    await code_objects(context, blender, plan, budget, seed) -> (snippets, notes, names)
    merged(plan_notes, names) -> plan_notes                  the composer's "drawn as a simple shape" dropped for
                                                             the names tried (their own note says what happened)

The code runs only in `blender --background --factory-startup`, in the task sandbox (network off, only the
object's folder writable, never the GPU); the model is asked at temperature 0 with the request's seed, and an object
that passed is kept by request (<data>/scene3d_objects/<key>/): the same request gives the same bytes. At most
MAX_OBJECTS objects per call and at most SHARE of the call's time left, the rest stays for the render.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import MediaBackends, ModelAccess
from engine.tools.framework.base import ToolContext

MAX_OBJECTS = 3
SHARE = 0.4                      # of the call's time left: the code, its checks and previews; the rest renders
OBJECT_TIMEOUT_S = 180.0         # one Blender run of one attempt (the code, the checks, a small CPU preview)


def unknown(plan: dict) -> list[str]:
    """The names the composer drew as a simple shape (no library item, no installed asset), once each."""
    from engine.formats.scene3d.library import normalise

    names, seen = [], set()
    for source in (plan.get("summary") or {}).get("sources") or ():
        name = str(source.get("name") or "").strip()
        if source.get("key") == "primitive" and not source.get("asset") and name and normalise(name) not in seen:
            seen.add(normalise(name))
            names.append(name)
    return names


def merged(plan_notes: list[str], names: list[str]) -> list[str]:
    """The plan's notes without the composer's "not in the object library" line of the names tried."""
    tried = tuple(f"{name!r} is not in the object library" for name in names)
    return [note for note in plan_notes if not note.startswith(tried)]


async def _looker(context: ToolContext):
    """The vision model reading a preview, or None when there is none."""
    media: MediaBackends = context.services
    vision = getattr(media, "vision", None)
    if vision is None:
        return None
    try:
        await vision.model_name()
    except Exception:                                   # no model with vision: the preview is not checked
        return None

    async def look(path: Path, question: str) -> str:
        try:
            return await vision.describe_path(path, question)
        except Exception as exc:                        # unread, not refused: the object is not judged on it
            return f"(not read: {type(exc).__name__})"
    return look


async def code_objects(context: ToolContext, blender: str, plan: dict, budget: Any,
                       seed: int) -> tuple[dict, list[str], list[str]]:
    """The generated objects by normalised name (compose.py's snippets), the notes, the names tried."""
    from engine.formats.scene3d.library import MATERIALS, normalise
    from engine.formats.scene3d.object_build import build_object
    from engine.formats.scene3d.runner import OBJECT_JOB, run_blender

    names = unknown(plan)
    if not names:
        return {}, [], []
    notes = [f"{name!r}: not built from code (at most {MAX_OBJECTS} generated objects per scene): a simple shape "
             f"stands in" for name in names[MAX_OBJECTS:]]
    names = names[:MAX_OBJECTS]
    models: ModelAccess = context.services
    data_dir = Path(getattr(models.settings.paths, "data_dir", context.workspace))
    root, cache = data_dir / "scene3d_objects", data_dir / "scene3d_cache"
    look = await _looker(context)
    deadline = time.monotonic() + max(0.0, float(budget.left())) * SHARE

    async def ask(prompt: str) -> str:
        reply = await models.ollama.chat(context.model_name, [{"role": "user", "content": prompt}], think=False,
                                         options={"temperature": 0, "seed": int(seed)})
        return str(reply.get("content") or "")

    async def run(job: Path, folder: Path):
        return await run_blender(context, blender, job, folder, timeout_s=OBJECT_TIMEOUT_S, gpu=False,
                                 cache_dir=cache, script=OBJECT_JOB)

    snippets: dict = {}
    for name in names:
        await context.status(msg("Writing the Blender code of {name}", name=name))
        try:
            built = await build_object(name, seed, root, ask, run, look, deadline, MATERIALS)
        except Exception as exc:                        # the model or Blender unreachable: a placeholder, said
            notes.append(f"{name!r} is not in the object library and its Blender code could not be made "
                         f"({type(exc).__name__}: {str(exc)[:160]}): drawn as a simple placeholder shape")
            continue
        notes.append(built.note())
        if built.ok:
            snippets[normalise(name)] = {"id": built.key, "size": list(built.size), "path": str(built.path),
                                         "sha256": built.sha256}
    return snippets, notes, names
