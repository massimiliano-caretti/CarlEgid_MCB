"""
The settings CarlEgid no longer reads, dropped from a local overlay (config/settings.local.yaml) before it is merged.

The settings loader stops the engine on an unknown KEY of a known section of settings.yaml and only warns on an
unknown SECTION (engine/core/settings/loading.py); an unknown key of the overlay is dropped with a warning
(config_files.without_unknown). An installation's overlay may still hold what an earlier version read: those
sections and keys are dropped here, silently, so an update never stops the engine nor fills its log with warnings.

    RETIRED_SECTIONS   whole sections of the overlay that nothing reads any more:
                         legacy_persons   the cards of the legacy person profiles (engine/core/legacy_ids.py)
                         friend           the legacy second profile's settings
                         personality      the retired personality runtime's settings
                       and the second profile's section of before, named by its id (FRIEND_KEY_SUFFIXES: a section
                       whose own keys are "<its name>_calls" / "<its name>_turns", or the id of the overlay's legacy
                       second card)
    RETIRED_KEYS       section -> keys removed from a section that stays (a release sets a key to its off value
                       first, marked "retired"; the next one deletes the field and lists the key here):
                         interface.canvas_documents   the old canvas document editor (removed 2026-12-14; its
                                                      documents are document artifacts, canvas_migration.py)

With storage.legacy_persons: true (the rollback to the legacy profiles) nothing is dropped here: the files are read as
before (engine/core/legacy_ids.py migrate_settings).
"""

from __future__ import annotations

from typing import Any, Iterable

from engine.core import legacy_ids

RETIRED_SECTIONS = (legacy_ids.LOCAL_SECTION, "friend", "personality")
RETIRED_KEYS: dict[str, tuple[str, ...]] = {"interface": ("canvas_documents",)}
FRIEND_KEY_SUFFIXES = ("_calls", "_turns")


def _friend_sections(raw: dict, known: set[str]) -> set[str]:
    """The second profile's section of before: the placeholder's id, the overlay's own second card's id, or a
    section that
    is not one of the configuration (known) and holds "<its name>_calls" / "<its name>_turns"."""
    found = {str(legacy_ids.PLACEHOLDERS["friend"]["id"])}
    cards = raw.get(legacy_ids.LOCAL_SECTION)
    card = cards.get("friend") if isinstance(cards, dict) else None
    if isinstance(card, dict) and str(card.get("id") or "").strip():
        found.add(str(card["id"]).strip())
    for name, value in raw.items():
        if name not in known and isinstance(value, dict) and any(f"{name}{end}" in value for end in FRIEND_KEY_SUFFIXES):
            found.add(name)
    return found - known


def without_retired(raw: Any, known: Iterable[str] = ()) -> dict:
    """One configuration file's mapping without the retired sections and keys. `known`: the sections of the versioned
    configuration (a second profile's section of before is never one of them)."""
    if not isinstance(raw, dict):
        return {}
    drop = set(RETIRED_SECTIONS) | _friend_sections(raw, set(known))
    out = {key: value for key, value in raw.items() if key not in drop}
    for section, keys in RETIRED_KEYS.items():
        if isinstance(out.get(section), dict) and any(key in out[section] for key in keys):
            out[section] = {key: value for key, value in out[section].items() if key not in keys}
    return out


__all__ = ["FRIEND_KEY_SUFFIXES", "RETIRED_KEYS", "RETIRED_SECTIONS", "without_retired"]
