"""
The local camera archive: its index in data/cameras/archive/, its files with whoever took them

    events.jsonl                               one line per item: snapshot, clip, motion check, camera event
    <home>/media/camera_archive/<camera>/<YYYY-MM-DD>/<time>_<kind>.<ext>   the files (never overwritten: a new name
        every time), in the media folder of the account whose turn took them (or started the watch), else the
        framework owner's (engine/storage/media_places.py); the files of before stay in data/cameras/archive/media/ until the media
        migration moves them, and an item's recorded path then finds them (media_moves.current)

Each item has a date, the camera, the source (rtsp, onvif, blink, homeassistant), the kind, its files, and a short
description written by the local vision analysis (vision.py: "a person", "a courier", "a car"; never who). search()
filters by words, camera, kind, time range; export() writes the selected items as CSV or JSON into a folder of the
chat (outputs/).

Retention: expired(days) lists the items older than cameras.retention_days; to_trash() MOVES their files into
CarlEgid's trash (restorable from the Trash view, purged only after safety.trash_days) and marks the items as
trashed. It runs only from the agent's tool after the user confirmed: nothing is ever removed silently. The copies
of an item shown in a chat (outputs/, recorded in data["copies"] by publish()) are the user's and stay: the preview
and the result name how many, so a retention never looks more complete than it is.
"""

from __future__ import annotations

import csv
import io
import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from engine.core.ids import new_id
from engine.storage import media_moves
from engine.storage.output_names import free_file
from engine.core.service_views import SettingsView

FOLDER = "archive"
LOG = "events.jsonl"
CSV_FIELDS = ("id", "time", "camera", "source", "kind", "description", "subjects", "relevant", "files", "trashed")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_time(text: str) -> datetime | None:
    """ISO date / date-time (a naive one is local time); None when it is not one."""
    value = str(text or "").strip()
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()


