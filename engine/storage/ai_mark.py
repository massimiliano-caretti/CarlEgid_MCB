"""
The machine-readable "AI-generated" mark of the media CarlEgid generates (LC-1, the owner's answer of 2026-12-10).

Regulation (EU) 2024/1689 (the AI Act), Art. 50(2), applicable from 2 August 2026: the outputs of an AI system that
generates synthetic audio, image or video content are marked in a machine-readable format and detectable as
artificially generated. CarlEgid writes the mark into each generated file's own metadata: no visible watermark, no
re-encoding, the pixels and the audio frames stay the same bytes.

  mark(path)                  the file marked in place, chosen by its type: PNG, JPEG, WEBP (animated ones too), WAV
                              and MP3 by ai_mark_formats.py, FLAC and MP4 / M4A / M4V / MOV by ai_mark_containers.py
                              (no package needed, the owner's choice of 2026-12-11); OGG / Opus by the Ogg writer
                              the application registers (add_ogg_writer); mutagen, when installed, takes over a
                              layout a byte writer does not handle; the 3D meshes GLB / glTF by ai_mark_3d.py.
                              True when the file carries the mark; idempotent;
                              it never raises: a failure is logged and the generation goes on with the file as it
                              was
  mark_bytes(data, suffix)    the same on bytes in memory (the /v1 answers, the speech routes)
  wanted(settings, owner)     whether a generation is marked: always for anybody but the owner; for the owner unless
                              he turned media.ai_mark off (his personal use, Settings > Generated media)
  owner_of(context)           who asked a tool's generation, decided as the AI notice decides it
                              (engine/security/auth/ai_disclosure.py shown_to): the owner is this computer signed out
                              or an admin account; a network user (a restricted turn, a user account) is not
  mark_for(context, files, route)   a tool's generated files, marked when wanted (in a thread: off the event
                              loop); `route` only reaches a 3D mesh (library | code | photo)
  marked(data, suffix, settings, owner)   bytes marked when wanted

Chatterbox's own watermark (inside its audio, by its model) is untouched: this mark is metadata beside it.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Iterable

from engine.storage import ai_mark_3d as meshes
from engine.storage import ai_mark_containers as containers
from engine.storage import ai_mark_formats as formats
from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, TEXT

logger = logging.getLogger(__name__)

OGG_SUFFIXES = frozenset({".ogg", ".oga", ".opus"})       # the Ogg writer the application registers, or mutagen
SUFFIXES = (frozenset(formats.BY_SUFFIX) | frozenset(containers.BY_SUFFIX) | frozenset(meshes.BY_SUFFIX)
            | OGG_SUFFIXES)
# mutagen (when installed) takes over when one of these is beyond its byte writer
_TAGGED_BY_BYTES = frozenset({".mp3", ".wav"}) | frozenset(containers.BY_SUFFIX) | OGG_SUFFIXES
_REGISTERED: dict[str, Any] = {}             # writers of the higher layers (add_ogg_writer)
MP4_KEY = "----:com.apple.iTunes:DigitalSourceType"
ADMIN = "admin"                        # access_policy.ROLE_ADMIN (storage does not import security: a lower layer)


# ----- who is marked -------------------------------------------------------------------------------------------------

def enabled(settings: Any) -> bool:
    """media.ai_mark (True when the setting is missing: the legal default)."""
    return bool(getattr(getattr(settings, "media", None), "ai_mark", True))


def wanted(settings: Any, owner: bool) -> bool:
    """A network user's generation always; the owner's unless he turned the mark off."""
    return not owner or enabled(settings)


def owner_of(context: Any) -> bool:
    """Whether a tool's generation was asked by the owner: not a restricted (network) turn, and nobody signed in or
    an admin account. Unknown (no user store, an error) counts as not the owner: the file is marked."""
    if context is None or getattr(context, "restricted", True):
        return False
    user_id = getattr(context, "user_id", None)
    if not user_id:
        return True
    try:
        user = getattr(context, "services").users.get(user_id)
    except Exception:
        return False
    return bool(user) and user.get("role") == ADMIN


# ----- files ---------------------------------------------------------------------------------------------------------

def mark(path: Path | str, route: str = "") -> bool:
    """The file marked in place (module docstring); True when it carries the mark. Never raises.

    route: only for a 3D mesh (ai_mark_3d.ROUTES: library | code | photo), recorded beside the mark so a mesh
    rebuilt from a photograph is never taken for one built to the request's own measurements.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        return False
    try:
        writer = _writer(suffix)
        if writer is not None and route and suffix in meshes.BY_SUFFIX:
            writer = _with_route(writer, route)
        if writer is not None:
            try:
                return _rewrite(path, writer)
            except formats.NotSupported:
                if suffix not in _TAGGED_BY_BYTES:
                    raise
        return _mutagen_mark(str(path))
    except Exception as exc:                  # never fails a generation: the file stays as it was
        logger.warning("AI-generated mark not written into %s: %s: %s", path.name, type(exc).__name__, exc)
        return False


