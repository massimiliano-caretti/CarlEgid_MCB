"""
What the Travel & Shopping agent keeps on this computer, per CarlEgid user: <data_dir>/travel/<user>/

  trips/<trip>.json   a trip: name, dates, travellers, segments (flight / train / bus / boat / hotel / car / event /
                      other: title, start, end, origin, destination, place, reference, seat, provider, source file),
                      notes and a checklist (done / to do)
  watches.json        price watches: label, address, target price, currency, the history of the prices CONFIRMED on
                      the page (time, amount) and whether the watch is archived

Plain JSON written atomically; nothing leaves this computer. Nothing is ever deleted: a trip or a watch the user no
longer wants is ARCHIVED (kept, hidden from the lists). to_ics() turns the dated segments into calendar events
(engine/formats/pim/ics.write_calendar) written as a NEW file by the tool.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
SAFE = re.compile(r"[^\w.-]+")
SEGMENT_KINDS = ("flight", "train", "bus", "boat", "hotel", "car", "event", "restaurant", "taxi", "booking", "other")
SEGMENT_KEYS = ("kind", "title", "start", "end", "origin", "destination", "place", "reference", "seat", "provider",
                "passenger", "status", "source", "timezone", "notes")
MAX_SEGMENTS = 300
MAX_WATCH_HISTORY = 500


def slug(text: str, fallback: str = "trip") -> str:
    value = SAFE.sub("_", str(text or "").strip().lower()).strip("._")[:60]
    return value or fallback


class TravelStore:
    def __init__(self, data_dir: str | Path, user_id: str | None = None):
        self.root = Path(data_dir).expanduser() / "travel" / slug(user_id or "owner", "owner")

    def _read(self, path: Path, default):
        if not path.is_file():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _write(self, path: Path, data) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, ensure_ascii=False, indent=1)
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        return path

    # ------------------------------------------------------------------ trips
    def trip_path(self, name: str) -> Path:
        return self.root / "trips" / f"{slug(name)}.json"

    def trips(self, archived: bool = False) -> list[dict]:
        folder = self.root / "trips"
        result = []
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            trip = self._read(path, None)
            if isinstance(trip, dict) and bool(trip.get("archived")) == archived:
                result.append(trip)
        return result

    def get_trip(self, name: str) -> dict | None:
        trip = self._read(self.trip_path(name), None)
        return trip if isinstance(trip, dict) else None

    def save_trip(self, trip: dict) -> Path:
        trip["updated"] = datetime.now().isoformat(timespec="seconds")
        return self._write(self.trip_path(trip["name"]), trip)

    def new_trip(self, name: str, start: str = "", end: str = "", travellers: list[str] | None = None) -> dict:
        if not str(name or "").strip():
            raise ValueError("a trip needs a name")
        if self.get_trip(name) is not None:
            raise ValueError(f"a trip named {name!r} exists already: add to it, or choose another name")
        trip = {"name": str(name).strip(), "start": str(start or ""), "end": str(end or ""),
                "travellers": [str(t) for t in travellers or []], "segments": [], "checklist": [], "notes": [],
                "created": datetime.now().isoformat(timespec="seconds"), "archived": False}
        self.save_trip(trip)
        return trip

    @staticmethod
    def clean_segment(segment: dict) -> dict:
        kind = str(segment.get("kind") or "other").lower()
        cleaned = {key: str(segment.get(key) or "") for key in SEGMENT_KEYS}
        cleaned["kind"] = kind if kind in SEGMENT_KINDS else "other"
        if not (cleaned["title"] or cleaned["reference"] or cleaned["start"]):
            raise ValueError("a segment needs at least a title, a reference or a start")
        return cleaned

    def add_segments(self, name: str, segments: list[dict]) -> tuple[dict, int, int]:
        """(trip, added, skipped as duplicates of the same kind + reference + start)."""
        trip = self.get_trip(name)
        if trip is None:
            raise ValueError(f"no trip named {name!r}: create it first")
        existing = {(s.get("kind"), s.get("reference"), s.get("start")) for s in trip["segments"]}
        added = skipped = 0
        for segment in segments:
            cleaned = self.clean_segment(segment)
            key = (cleaned["kind"], cleaned["reference"], cleaned["start"])
            if (cleaned["reference"] or cleaned["start"]) and key in existing:
                skipped += 1
                continue
            if len(trip["segments"]) >= MAX_SEGMENTS:
                raise ValueError(f"a trip holds at most {MAX_SEGMENTS} segments")
            trip["segments"].append(cleaned)
            existing.add(key)
            added += 1
        trip["segments"].sort(key=lambda s: s.get("start") or "9999")
        self.save_trip(trip)
        return trip, added, skipped

    def set_checklist(self, name: str, items: list[str], done: list[str] | None = None) -> dict:
        trip = self.get_trip(name)
        if trip is None:
            raise ValueError(f"no trip named {name!r}")
        known = {entry["item"]: entry for entry in trip.get("checklist") or []}
        for item in items or []:
            known.setdefault(str(item), {"item": str(item), "done": False})
        for item in done or []:
            known.setdefault(str(item), {"item": str(item), "done": False})["done"] = True
        trip["checklist"] = list(known.values())
        self.save_trip(trip)
        return trip

    def archive_trip(self, name: str) -> dict:
        trip = self.get_trip(name)
        if trip is None:
            raise ValueError(f"no trip named {name!r}")
        trip["archived"] = True
        self.save_trip(trip)
        return trip

    # ---------------------------------------------------------------- watches
    def _watches_path(self) -> Path:
        return self.root / "watches.json"

    def watches(self, archived: bool = False) -> list[dict]:
        data = self._read(self._watches_path(), [])
        return [w for w in data if isinstance(w, dict) and bool(w.get("archived")) == archived]

    def _all_watches(self) -> list[dict]:
        data = self._read(self._watches_path(), [])
        return [w for w in data if isinstance(w, dict)]

    def add_watch(self, label: str, url: str, target: str = "", currency: str = "") -> dict:
        if not str(url or "").startswith(("http://", "https://")):
            raise ValueError("a price watch needs the product's web address (http / https)")
        data = self._all_watches()
        number = max([int(w.get("id", 0)) for w in data] + [0]) + 1
        watch = {"id": number, "label": str(label or url), "url": str(url), "target": str(target or ""),
                 "currency": str(currency or "").upper(), "history": [], "archived": False,
                 "created": datetime.now().isoformat(timespec="seconds")}
        data.append(watch)
        self._write(self._watches_path(), data)
        return watch

    def update_watch(self, watch_id: int, **changes) -> dict:
        data = self._all_watches()
        watch = next((w for w in data if int(w.get("id", -1)) == int(watch_id)), None)
        if watch is None:
            raise ValueError(f"no price watch {watch_id}")
        history = changes.pop("add_history", None)
        if history is not None:
            watch["history"] = (watch.get("history") or [])[-(MAX_WATCH_HISTORY - 1):] + [history]
        watch.update(changes)
        self._write(self._watches_path(), data)
        return watch


def to_ics_events(trip: dict) -> list[dict]:
    """The segments with a start as events for engine/formats/pim/ics.write_calendar."""
    events = []
    for segment in trip.get("segments") or []:
        start = str(segment.get("start") or "")
        if not start:
            continue
        start_value, end_value = _moment(start), _moment(str(segment.get("end") or ""))
        route = " → ".join(p for p in (segment.get("origin"), segment.get("destination")) if p)
        title = segment.get("title") or segment.get("kind", "").capitalize()
        details = [f"{label}: {segment[key]}" for key, label in (("reference", "Booking reference"),
                   ("seat", "Seat"), ("provider", "Provider"), ("passenger", "Passenger"), ("source", "Source"))
                   if segment.get(key)]
        event = {"summary": f"{title} {route}".strip(), "start": start_value,
                 "location": segment.get("place") or segment.get("origin") or "",
                 "description": "\n".join(details), "categories": ["Travel", trip.get("name", "")]}
        if not start_value:
            continue
        if segment.get("timezone"):
            event["timezone"] = segment["timezone"]
        if end_value and ("T" in end_value) == ("T" in start_value) and end_value > start_value:
            event["end"] = end_value
        elif len(start_value) > 10:
            event["duration_minutes"] = 60
        events.append(event)
    return events


def _moment(text: str) -> str:
    """ISO text cut to what ics accepts: 'YYYY-MM-DD', 'YYYY-MM-DDTHH:MM', or 'YYYY-MM-DDTHH:MMZ' when it carried a
    zone offset (converted to UTC: dropping "-05:00" put a New York departure 6 h early in a calendar in Rome)."""
    text = text.strip().replace(" ", "T")
    match = re.match(r"(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?", text)
    if not match:
        return ""
    if match.group(2) and match.group(3):
        from datetime import datetime, timezone

        offset = match.group(3).replace("Z", "+00:00")
        offset = offset if ":" in offset else f"{offset[:3]}:{offset[3:]}"
        moment = datetime.fromisoformat(f"{match.group(1)}T{match.group(2)}{offset}").astimezone(timezone.utc)
        return moment.strftime("%Y-%m-%dT%H:%MZ")
    return match.group(1) + (f"T{match.group(2)}" if match.group(2) else "")


def describe_trip(trip: dict) -> str:
    lines = [f"Trip: {trip['name']}" + (f" ({trip.get('start')} → {trip.get('end')})" if trip.get("start") else "")]
    if trip.get("travellers"):
        lines.append("Travellers: " + ", ".join(trip["travellers"]))
    for index, segment in enumerate(trip.get("segments") or [], 1):
        route = " → ".join(p for p in (segment.get("origin"), segment.get("destination")) if p)
        when = " – ".join(p for p in (segment.get("start"), segment.get("end")) if p)
        parts = [f"{index}. [{segment['kind']}] {segment.get('title') or ''} {route}".rstrip(), when]
        for key, label in (("place", "at"), ("reference", "ref"), ("seat", "seat"), ("source", "from")):
            if segment.get(key):
                parts.append(f"{label} {segment[key]}")
        lines.append(" · ".join(p for p in parts if p))
    for entry in trip.get("checklist") or []:
        lines.append(f"[{'x' if entry.get('done') else ' '}] {entry['item']}")
    return "\n".join(lines)
