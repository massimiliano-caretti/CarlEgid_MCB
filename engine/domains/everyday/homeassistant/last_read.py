"""
The home as CarlEgid last read it from Home Assistant, kept in memory for the "here and now" note of the Presence
agent (presence.home_state_note, off by default; engine/domains/everyday/presence/home_state.py). The note never
contacts Home Assistant: it says what the last read showed and how long ago.

  - remember(home): after every full read of the owner (access.load_home with no network user's access); a network
    user's read is never kept;
  - refresh(home, states): the states read back after an ha_control call update the entities they name;
  - only what the note may name is kept: lights on, open covers / doors / windows, unlocked locks, climate heating or
    cooling, the alarm's state, media playing. Nothing is written to disk.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

OPENINGS = {"door", "window", "garage_door", "opening", "gate"}       # binary_sensor device classes
COVER_OPEN = {"open", "opening"}
UNLOCKED = {"unlocked", "unlocking", "open", "opening", "jammed"}
CLIMATE_ACTIVE = {"heating", "cooling"}
UNKNOWN = {"unavailable", "unknown", ""}
KINDS = ("lights on", "open", "unlocked", "climate", "alarm", "playing")


@dataclass
class Snapshot:
    read_at: float                                   # time.monotonic() of the last full read
    items: dict[str, tuple[str, str]] = field(default_factory=dict)    # entity_id -> (kind, label)


SNAPSHOT: Snapshot | None = None


def kind_of(entity: Any, state: Any = None, attributes: Any = None, entity_id: str = "") -> tuple[str, str] | None:
    """(kind, label) of an entity the note may name in its current state (or the given one), else None."""
    entity_id = entity_id or str(getattr(entity, "entity_id", "") or "")
    domain, name = entity_id.split(".", 1)[0], str(getattr(entity, "name", "") or entity_id)
    state = str(getattr(entity, "state", "") if state is None else state).lower()
    attributes = getattr(entity, "attributes", None) if attributes is None else attributes
    attributes = attributes if isinstance(attributes, dict) else {}
    if state in UNKNOWN:
        return None
    if domain == "light" and state == "on":
        return "lights on", name
    if (domain == "cover" and state in COVER_OPEN) or \
            (domain == "binary_sensor" and state == "on" and attributes.get("device_class") in OPENINGS):
        return "open", name
    if domain == "lock" and state in UNLOCKED:
        return "unlocked", name + (" (jammed)" if state == "jammed" else "")
    if domain == "climate" and str(attributes.get("hvac_action") or "") in CLIMATE_ACTIVE:
        target = attributes.get("temperature")
        return "climate", f"{name} {attributes['hvac_action']}" + (f" to {target}°" if target is not None else "")
    if domain == "alarm_control_panel":
        return "alarm", f"{name} {state}"
    if domain == "media_player" and state == "playing":
        return "playing", name
    return None


def remember(home: Any) -> None:
    """Keep what the note may name from a full read of the owner's home."""
    global SNAPSHOT
    items = {}
    for entity in home.entities.values():
        found = kind_of(entity)
        if found is not None:
            items[entity.entity_id] = found
    SNAPSHOT = Snapshot(time.monotonic(), items)


def refresh(home: Any, states: dict[str, dict]) -> None:
    """Update the kept entities from states read back after a call (nothing when no full read was kept)."""
    snapshot = SNAPSHOT
    if snapshot is None:
        return
    entities = getattr(home, "entities", None) or {}
    for entity_id, state in states.items():
        entity = entities.get(entity_id)
        if entity is None or not isinstance(state, dict):
            continue
        attributes = state.get("attributes") if isinstance(state.get("attributes"), dict) else None
        found = kind_of(entity, str(state.get("state")), attributes, entity_id)
        if found is None:
            snapshot.items.pop(entity_id, None)
        else:
            snapshot.items[entity_id] = found


def forget() -> None:
    global SNAPSHOT
    SNAPSHOT = None
