"""
The machine-readable "AI-generated" mark on an artifact's exported media (LC-1, engine/storage/ai_mark.py; docs/
ARTIFACTS.md §5 "Exports"): a picture (png: an SVG, an infographic) or a video (mp4: a page's, an SVG's or an
infographic's animation) made from an artifact the model wrote carries the same mark as every medium CarlEgid
generates, and so does each picture inside an exported .zip (the slides' png export). Metadata only: the pixels stay
the same bytes.

  marked_export(found, settings, owner)   the export answer of ArtifactService.export with its media marked when
                                          ai_mark.wanted(settings, owner): always for anybody but the owner, for the
                                          owner unless he turned media.ai_mark off. "ai_mark": true says it was.
A file the mark cannot be written into is exported as it is (ai_mark never raises), like every generated medium.
"""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import PurePosixPath
from typing import Any

from engine.storage import ai_mark

MAX_ZIP_BYTES = 512 * 1024 * 1024      # a zip larger than this when unpacked is exported as it is


def _suffix(name: str) -> str:
    return PurePosixPath(str(name or "")).suffix.lower()


def _zip_marked(data: bytes) -> bytes:
    """The zip with each picture / audio / video member marked (the others copied as they are)."""
    source = zipfile.ZipFile(io.BytesIO(data))
    if sum(member.file_size for member in source.infolist()) > MAX_ZIP_BYTES:
        return data
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for member in source.infolist():
            content = source.read(member)
            if _suffix(member.filename) in ai_mark.SUFFIXES:
                content = ai_mark.mark_bytes(content, _suffix(member.filename))
            target.writestr(member, content)
    return out.getvalue()


def marked_export(found: dict[str, Any], settings: Any, owner: bool) -> dict[str, Any]:
    suffix = _suffix(found.get("filename", ""))
    if not found.get("ok") or not found.get("base64") or suffix not in ai_mark.SUFFIXES | {".zip"}:
        return found
    if not ai_mark.wanted(settings, owner):
        return {**found, "ai_mark": False}
    data = base64.b64decode(found["base64"])
    try:
        data = _zip_marked(data) if suffix == ".zip" else ai_mark.mark_bytes(data, suffix)
    except (zipfile.BadZipFile, OSError, ValueError):
        return found
    return {**found, "base64": base64.b64encode(data).decode("ascii"), "ai_mark": True}
