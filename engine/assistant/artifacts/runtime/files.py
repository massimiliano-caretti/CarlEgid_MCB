"""
Files in and out of a page (the `files` capability).

  add        a viewer adds a file (an image, a video, a PDF, a font, a text / CSV / JSON file): checked here (type
             allowlist, the bytes agree with an image's or a PDF's declared type, size), then kept in the artifact's
             asset store by the artifacts core (access.core(...).add_asset). Never an HTML page, a script or an SVG:
             a file a viewer adds must not run in the owner's page.
  download   the page hands the viewer a file to save: the sandboxed frame cannot save files, so the interface
             saves it (artifact_bridge.js) after this check: the name made safe (no folder, no control characters),
             the size limited, and a type that a browser would run (HTML, SVG, scripts, XML) saved as plain bytes.
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.runtime import FILES
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, core, require
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_BINARY_BYTES = 15 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 16 * 1024 * 1024
MAX_NAME_CHARS = 120
DEFAULT_NAME = "file"
TEXT_TYPES = frozenset({"text/plain", "text/csv", "application/json"})
BINARY_TYPES = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/avif",
    "video/mp4", "video/webm", "audio/mpeg", "audio/ogg", "audio/wav", "audio/webm",
    "application/pdf", "font/woff", "font/woff2", "font/ttf", "font/otf",
})
# The first bytes the declared type must start with (the types a browser sniffs most)
SIGNATURES = {
    "image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",), "image/gif": (b"GIF87a", b"GIF89a"),
    "application/pdf": (b"%PDF-",),
}
RUNNABLE_TYPES = frozenset({"text/html", "application/xhtml+xml", "image/svg+xml", "text/javascript",
                            "application/javascript", "application/ecmascript", "text/xml", "application/xml"})
INERT_TYPE = "application/octet-stream"
UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]+")
MEDIA_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}$")


def safe_name(name: Any) -> str:
    """A file name with no folder part, no control or reserved character, no leading dot, at most MAX_NAME_CHARS."""
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = UNSAFE_NAME.sub("_", text).strip().lstrip(".").strip()
    if len(text) > MAX_NAME_CHARS:
        stem, dot, suffix = text.rpartition(".")
        text = (stem[:MAX_NAME_CHARS - len(suffix) - 1] + dot + suffix) if dot and len(suffix) <= 10 \
            else text[:MAX_NAME_CHARS]
    return text or DEFAULT_NAME


def media_type(value: Any) -> str:
    """The bare media type ("text/csv; charset=utf-8" -> "text/csv"), "" when it is not one."""
    text = str(value or "").split(";", 1)[0].strip().lower()
    return text if MEDIA_TYPE.match(text) else ""


def check_upload(name: Any, content_type: Any, data: bytes) -> tuple[str, str]:
    """(safe name, media type) of a file a viewer adds, else RuntimeRefused (type, signature, size)."""
    kind = media_type(content_type)
    if kind not in TEXT_TYPES and kind not in BINARY_TYPES:
        raise RuntimeRefused(415, msg("This kind of file cannot be added to an artifact"))
    limit = MAX_TEXT_BYTES if kind in TEXT_TYPES else MAX_BINARY_BYTES
    if len(data) > limit:
        raise RuntimeRefused(413, msg("File too large"))
    if not data:
        raise RuntimeRefused(400, msg("The file is empty"))
    signatures = SIGNATURES.get(kind)
    if signatures and not data.startswith(signatures):
        raise RuntimeRefused(415, msg("The file's content is not what its type says"))
    if kind in TEXT_TYPES:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RuntimeRefused(415, msg("A text file must be UTF-8")) from exc
    return safe_name(name), kind


def add_file(services: ConversationStorage, opened: Opened, name: Any, content_type: Any, data: bytes) -> dict:
    """The viewer's file, checked and kept in the artifact's asset store: {name, type, size, url?, id?}."""
    require(opened, FILES)
    clean, kind = check_upload(name, content_type, data)
    stored = core(services).add_asset(opened.artifact, name=clean, data=data, content_type=kind,
                                      added_by=opened.viewer.author)
    result = {"name": clean, "type": kind, "size": len(data)}
    if isinstance(stored, dict):
        result.update({key: stored[key] for key in ("id", "url", "path") if key in stored})
    return result


def check_download(opened: Opened, name: Any, content_type: Any, size: Any) -> dict:
    """What the interface may save for the page: {name, type, size} (a runnable type saved as plain bytes)."""
    require(opened, FILES)
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise RuntimeRefused(400, msg("The size of the file is missing"))
    if size > MAX_DOWNLOAD_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    kind = media_type(content_type) or INERT_TYPE
    return {"name": safe_name(name), "type": INERT_TYPE if kind in RUNNABLE_TYPES else kind, "size": size}
