"""
The clips a Blink Sync Module 2 keeps on its USB drive ("local storage"), through blinkpy (I142).

The sync module lists its clips in a manifest (sync.update_local_storage_manifest()); a clip is first uploaded by the
sync module to the Blink cloud (item.prepare_download), then downloaded from there (item.download_video), and
item.delete_video removes it from the USB drive. blinkpy keeps the manifest in the sync module's private
_local_storage["manifest"] (blinkpy 0.22-0.25): read here with a fallback, so a blinkpy that moves it answers "no list
of the USB clips in this blinkpy" instead of a wrong list.

    UsbClip          one clip of the manifest: id (Blink's), camera, time (ISO), size, its sync module
    list_clips()     the clips of the sync modules with a USB drive (one, or all), newest first, filtered by camera
                     and start time
    download()       one clip into a file (refused when the file exists; an error when Blink delivered nothing)
    delete()         one clip from the USB drive
    archive_clips()  the clips chosen (ids, else the newest not archived yet) into CarlEgid's camera archive, one item
                     per clip with its "sync module:id" key, never twice
    delete_clips()   the clips chosen from the USB drive; by default only clips already in the archive (the caller
                     asked the user first: the /cameras dialog confirms every delete)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.domains.everyday.cameras.blink import BlinkError


@dataclass
class UsbClip:
    id: int
    camera: str
    time: str                                   # ISO 8601, with its offset (UTC when Blink gave none)
    size: Any
    sync_module: str
    item: Any = field(default=None, repr=False, compare=False)      # blinkpy's LocalStorageMediaItem
    sync: Any = field(default=None, repr=False, compare=False)

    @property
    def key(self) -> str:
        """The clip's key in CarlEgid's archive (sync module + Blink's id)."""
        return f"{self.sync_module}:{self.id}"

    def public(self, archived: bool = False) -> dict[str, Any]:
        return {"id": self.id, "camera": self.camera, "time": self.time, "size": self.size,
                "sync_module": self.sync_module, "archived": archived}


def _when(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _manifest(sync: Any) -> Any:
    storage = getattr(sync, "_local_storage", None)
    if isinstance(storage, dict) and "manifest" in storage:
        return storage["manifest"]
    return getattr(sync, "local_storage_manifest", None)


def usb_modules(blink: Any, name: str = "") -> list[tuple[str, Any]]:
    """The sync modules with a USB drive on (all, or the one named, case-insensitive)."""
    syncs = getattr(blink, "sync", None) or {}
    chosen = [(str(n), s) for n, s in syncs.items() if not name or str(n).lower() == str(name).strip().lower()]
    if name and not chosen:
        raise BlinkError(f"no Blink sync module named {name!r} (sync modules: {', '.join(map(str, syncs)) or 'none'})")
    return [(n, s) for n, s in chosen if bool(getattr(s, "local_storage", False))]


async def list_clips(blink: Any, sync_module: str = "", camera: str = "",
                     since: datetime | None = None) -> list[UsbClip]:
    modules = usb_modules(blink, sync_module)
    if not modules:
        raise BlinkError("no Blink sync module has a USB drive on (local storage): a Sync Module 2 with a USB drive "
                         "is needed")
    wanted = str(camera or "").strip().lower()
    start = _when(since) if since is not None else None
    clips = []
    for name, sync in modules:
        update = getattr(sync, "update_local_storage_manifest", None)
        if not callable(update):
            raise BlinkError("this blinkpy cannot read the USB clips: blinkpy 0.22 or later is needed")
        try:
            await update()
        except Exception as exc:
            raise BlinkError(f"the sync module {name} did not send its USB clip list ({type(exc).__name__}): it may "
                             "be busy or offline, or the unofficial API may have changed") from None
        manifest = _manifest(sync)
        if manifest is None:
            raise BlinkError("no list of the USB clips in this blinkpy (its internals changed): update CarlEgid")
        for item in list(manifest):
            moment = _when(getattr(item, "created_at", None))
            label = str(getattr(item, "name", "") or "")
            if wanted and wanted not in ("all", label.lower()):
                continue
            if start is not None and (moment is None or moment < start):
                continue
            clips.append(UsbClip(int(item.id), label, moment.isoformat() if moment else "",
                                 getattr(item, "size", None), name, item, sync))
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(clips, key=lambda clip: _when(clip.time) or oldest, reverse=True)


async def download(blink: Any, clip: UsbClip, path: Path) -> Path:
    """The clip into `path` (the sync module uploads it to the cloud first, then it is downloaded)."""
    path = Path(path)
    if path.exists():
        raise BlinkError(f"{path.name} already exists: nothing is overwritten")
    try:
        prepared = await clip.item.prepare_download(blink)
        delivered = bool(prepared) and await clip.item.download_video(blink, str(path))
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise BlinkError(f"the USB clip {clip.id} did not arrive ({type(exc).__name__})") from None
    if not delivered or not path.exists() or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        raise BlinkError(f"the sync module did not deliver the USB clip {clip.id} (busy or offline? try again later)")
    return path


async def delete(blink: Any, clip: UsbClip) -> None:
    """Removes the clip from the USB drive (and from blinkpy's manifest, which never forgets it by itself)."""
    try:
        deleted = await clip.item.delete_video(blink)
    except Exception as exc:
        raise BlinkError(f"the USB clip {clip.id} was not deleted ({type(exc).__name__})") from None
    if not deleted:
        raise BlinkError(f"the sync module did not delete the USB clip {clip.id}")
    manifest = _manifest(clip.sync)
    for drop in ("discard", "remove"):
        if callable(getattr(manifest, drop, None)):
            try:
                getattr(manifest, drop)(clip.item)
            except (KeyError, ValueError):
                pass
            break


# --------------------------------------------------------------------------- #
# Several clips at once, with CarlEgid's camera archive
# --------------------------------------------------------------------------- #

@dataclass
class UsbOutcome:
    done: list[dict[str, Any]] = field(default_factory=list)   # {"id": Blink's id[, "item_id": archive item]}
    kept: list[int] = field(default_factory=list)             # delete: never downloaded, so left on the drive
    missing: list[int] = field(default_factory=list)          # not on the USB drive (any more)
    problems: list[str] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {"done": self.done, "kept": self.kept, "missing": self.missing, "problems": self.problems}


def archived_keys(archive: Any) -> set[str]:
    """The USB clips already in CarlEgid's archive (their "sync module:id" keys)."""
    return {str(item.data.get("blink_usb")) for item in archive.items() if item.data.get("blink_usb")}


async def archive_clips(blink: Any, clips: list[UsbClip], archive: Any, ids: set[int] | None = None,
                        limit: int = 20) -> UsbOutcome:
    from engine.domains.everyday.cameras.store import slug

    archived, ids = archived_keys(archive), set(ids or ())
    outcome = UsbOutcome(missing=sorted(ids - {c.id for c in clips}))
    chosen = [c for c in clips if (c.id in ids if ids else True) and c.key not in archived][:max(1, int(limit))]
    for clip in chosen:
        label = slug("blink-" + clip.camera) or "blink"
        path = archive.media_path(label, "clip", "mp4")
        try:
            await download(blink, clip, path)
        except BlinkError as exc:
            outcome.problems.append(str(exc))
            continue
        data = {"blink_camera": clip.camera, "blink_usb": clip.key, "sync_module": clip.sync_module}
        item = archive.add(label, "clip", [path], source="blink-usb", time=clip.time, data=data)
        outcome.done.append({"id": clip.id, "item_id": item.id})
    return outcome


async def delete_clips(blink: Any, clips: list[UsbClip], archive: Any, ids: set[int],
                       also_not_archived: bool = False) -> UsbOutcome:
    archived, ids = archived_keys(archive), set(ids)
    chosen = [c for c in clips if c.id in ids]
    outcome = UsbOutcome(missing=sorted(ids - {c.id for c in chosen}))
    for clip in chosen:
        if clip.key not in archived and not also_not_archived:
            outcome.kept.append(clip.id)
            continue
        try:
            await delete(blink, clip)
        except BlinkError as exc:
            outcome.problems.append(str(exc))
            continue
        outcome.done.append({"id": clip.id})
    return outcome
