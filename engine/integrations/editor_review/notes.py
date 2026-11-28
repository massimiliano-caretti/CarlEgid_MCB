"""The review notes the editor leaves for the next turn."""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.ids import safe_child

from engine.integrations.editor_review.common import MAX_NOTES, _lock, logger
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Review state (accepted hunks, notes for the agent)
# --------------------------------------------------------------------------- #

def _state_file(services: SettingsView, conversation_id: str) -> Path:
    folder = safe_child(Path(services.settings.paths.data_dir) / "editor_review", conversation_id)   # id validated
    return folder.with_name(f"{folder.name}.json")


def _load(services: SettingsView, conversation_id: str) -> dict:
    try:
        data = json.loads(_state_file(services, conversation_id).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("points", {})
            data.setdefault("notes", [])
            return data
    except (OSError, ValueError):
        pass
    return {"points": {}, "notes": []}


def _save(services: SettingsView, conversation_id: str, state: dict) -> None:
    path = _state_file(services, conversation_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    from engine.core.atomic_write import atomic_write

    atomic_write(path, json.dumps(state, ensure_ascii=False))     # a crash mid-write must not lose the review state


def _point_key(point: dict) -> str:
    return f"{point['id']}@{point.get('created_at') or ''}"


def add_note(services: SettingsView, conversation_id: str, text: str) -> None:
    with _lock:
        state = _load(services, conversation_id)
        state["notes"] = (state["notes"] + [text])[-MAX_NOTES:]
        _save(services, conversation_id, state)


def pending_notes(services: SettingsView, conversation_id: str) -> list[str]:
    with _lock:
        return list(_load(services, conversation_id)["notes"])


def take_review_notes(services: SettingsView, conversation_id: str) -> list[str]:
    """
    Notes for the agent left by review actions since its last turn, as ONE note (or nothing); the notes are
    cleared. Called by the ChatRunner at the start of a turn. Never raises.
    """
    try:
        with _lock:
            path = _state_file(services, conversation_id)
            if not path.exists():
                return []
            state = _load(services, conversation_id)
            notes = state["notes"]
            if not notes:
                return []
            state["notes"] = []
            _save(services, conversation_id, state)
    except Exception as exc:                    # the review is an extra: a turn never fails because of it
        logger.warning("Editor review notes not read: %s", exc)
        return []
    return ["[Editor review] Since your last answer the user reviewed your file changes in VS Code:\n"
            + "\n".join(notes)
            + "\nThe files on disk are the truth now: read them again before editing them, and do not re-apply "
              "a rejected change unless the user asks for it."]


def forget_conversation(services: SettingsView, conversation_id: str) -> None:
    with _lock:
        _state_file(services, conversation_id).unlink(missing_ok=True)
