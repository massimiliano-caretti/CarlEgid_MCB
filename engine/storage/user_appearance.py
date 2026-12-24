"""
Each user's look of the interface (UNS-20): theme, contrast, accent colour, font, reading text size, motion, wallpaper
and its strength, and whether the short appearance step of the first start was seen. The interface keeps the same
choices in the browser for the first paint (interface/js/state/appearance.js); this copy follows the user to every
browser and device (interface/js/components/appearance_sync.js).

    data/appearance/<user>.json              {appearance, updated_at, welcomed}
    <home>/media/appearance/<user>.<ext>     the user's own wallpaper (PNG, JPEG, WebP or GIF, checked by its bytes),
                                             in the media folder of his reference person, else CarlEgid's
                                             (engine/storage/media_places.py); one saved before stays in
                                             data/appearance/pictures/ (read there) until the media migration

  CHOICES                       every setting and its allowed values (the interface's CHOICES, kept equal by a test)
  clean(raw)                    only the known settings with allowed values (anything else is dropped)
  load(settings, user_id)       the saved record, None when nothing was ever saved (or the file is unreadable)
  save(settings, user_id, ...)  writes the record (atomically) and returns it
  picture(settings, user_id)    (path, media type) of the user's picture, None without one
  save_picture / remove_picture a new picture (the one before goes to the Trash) / the picture to the Trash

A replaced or removed picture is moved to CarlEgid's Trash (engine/storage/trash.py), never deleted.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write
from engine.core.ids import utc_now_iso

logger = logging.getLogger(__name__)

FOLDER = "appearance"
PICTURES = "pictures"
MAX_PICTURE_BYTES = 8 * 1024 * 1024          # the interface sends it already scaled down (at most 2560 px)
CHOICES: dict[str, tuple[str, ...]] = {
    "theme": ("system", "light", "dark"),
    "contrast": ("system", "standard", "more"),
    "accent": ("terracotta", "ocean", "forest", "violet", "rose", "amber", "graphite"),
    "font": ("system", "classic", "humanist", "book", "rounded", "legible", "dyslexic", "typewriter"),
    "textSize": ("small", "normal", "large", "larger", "largest"),
    "motion": ("system", "reduce"),
    "wallpaper": ("none", "dawn", "aurora", "dunes", "blueprint", "dots", "waves", "grain", "earth", "picture"),
    "wallpaperStrength": ("faint", "soft", "vivid"),
    "earthTime": ("real", "day", "night"),       # the Earth wallpaper: the ISS now, or its next day / night stretch
    "frame": ("none", "porthole"),               # plain (the default since 2026-12-23), or framed as the station window
    "statusWords": ("playful", "plain"),         # the live activity line: a playful word while thinking, or "Thinking..."
}
PICTURE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}


def _user_file_name(user_id: str | None) -> str:
    return re.sub(r"[^\w-]", "_", user_id or "guest")[:80] or "guest"


def folder(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / FOLDER


def record_file(settings: Any, user_id: str | None) -> Path:
    return folder(settings) / f"{_user_file_name(user_id)}.json"


def clean(raw: Any) -> dict[str, str]:
    """The known settings whose value is allowed; anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    return {key: raw[key] for key, allowed in CHOICES.items() if isinstance(raw.get(key), str) and raw[key] in allowed}


def load(settings: Any, user_id: str | None) -> dict | None:
    path = record_file(settings, user_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Saved appearance not read (%s): %s", path, exc)
        return None
    if not isinstance(data, dict):
        return None
    return {"appearance": clean(data.get("appearance")), "updated_at": str(data.get("updated_at") or "") or None,
            "welcomed": data.get("welcomed") is True}


def save(settings: Any, user_id: str | None, appearance: dict | None = None, welcomed: bool | None = None) -> dict:
    """Saves the choices (None keeps the saved ones) and the welcome flag (None keeps it)."""
    before = load(settings, user_id) or {"appearance": {}, "welcomed": False}
    record = {"appearance": clean(appearance) if appearance is not None else before["appearance"],
              "updated_at": utc_now_iso(), "welcomed": before["welcomed"] if welcomed is None else bool(welcomed)}
    path = record_file(settings, user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(record, ensure_ascii=False, indent=1))
    return record


# --------------------------------------------------------------------------- #
# The user's own wallpaper
# --------------------------------------------------------------------------- #

def picture_kind(data: bytes) -> str | None:
    """The picture type read from its first bytes (the name and the declared type are not trusted)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def _picture_dir(settings: Any, user_id: str | None) -> Path:
    """Where a new picture of the user goes."""
    from engine.storage import media_places

    return media_places.new(media_places.APPEARANCE, folder(settings) / PICTURES, home=media_places.user_home(user_id))


def _pictures(settings: Any, user_id: str | None) -> list[Path]:
    from engine.storage import media_places

    name = _user_file_name(user_id)
    return [base / f"{name}.{kind}" for base in media_places.every(media_places.APPEARANCE, folder(settings) / PICTURES)
            for kind in PICTURE_TYPES if (base / f"{name}.{kind}").is_file()]


def picture(settings: Any, user_id: str | None) -> tuple[Path, str] | None:
    found = _pictures(settings, user_id)
    return (found[0], PICTURE_TYPES[found[0].suffix[1:]]) if found else None


def picture_version(settings: Any, user_id: str | None) -> str | None:
    """Changes with every new picture (the interface's cache key)."""
    found = picture(settings, user_id)
    if not found:
        return None
    stat = found[0].stat()
    return f"{stat.st_mtime_ns:x}-{stat.st_size:x}"


def _to_trash(settings: Any, path: Path, reason: str) -> None:
    from types import SimpleNamespace

    from engine.storage.trash import Trash

    if Trash.for_services(SimpleNamespace(settings=settings)).keep(path, reason=reason, source="appearance") is None:
        raise OSError("the previous picture could not be kept in the Trash")


def save_picture(settings: Any, user_id: str | None, data: bytes) -> str:
    """Saves the user's picture (the one before goes to the Trash); ValueError when it is not a picture or too big."""
    if len(data) > MAX_PICTURE_BYTES:
        raise ValueError("too large")
    kind = picture_kind(data)
    if kind is None:
        raise ValueError("not a picture")
    for old in _pictures(settings, user_id):
        _to_trash(settings, old, "wallpaper replaced")
    target = _picture_dir(settings, user_id) / f"{_user_file_name(user_id)}.{kind}"
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, data)
    return kind


def remove_picture(settings: Any, user_id: str | None) -> bool:
    """Moves the user's picture to the Trash; False when there was none."""
    found = _pictures(settings, user_id)
    for old in found:
        _to_trash(settings, old, "wallpaper removed")
    return bool(found)