def _writer(suffix: str):
    """The byte writer of a file type (looked up at each call: the tables stay patchable), None for mutagen's."""
    return (formats.BY_SUFFIX.get(suffix) or containers.BY_SUFFIX.get(suffix) or meshes.BY_SUFFIX.get(suffix)
            or _REGISTERED.get(suffix))


def add_ogg_writer(edit_fields: Any) -> None:
    """Ogg Vorbis / Opus marked without mutagen: edit_fields(data, change) is engine/formats/audio/ogg.py
    edit_comment_fields (a higher layer: the application registers it at start-up, engine/app/main.py)."""

    def ogg(data: bytes) -> bytes:
        try:
            return edit_fields(data, vorbis_fields)
        except formats.NotSupported:
            raise
        except Exception as exc:                          # its own errors: mutagen may still manage (when installed)
            raise formats.NotSupported(f"{type(exc).__name__}: {exc}") from exc

    for suffix in OGG_SUFFIXES:
        _REGISTERED[suffix] = ogg


def vorbis_fields(fields: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """Vorbis comment fields with the mark (None: already marked); a COMMENT only when the file has none."""
    if any(DIGITAL_SOURCE_TYPE in value for _, value in fields):
        return None
    marked = list(fields) + [("DIGITALSOURCETYPE", DIGITAL_SOURCE_TYPE)]
    if not any(key.upper() in ("COMMENT", "DESCRIPTION") for key, _ in fields):
        marked.append(("COMMENT", TEXT))
    return marked


def _rewrite(path: Path, writer) -> bool:
    """The file through `writer`; a changed one replaces it atomically (a temporary sibling, same permissions)."""
    data = path.read_bytes()
    changed = writer(data)
    if changed == data:
        return True
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.mark")
    try:
        temporary.write_bytes(changed)
        shutil.copymode(path, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def mark_bytes(data: bytes, suffix: str) -> bytes:
    """`data` (a file of type `suffix`, ".png" or "png") with the mark; unchanged when it cannot be marked."""
    suffix = "." + str(suffix or "").lower().lstrip(".")
    if suffix not in SUFFIXES:
        return data
    try:
        writer = _writer(suffix)
        if writer is not None:
            try:
                return writer(data)
            except formats.NotSupported:
                if suffix not in _TAGGED_BY_BYTES:
                    raise
        buffer = io.BytesIO(data)
        return buffer.getvalue() if _mutagen_mark(buffer) else data
    except Exception as exc:
        logger.warning("AI-generated mark not written into a %s answer: %s: %s", suffix, type(exc).__name__, exc)
        return data


def marked(data: bytes, suffix: str, settings: Any, owner: bool) -> bytes:
    """mark_bytes when wanted(settings, owner), else `data` as it is."""
    return mark_bytes(data, suffix) if wanted(settings, owner) else data


def _with_route(writer: Any, route: str) -> Any:
    """A mesh writer that also records which way the mesh was built."""
    if route not in meshes.ROUTES:
        raise ValueError(f"unknown 3D route {route!r}: use one of {meshes.ROUTES}")

    def write(data: bytes) -> bytes:
        return writer(data, route)
    return write


def mark_files(files: Iterable[Path | str], settings: Any, owner: bool, route: str = "") -> None:
    """Every file marked when wanted (blocking: call it in a thread)."""
    if wanted(settings, owner):
        for _ in (mark(path, route) for path in files):   # (a bare mark(...) call reads as an i18n marker)
            pass


async def mark_for(context: Any, files: Iterable[Path | str], route: str = "") -> None:
    """A tool's generated files, marked when its asker wants them marked (off the event loop).

    route: passed on to a 3D mesh only (mark), ignored by every other file type.
    """
    files = [path for path in files if Path(path).suffix.lower() in SUFFIXES]
    if files:
        settings = getattr(getattr(context, "services", None), "settings", None)
        await asyncio.to_thread(mark_files, files, settings, owner_of(context), route)


# ----- mutagen (the layouts beyond the byte writers) -----------------------------------------------------------------

def _mutagen_mark(target: str | io.BytesIO) -> bool:
    """The mark through mutagen's tags (a path, or a BytesIO rewritten in place). NotSupported without mutagen."""
    try:
        import mutagen
    except ImportError:
        raise formats.NotSupported("mutagen is not installed") from None
    if isinstance(target, io.BytesIO):
        target.seek(0)
    media = mutagen.File(target)
    if media is None:
        raise formats.NotSupported("a file mutagen does not know")
    if media.tags is None:
        media.add_tags()
    tags = media.tags
    if hasattr(tags, "getall"):
        done = _id3(tags)
    elif type(tags).__name__ == "MP4Tags":
        done = _mp4(tags)
    elif type(tags).__name__.endswith("VCommentDict") or hasattr(tags, "vendor"):
        done = _vorbis(tags)
    else:
        raise formats.NotSupported(f"tags of type {type(tags).__name__}")
    if not done:                                            # already marked
        return True
    if isinstance(target, io.BytesIO):
        target.seek(0)
        media.save(target)
    else:
        media.save()
    return True


def _id3(tags: Any) -> bool:
    from mutagen.id3 import COMM, TXXX

    if any(DIGITAL_SOURCE_TYPE in frame.text for frame in tags.getall("TXXX:DigitalSourceType")):
        return False
    tags.add(TXXX(encoding=3, desc="DigitalSourceType", text=[DIGITAL_SOURCE_TYPE]))
    description = "AI-generated" if tags.getall("COMM::eng") else ""     # never over somebody's comment
    tags.add(COMM(encoding=3, lang="eng", desc=description, text=[TEXT]))
    return True


def _mp4(tags: Any) -> bool:
    from mutagen.mp4 import MP4FreeForm

    if MP4_KEY in tags:
        return False
    tags[MP4_KEY] = [MP4FreeForm(DIGITAL_SOURCE_TYPE.encode("ascii"))]
    comments = list(tags.get("\xa9cmt", []))
    if TEXT not in comments:
        tags["\xa9cmt"] = comments + [TEXT]
    return True


def _vorbis(tags: Any) -> bool:
    if DIGITAL_SOURCE_TYPE in tags.get("DIGITALSOURCETYPE", []):
        return False
    tags["DIGITALSOURCETYPE"] = [DIGITAL_SOURCE_TYPE]
    comments = list(tags.get("COMMENT", []))
    if TEXT not in comments:
        tags["COMMENT"] = comments + [TEXT]
    return True


__all__ = ["DIGITAL_SOURCE_TYPE", "SUFFIXES", "TEXT", "add_ogg_writer", "enabled", "mark", "mark_bytes", "mark_files",
           "mark_for", "marked", "owner_of", "vorbis_fields", "wanted"]