@dataclass
class ArchiveItem:
    id: str
    time: str
    camera: str
    source: str = "rtsp"
    kind: str = "snapshot"                   # snapshot | clip | motion | event | export
    files: list[str] = field(default_factory=list)
    description: str = ""
    subjects: list[str] = field(default_factory=list)
    relevant: bool | None = None             # the false-alarm filter's verdict (None = not analysed)
    data: dict[str, Any] = field(default_factory=dict)
    trashed: str = ""                        # trash entry ids when the retention moved the files

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CameraArchive:
    def __init__(self, data_dir: Path, user_id: str | None = None):
        self.root = Path(data_dir) / "cameras" / FOLDER
        self.user_id = user_id                   # whose cameras' files these are (his account's media), else the owner's
        self._lock = threading.Lock()

    @classmethod
    def for_services(cls, services: SettingsView, user_id: str | None = None) -> "CameraArchive":
        return cls(Path(services.settings.paths.data_dir), user_id)

    @property
    def log(self) -> Path:
        return self.root / LOG

    def media_path(self, camera: str, kind: str, extension: str, when: datetime | None = None) -> Path:
        """A new file name for the camera's media (never an existing one)."""
        from engine.domains.everyday.cameras.store import slug

        when = when or datetime.now().astimezone()
        # the camera / kind come from the model or a cloud service (Blink names): one safe path component each,
        # never "..", "/" or an absolute path that would leave the archive
        from engine.storage import media_places

        day = Path(slug(camera) or "camera") / when.strftime("%Y-%m-%d")
        home = media_places.user_or_owner(self.user_id)
        folder = media_places.new(Path(media_places.CAMERAS) / day, self.root / "media" / day, home=home)
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{when.strftime('%H%M%S')}_{slug(kind) or 'item'}"
        return free_file(folder, stem, f".{extension.lstrip('.')}", mkdir=False)

    # ------------------------------------------------------------------ #

    def items(self) -> list[ArchiveItem]:
        try:
            lines = self.log.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        items = []
        for line in lines:
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            if isinstance(raw, dict) and raw.get("id"):
                raw["files"] = [media_moves.current(name) for name in raw.get("files") or []]
                items.append(ArchiveItem(**{k: v for k, v in raw.items() if k in ArchiveItem.__dataclass_fields__}))
        return items

    def add(self, camera: str, kind: str, files: Iterable[Path | str] = (), *, source: str = "rtsp",
            description: str = "", subjects: Iterable[str] = (), relevant: bool | None = None,
            data: dict | None = None, time: str = "") -> ArchiveItem:
        item = ArchiveItem(new_id(), time or now_iso(), camera, source, kind, [str(f) for f in files], description,
                           list(subjects), relevant, dict(data or {}))
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            with self.log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(item.to_dict(), ensure_ascii=False) + "\n")
        return item

    def _rewrite(self, items: list[ArchiveItem]) -> None:
        temporary = self.log.with_suffix(".tmp")
        temporary.write_text("".join(json.dumps(i.to_dict(), ensure_ascii=False) + "\n" for i in items),
                             encoding="utf-8")
        temporary.replace(self.log)

    def update(self, item_id: str, **changes: Any) -> ArchiveItem | None:
        with self._lock:
            items = self.items()
            found = None
            for item in items:
                if item.id == item_id:
                    for key, value in changes.items():
                        if key in ArchiveItem.__dataclass_fields__ and key != "id":
                            setattr(item, key, value)
                    found = item
            if found is not None:
                self._rewrite(items)
        return found

    def get(self, item_id: str) -> ArchiveItem | None:
        return next((item for item in self.items() if item.id == item_id), None)

    def find_by_file(self, path: Path | str) -> ArchiveItem | None:
        wanted = str(Path(path))
        return next((item for item in self.items() if wanted in item.files), None)

    def search(self, text: str = "", camera: str = "", kind: str = "", since: str = "", until: str = "",
               relevant_only: bool = False, limit: int = 50) -> list[ArchiveItem]:
        """Newest first. Words must all appear in the description, subjects, camera or kind (case-insensitive)."""
        words = [w for w in str(text or "").lower().split() if w]
        start, end = parse_time(since), parse_time(until)
        if end is not None and len(str(until).strip()) <= 10:          # a bare date: the whole day
            end += timedelta(days=1)
        found = []
        for item in reversed(self.items()):
            moment = parse_time(item.time)
            if camera and item.camera != camera:
                continue
            if kind and item.kind != kind:
                continue
            if relevant_only and item.relevant is False:
                continue
            if moment is not None and ((start and moment < start) or (end and moment >= end)):
                continue
            haystack = " ".join([item.description, " ".join(item.subjects), item.camera, item.kind]).lower()
            if any(word not in haystack for word in words):
                continue
            found.append(item)
            if len(found) >= max(1, int(limit)):
                break
        return found

    # ------------------------------------------------------------------ #

    @staticmethod
    def export(items: list[ArchiveItem], fmt: str) -> str:
        """The items as CSV or JSON text (the event log export)."""
        if fmt == "json":
            return json.dumps([item.to_dict() for item in items], ensure_ascii=False, indent=1)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_FIELDS)
        for item in items:
            row = item.to_dict()
            row["subjects"] = "; ".join(item.subjects)
            row["files"] = "; ".join(item.files)
            row["relevant"] = "" if item.relevant is None else str(item.relevant).lower()
            writer.writerow([row[name] for name in CSV_FIELDS])
        return buffer.getvalue()

    def expired(self, days: int, now: datetime | None = None) -> list[ArchiveItem]:
        """Items older than `days` whose files are still in the archive (days <= 0: none)."""
        if int(days) <= 0:
            return []
        limit = (now or datetime.now().astimezone()) - timedelta(days=int(days))
        old = []
        for item in self.items():
            moment = parse_time(item.time)
            if moment is not None and moment < limit and not item.trashed and any(Path(f).exists() for f in item.files):
                old.append(item)
        return old

    def note_copy(self, source: Path | str, copy: Path | str) -> None:
        """Remembers that a chat shows a copy of an archive file (the retention names those copies, never moves them)."""
        item = self.find_by_file(source)
        if item is not None:
            copies = [c for c in item.data.get("copies") or [] if isinstance(c, str)] + [str(copy)]
            self.update(item.id, data={**item.data, "copies": copies})

    @staticmethod
    def chat_copies(items: list[ArchiveItem]) -> int:
        """How many copies of these items' files still exist in chats (recorded ones, else other hard links)."""
        count = 0
        for item in items:
            recorded = [Path(c) for c in item.data.get("copies") or [] if isinstance(c, str)]
            alive = [c for c in recorded if c.exists()]
            count += len(alive)
            if not recorded:                  # items published before the copies were recorded
                for name in item.files:
                    try:
                        count += max(0, Path(name).stat().st_nlink - 1)
                    except OSError:
                        pass
        return count

    def to_trash(self, items: list[ArchiveItem], trash: Any, conversation_id: str = "") -> tuple[int, list[str]]:
        """Moves the items' files into CarlEgid's trash; (files moved, problems). Only inside the archive folder."""
        moved, problems = 0, []
        root = self.root.resolve()
        for item in items:
            entries = []
            for name in item.files:
                path = Path(name)
                try:
                    inside = path.resolve().is_relative_to(root)
                except OSError:
                    inside = False
                if not inside:
                    problems.append(f"{path.name}: outside the camera archive, left where it is")
                    continue
                if not path.exists():
                    continue
                entry = trash.keep(path, reason="camera archive retention", conversation_id=conversation_id,
                                   source="camera_archive_cleanup")
                if entry is None:
                    problems.append(f"{path.name}: could not be moved to the trash, left where it is")
                    continue
                entries.append(entry.id)
                moved += 1
            if entries:
                self.update(item.id, trashed=",".join(entries))
        return moved, problems
