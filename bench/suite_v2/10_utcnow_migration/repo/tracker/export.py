from __future__ import annotations

import json
from datetime import datetime

from tracker.sessions import Session, Tracker


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.fromisoformat(text.rstrip("Z"))


def to_json(tracker: Tracker) -> str:
    return json.dumps([{"project": s.project, "started": _stamp(s.started), "stopped": _stamp(s.stopped)}
                       for s in tracker.sessions], indent=2)


def from_json(text: str) -> Tracker:
    tracker = Tracker()
    for item in json.loads(text):
        tracker.sessions.append(Session(item["project"], _parse(item["started"]), _parse(item.get("stopped"))))
    return tracker
