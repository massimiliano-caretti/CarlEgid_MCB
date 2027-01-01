"""
The owner's "What is left" page: TODO_LIST.md (the repository's one list of what is left) as ONE tracker artifact of
his (kinds/tracker.py), made at the first refresh and given a new version only when the list changed.

    data = todo_data(text)                         # the open items, read as scripts/dev/todo_renumber.py reads them
    done = refresh(service, user, data_dir, language)   # {artifact, changed, created, items}

TODO_LIST.md is read as todo_renumber.py numbers it: the parts are the `## N.` headings (the appendix and the text
before the first part are left out), the phases `###`, the sections `####`, the italic lines notes, the items the
lines `N. <mark> ID — text` with the marks ⬜ ⚠️ ❓ 🚫; a ✅ line (done, not yet removed) is left out. The item text
stays as written (English); only the title and the one-line summary follow the interface language.

The artifact's id is kept per account in <data_dir>/artifact_todo.json ({user key: artifact id}); a deleted one is
made again at the next refresh. The route is POST /api/artifact-todo (owner only, engine/api/routes/files/
artifact_todo.py); scripts/dev/todo_artifact.py builds the same data (and the page) offline, without the engine.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.store import ArtifactInvalid, ArtifactNotFound
from engine.core.atomic_write import atomic_write
from engine.core.i18n import localized, msg
from engine.core.settings.config_files import PROJECT_ROOT

TODO_FILE = PROJECT_ROOT / "docs" / "private" / "TODO_LIST.md"      # in the root before 2026-12-28: read there too
if not TODO_FILE.is_file() and (PROJECT_ROOT / TODO_FILE.name).is_file():
    TODO_FILE = PROJECT_ROOT / TODO_FILE.name
STATE_FILE = "artifact_todo.json"
ENTRY = "tracker.json"
KIND = "tracker"
ICON = "list"
LABEL = "TODO_LIST.md"
_PART = re.compile(r"^## \d+\.")
_LOCK = threading.Lock()                # two refreshes at once (a double click) make one artifact, not two


class TodoMissing(Exception):
    """TODO_LIST.md cannot be read (an install without it)."""


def parts_text(text: str) -> str:
    """The lines of the parts only: from the first `## N.` heading up to the next `## ` heading that is not a part."""
    kept, inside = [], False
    for line in str(text or "").split("\n"):
        if line.startswith("## "):
            inside = bool(_PART.match(line))
        if inside:
            kept.append(line)
    return "\n".join(kept)


def todo_data(text: str, title: str = "", summary: str = "") -> dict[str, Any]:
    """The tracker data of TODO_LIST.md's open items (module docstring)."""
    from engine.assistant.artifacts.kinds.tracker_text import parse    # lazy: the kinds load only when used

    found = parse(parts_text(text), skip=("done",))
    return {"title": title, "summary": summary, "source": LABEL, "items": found["items"], "notes": found["notes"]}


def _texts(language: str, count: int) -> tuple[str, str]:
    return (localized(msg("What is left in CarlEgid"), language),
            localized(msg("Every open item of TODO_LIST.md ({count}), with its number and order in the file.",
                          count=count), language))


def _user_key(user: Any) -> str:
    user_id = getattr(user, "user_id", user)
    return str(user_id) if user_id else "local"


def _state(data_dir: Path) -> dict[str, str]:
    try:
        value = json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, dict) else {}


def _remember(data_dir: Path, user: Any, artifact_id: str) -> None:
    state = _state(data_dir)
    if state.get(_user_key(user)) == artifact_id:
        return
    state[_user_key(user)] = artifact_id
    atomic_write(Path(data_dir) / STATE_FILE, json.dumps(state, indent=1, sort_keys=True))


def _current_body(service: Any, record: dict) -> str | None:
    """The tracker.json of the artifact's current version, None when it has none (the owner rewrote it)."""
    store = service.store
    manifest = store.manifest(record["id"], int(record["current_version"]))
    if ENTRY not in manifest:
        return None
    data, _ = store.read_file(record["id"], int(record["current_version"]), ENTRY)
    return data.decode("utf-8", "replace")


def refresh(service: Any, user: Any, data_dir: Path, language: str = "", path: Path | None = None) -> dict[str, Any]:
    """Publishes (or makes) the owner's "What is left" artifact from TODO_LIST.md: {artifact (the owner's view),
    changed (a new version was published), created, items (how many)}. TodoMissing when the file cannot be read."""
    with _LOCK:
        return _refresh(service, user, data_dir, language, path)


def _refresh(service: Any, user: Any, data_dir: Path, language: str, path: Path | None) -> dict[str, Any]:
    try:
        text = Path(path or TODO_FILE).read_text(encoding="utf-8")
    except OSError as error:
        raise TodoMissing(str(error)) from None
    data = todo_data(text)
    count = len(data["items"])
    title, summary = _texts(language, count)
    body = json.dumps({**data, "title": title, "summary": summary}, ensure_ascii=False, indent=1)
    known = _state(data_dir).get(_user_key(user))
    record = None
    if known:
        try:
            record = service.get(known, user)
        except (ArtifactNotFound, ArtifactInvalid):
            record = None
    if record is None:
        made = service.create(user, title, [{"path": ENTRY, "content": body}], kind=KIND, icon=ICON,
                              description=summary, author="assistant", label=LABEL)
        _remember(data_dir, user, made["id"])
        return {"artifact": made, "changed": True, "created": True, "items": count}
    if _current_body(service, record) == body:
        return {"artifact": service.public(record, user, versions=True), "changed": False, "created": False,
                "items": count}
    updated = service.publish(record["id"], user, [{"path": ENTRY, "content": body}], label=LABEL,
                              description=summary)
    return {"artifact": updated, "changed": True, "created": False, "items": count}
