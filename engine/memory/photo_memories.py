"""
"Remember where I put this": long-term memories that carry a photo (setting memory.photo_memories, on by default).

With the camera on, every message carries the current frame (engine/storage/camera_frames.py). When the user says
"remember I put the keys here", the remember_where tool takes the frame of that message, asks the vision model ONCE
for a description of where the object is, and saves:
  - a normal long-term memory (type reference, name "where-<object>") with the time, the approximate place and the
    description, so recall and the memory index work as for any other memory;
  - the full frame + a small JSON record in <home>/media/memory_photos/<user id | guest>/<memory id>.jpg/.json, the
    media folder of their account (a frame of their own camera; engine/storage/media_places.py); a photo
    saved before stays in <data_dir>/memory_photos/ (read there) until the media migration moves it.
Nothing is recorded continuously: one frame per explicit request. recall_where shows the photo again (a card), and
the memory panel shows it next to the memory. The photo belongs to the memory's owner only (the photo route checks
it), and only the user deletes such a memory (the memory panel): the agent's forget tool refuses it.

The approximate place is the cached IP-geolocation of this computer: only for requests made at this computer's
own user (not network users, whose place it is not) and only when location.lookup allows it; never a new lookup.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.ids import is_valid_id, utc_now_iso
from engine.storage.camera_frames import CAMERA_KEPT_ORIGIN, CAMERA_ORIGIN
from engine.core.service_views import ConversationStorage, Presence, SettingsView


logger = logging.getLogger(__name__)

PHOTO_FOLDER = "memory_photos"
GUEST_FOLDER = "guest"
FRAME_MAX_AGE_S = 600              # a frame older than this is not "here": the user is asked to show it again
DESCRIPTION_PROMPT = (
    "The user put {item} here and wants to find it later. Describe where it is in this image so that it can be "
    "found again: the place or room, the piece of furniture, the nearby objects and its exact position. "
    "If you cannot see it, describe the place. At most 80 words."
)


def photo_url(memory_id: str) -> str:
    return f"/api/memory/{memory_id}/photo"


class PhotoMemories:
    """The photos of the memories, one folder per user (the guest has its own)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _folders(self, user_id: str | None) -> list[Path]:
        """Every folder that may hold the user's photos: each home's, then the one of before."""
        from engine.storage import media_places

        if user_id is not None and not is_valid_id(user_id):
            return []
        name = user_id or GUEST_FOLDER
        return [root / name for root in media_places.every(media_places.MEMORY_PHOTOS, self.root)]

    def _folder(self, user_id: str | None) -> Path | None:
        """Where a NEW photo of the user goes: their account's media (a frame of their own camera), CarlEgid's for the
        guest."""
        from engine.storage import media_places

        if user_id is not None and not is_valid_id(user_id):
            return None
        home = media_places.user_home(user_id)
        return media_places.new(media_places.MEMORY_PHOTOS, self.root, home=home) / (user_id or GUEST_FOLDER)

    def _paths(self, memory_id: str, user_id: str | None) -> tuple[Path, Path] | None:
        """The photo and record of a memory: where they already are, else where a new one goes."""
        if not is_valid_id(memory_id):
            return None
        for folder in self._folders(user_id):
            if (folder / f"{memory_id}.jpg").is_file():
                return folder / f"{memory_id}.jpg", folder / f"{memory_id}.json"
        folder = self._folder(user_id)
        return None if folder is None else (folder / f"{memory_id}.jpg", folder / f"{memory_id}.json")

    def save(self, memory_id: str, user_id: str | None, jpeg: bytes, record: dict[str, Any]) -> dict[str, Any]:
        """Writes (or replaces, where it is) the photo of a memory and its record; atomic per file."""
        paths = self._paths(memory_id, user_id)
        if paths is None:
            raise ValueError("invalid memory or user id")
        image, meta = paths
        image.parent.mkdir(parents=True, exist_ok=True)
        record = {**record, "memory_id": memory_id, "saved_at": utc_now_iso()}
        for target, data in ((image, jpeg), (meta, json.dumps(record, ensure_ascii=False).encode("utf-8"))):
            temporary = target.with_suffix(target.suffix + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)
        return {**record, "path": str(image)}

    def get(self, memory_id: str, user_id: str | None) -> dict[str, Any] | None:
        """The record of the memory's photo (with its path), or None when the memory has no photo of this user."""
        paths = self._paths(memory_id, user_id)
        if paths is None or not paths[0].is_file():
            return None
        try:
            record = json.loads(paths[1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {"memory_id": memory_id}
        return {**record, "path": str(paths[0])}

    def has_photo(self, memory_id: str, user_id: str | None) -> bool:
        paths = self._paths(memory_id, user_id)
        return paths is not None and paths[0].is_file()

    def memory_ids(self, user_id: str | None) -> set[str]:
        return {path.stem for folder in self._folders(user_id) if folder.is_dir() for path in folder.glob("*.jpg")}

    def remove(self, memory_id: str, user_id: str | None) -> bool:
        """Removes the photo of a memory the user deleted (CarlEgid's own copy, never a user file)."""
        paths = self._paths(memory_id, user_id)
        if paths is None:
            return False
        removed = False
        for path in paths:
            try:
                path.unlink()
                removed = True
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning("Photo of the memory %s not removed: %s", memory_id, exc)
        return removed


def photo_store(services: SettingsView) -> PhotoMemories:
    return PhotoMemories(services.settings.paths.data_dir / PHOTO_FOLDER)


def enabled(services: SettingsView) -> bool:
    return bool(getattr(services.settings.memory, "photo_memories", False))


def latest_camera_frame(services: ConversationStorage, conversation_id: str, max_age_s: float = FRAME_MAX_AGE_S,
                        now: datetime | None = None) -> dict[str, Any] | None:
    """
    The full camera frame of the current message: the newest camera frame of the chat that is still full size (not
    yet reduced to a thumbnail) and recent. Shared-screen frames do not count ("here" is a place).
    """
    rows = services.database.query(
        "SELECT * FROM files WHERE conversation_id = ? AND origin IN (?, ?) AND name LIKE 'camera\\_%' ESCAPE '\\' "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (conversation_id, CAMERA_ORIGIN, CAMERA_KEPT_ORIGIN))
    if not rows:
        return None
    frame = services.files.get(rows[0]["id"])
    if not frame or not Path(frame["path"]).is_file():
        return None
    try:
        created = datetime.fromisoformat(str(frame["created_at"]).replace("Z", "+00:00"))
        age = ((now or datetime.now(created.tzinfo)) - created).total_seconds()
    except (TypeError, ValueError):
        return None
    return frame if age <= max_age_s else None


async def approximate_place(services: Presence, restricted: bool) -> str:
    """The cached place of this computer ("" for network users, with location.lookup off or when unknown)."""
    location = getattr(services, "location", None)
    if restricted or location is None or not location.automatic_lookup:
        return ""
    try:
        report = await location.current()             # never waits for the network (cached report)
    except Exception:
        return ""
    country, city = getattr(report, "country", ""), getattr(report, "city", "")
    if not country:
        return ""
    if getattr(report, "city_agreement", False) and city:
        return f"{city}, {country}"
    return country
