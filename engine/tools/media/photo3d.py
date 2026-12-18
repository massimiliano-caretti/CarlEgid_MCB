"""
The one entry point of every photo-to-3D route (TODO_LIST OBJ-4 / OBJ-5; OBJ-3, TripoSR, will be its first builder):

    result = await reconstruct_from_photo(context, photo, build, title)

  1. the likeness guard (engine/security/guards/likeness_guard.py): a face found, or a photo that cannot be checked,
     is refused unless the person at the window confirms THIS request (asked every time, nothing remembered);
  2. build(photo, outputs) -> the files it wrote (a GLB / glTF mesh, a PNG preview...): called only once admitted;
  3. every file marked as AI-generated with the route "photo" (engine/storage/ai_mark_3d.py), ALWAYS: also for the
     owner with media.ai_mark off (the owner's decision of 2026-12-18, a compulsory mark). A file the mark cannot be
     written into (an OBJ, an STL...) or a mark that fails makes the whole result a failure: nothing unmarked is
     delivered;
  4. the result carries the guard's line and the strongest notice (engine/formats/mesh3d/route_notice.py), and the
     3D card carries route "photo", so the interface shows the same notice on the card and in the viewer.

No other module writes the "photo" route (tests/unit/tools/media/test_photo3d.py checks it): a new photograph route
calls this function and never the mark or the builder on its own.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.tools.framework.base import ToolResult

ROUTE = "photo"
Builder = Callable[[Path, Path], Awaitable[list[Path]]]


def _mark_all(files: list[Path]) -> list[str]:
    """Every file marked with the route "photo" (blocking); the names of those that could not be marked."""
    from engine.storage import ai_mark

    return [path.name for path in files if not ai_mark.mark(path, ROUTE)]


async def reconstruct_from_photo(context: Any, photo: Path | str, build: Builder, title: str = "") -> ToolResult:
    """Guard, build, mark, notice (module docstring)."""
    from engine.formats.mesh3d.route_notice import notice
    from engine.security.guards.likeness_guard import admit_photo
    from engine.tools.media.model3d import model3d_settings, viewer_card, with_viewer

    photo = Path(photo)
    admission = await admit_photo(context, photo)
    if not admission.allowed:
        return ToolResult(admission.text, structured={"refused": True, "likeness": admission.check.status,
                                                      "faces": admission.check.faces})
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    try:
        files = [Path(path) for path in await build(photo, outputs)]
    except Exception as exc:
        return ToolResult.failure(f"3D reconstruction from {photo.name} failed: {type(exc).__name__}: {exc}")
    files = [path for path in files if path.is_file()]
    if not files:
        return ToolResult.failure(f"3D reconstruction from {photo.name} wrote no file.")
    unmarked = await asyncio.to_thread(_mark_all, files)
    if unmarked:
        return ToolResult.failure(
            f"3D reconstruction from {photo.name} NOT delivered: the AI-generated mark could not be written into "
            f"{', '.join(unmarked)} (the photo route delivers only files that carry it: GLB / glTF meshes, PNG / JPEG "
            "previews).")
    preview = next((path for path in files if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")), None)
    lines = [f"3D model reconstructed from the photograph {photo.name}:", *(f"- {path}" for path in files),
             admission.text, notice(ROUTE)]
    card = viewer_card(context, files, title or f"{photo.stem} (3D from a photograph)", preview, route=ROUTE)
    result = ToolResult("\n".join(lines), files=files,
                        structured={"route": ROUTE, "confirmed": admission.confirmed, "likeness": admission.check.status,
                                    "files": [str(path) for path in files]})
    return with_viewer(result, card, model3d_settings(context))
