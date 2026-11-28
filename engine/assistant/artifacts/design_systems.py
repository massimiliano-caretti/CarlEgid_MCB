"""
Design systems (docs/ARTIFACTS.md §5 design): a design artifact with "role": "system" whose tokens other designs and
decks import by naming it ("system": "<artifact id>" in design.json / slides.json). The kinds are pure, so the core
reads the system here at each publish and hands the kind a snapshot (kinds/design_tokens.py SYSTEM_FILE) that the
version keeps: a later render, an export or a restore looks the same without the store.

  tokens_for(store, user_id, system_id)   {"title", "tokens"} of the system when this user may use it, else None:
                                          his own design system, or one shared with him (still shared with the link
                                          he opened, seen.py), never anybody else's; a design that is not a system,
                                          another kind, an unknown id: None (nothing says which)
"""

from __future__ import annotations

import json
from typing import Any

from engine.assistant.artifacts.kinds import design_tokens
from engine.assistant.artifacts.store import SHARED, ArtifactStore
from engine.core.ids import is_valid_id

ENTRY = "design.json"
MAX_SYSTEM_BYTES = 2 * 1024 * 1024


def _may_use(store: ArtifactStore, record: dict, user_id: str | None) -> bool:
    if record.get("user_id") == user_id:
        return True
    if user_id is None or record.get("visibility") != SHARED or not record.get("share_token"):
        return False
    rows = store._db.query("SELECT 1 FROM artifact_seen WHERE user_id = ? AND artifact_id = ? AND share_token = ?",
                           (user_id, record["id"], record["share_token"]))
    return bool(rows)


def tokens_for(store: ArtifactStore, user_id: str | None, system_id: str) -> dict[str, Any] | None:
    if not is_valid_id(system_id):
        return None
    record = store.get(system_id)
    if record is None or record.get("kind") != "design" or not _may_use(store, record, user_id):
        return None
    try:
        entry = store.manifest(record["id"], int(record["current_version"])).get(ENTRY)
        if not entry or int(entry["size"]) > MAX_SYSTEM_BYTES:
            return None
        value = json.loads(store.read_blob(record["id"], entry["sha256"], entry["size"]).decode("utf-8"))
    except (ValueError, KeyError, OSError, LookupError):
        return None
    if not isinstance(value, dict) or value.get("role") != "system":
        return None
    return {"title": str(record.get("title") or ""), "tokens": design_tokens.clean(value.get("tokens"))}
