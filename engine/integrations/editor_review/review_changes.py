"""The changes of a turn in the editor: accepted, rejected or undone, by file or hunk."""

from __future__ import annotations

from pathlib import Path
from typing import Any


from engine.integrations.editor_review.common import (
    MAX_COMMENT_CHARS,
    MAX_REVIEW_FILE_BYTES,
    NOTE_LINE_CHARS,
    NOTE_SNIPPET_LINES,
    ReviewError,
    _lock,
)
from engine.integrations.editor_review.hunks import compute_hunks, revert_hunk
from engine.integrations.editor_review.notes import _load, _point_key, _save, add_note
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox


# --------------------------------------------------------------------------- #
# Changes of a restore point
# --------------------------------------------------------------------------- #

def _code_root(services: ConversationStorage, conversation_id: str) -> Path | None:
    conversation = services.conversations.get_conversation(conversation_id) or {}
    folder = conversation.get("code_folder")
    return Path(folder) if folder else None


def _relative(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return str(path)


def _read_exact(path: Path) -> str | None:
    if not path.is_file():
        return None
    with open(path, encoding="utf-8", errors="replace", newline="") as handle:
        return handle.read()


def _points(services: PermissionsSandbox, conversation_id: str) -> list[dict]:
    store = getattr(services, "checkpoints", None)
    return store.list(conversation_id) if store is not None else []


def _point(services: PermissionsSandbox, conversation_id: str, checkpoint_id: int | None) -> dict | None:
    points = _points(services, conversation_id)
    if checkpoint_id is None:
        return points[0] if points else None
    return next((p for p in points if p["id"] == int(checkpoint_id)), None)


def _files_of(services: PermissionsSandbox, conversation_id: str, point: dict) -> dict[str, str | None]:
    files = services.checkpoints.point_files(conversation_id, point["id"]) or []
    return {str(path): original for path, original in files}


def _file_entry(path: Path, original: str | None, root: Path | None, accepted: set[str]) -> dict:
    entry: dict[str, Any] = {"path": str(path), "relative": _relative(path, root)}
    try:
        too_large = (path.is_file() and path.stat().st_size > MAX_REVIEW_FILE_BYTES) or \
            len(original or "") > MAX_REVIEW_FILE_BYTES
    except OSError:
        too_large = False
    if too_large:
        return {**entry, "status": "modified", "too_large": True, "original": None, "current": None, "hunks": [],
                "added": 0, "removed": 0, "pending": 0}
    current = _read_exact(path)
    if original is None and current is None:
        status = "unchanged"                    # created by the turn and removed since (or rejected)
    elif original is None:
        status = "added"
    elif current is None:
        status = "deleted"
    else:
        status = "modified" if current != original else "unchanged"
    hunks = compute_hunks(original, current) if status != "unchanged" else []
    for hunk in hunks:
        hunk["status"] = "accepted" if hunk["id"] in accepted else "pending"
    return {**entry, "status": status, "too_large": False, "original": original, "current": current, "hunks": hunks,
            "added": sum(h["new_lines"] for h in hunks), "removed": sum(h["old_lines"] for h in hunks),
            "pending": sum(1 for h in hunks if h["status"] == "pending")}


def changes(services: ChatWorkspace, conversation_id: str, checkpoint_id: int | None = None) -> dict:
    """The files of the restore point (default: the latest turn that changed files) with original, current, hunks."""
    point = _point(services, conversation_id, checkpoint_id)
    points = [{"id": p["id"], "label": p["label"], "created_at": p["created_at"], "files": len(p["files"])}
              for p in _points(services, conversation_id)]
    root = _code_root(services, conversation_id)
    if point is None:
        if checkpoint_id is not None:
            raise ReviewError("Restore point not found", 404)
        return {"checkpoint": None, "points": points, "root": str(root) if root else None, "files": []}
    with _lock:
        state = _load(services, conversation_id)
    accepted = state["points"].get(_point_key(point), {}).get("accepted", {})
    files = [_file_entry(Path(path), original, root, set(accepted.get(path, [])))
             for path, original in sorted(_files_of(services, conversation_id, point).items())]
    return {"checkpoint": {"id": point["id"], "label": point["label"], "created_at": point["created_at"]},
            "points": points, "root": str(root) if root else None, "files": files,
            "pending": sum(f["pending"] for f in files)}


def _target(services: ChatWorkspace, conversation_id: str, checkpoint_id: int | None, path: str) -> tuple[dict, Path, str | None]:
    point = _point(services, conversation_id, checkpoint_id)
    if point is None:
        raise ReviewError("Restore point not found", 404)
    files = _files_of(services, conversation_id, point)
    key = str(Path(path))
    if key not in files:
        resolved = str(Path(path).resolve()) if Path(path).is_absolute() else ""
        if resolved not in files:
            root = _code_root(services, conversation_id)
            resolved = str((root / path).resolve()) if root is not None and not Path(path).is_absolute() else resolved
        if resolved not in files:
            raise ReviewError("This file was not changed by that turn", 404)
        key = resolved
    return point, Path(key), files[key]


def accept(services: ChatWorkspace, conversation_id: str, path: str | None = None, hunk_ids: list[str] | None = None,
           checkpoint_id: int | None = None, note: str = "") -> dict:
    """
    Marks hunks as accepted (all the hunks of the file, or of every file when path is None). A note (the user's
    comment on the kept change) reaches the agent at its next turn; an already accepted hunk can be commented too.
    """
    point = _point(services, conversation_id, checkpoint_id)
    if point is None:
        raise ReviewError("Restore point not found", 404)
    targets = [_target(services, conversation_id, point["id"], path)[1:]] if path else \
        [(Path(p), original) for p, original in _files_of(services, conversation_id, point).items()]
    with _lock:
        state = _load(services, conversation_id)
        accepted = state["points"].setdefault(_point_key(point), {}).setdefault("accepted", {})
        count, found = 0, False
        commented: list[tuple[Path, dict]] = []
        for file_path, original in targets:
            hunks = compute_hunks(original, _read_exact(file_path))
            current = {h["id"] for h in hunks}
            chosen = current if hunk_ids is None else current & set(hunk_ids)
            found = found or bool(chosen)
            commented += [(file_path, h) for h in hunks if h["id"] in chosen]
            kept = set(accepted.get(str(file_path), [])) & current          # ids of hunks that no longer exist go
            accepted[str(file_path)] = sorted(kept | chosen)
            count += len(chosen - kept)
        if hunk_ids is not None and not found:
            raise ReviewError("The hunk is no longer in the file: refresh the review")
        _save(services, conversation_id, state)
    if path is None and hunk_ids is None and found:          # EV-7: every change of the turn accepted by the user
        from engine.agents.runs.delivery_outcome import on_accepted_point
        on_accepted_point(services, conversation_id, point["id"])
    comment = " ".join((note or "").split())[:MAX_COMMENT_CHARS]
    if not comment:
        return {"accepted": count}                              # as before: nothing for the agent
    root = _code_root(services, conversation_id)
    add_note(services, conversation_id, _kept_note(commented, root, comment, whole=hunk_ids is None, path=path))
    return {"accepted": count, "noted": True}


def _kept_note(commented: list[tuple[Path, dict]], root: Path | None, comment: str, whole: bool,
               path: str | None) -> str:
    """The note of a kept change with the user's comment: which change (lines and text) and the comment."""
    if whole and path is None:
        head = "- KEPT all your changes of that turn, with a comment of the user"
    elif whole:
        relative = _relative(commented[0][0], root) if commented else str(path)
        head = f"- KEPT your changes to {relative}, with a comment of the user"
    else:
        parts = []
        for file_path, hunk in commented[:3]:
            added = hunk.get("added") or []
            where = (f"lines {hunk['new_start']}-{hunk['new_start'] + len(added) - 1}" if added
                     else f"at line {hunk['new_start']}")
            parts.append(f"{_relative(file_path, root)} ({where})")
        head = f"- KEPT your change in {', '.join(parts)}, with a comment of the user"
    lines = [f"{head} (the change stays; act on the comment):", f"    comment: {comment}"]
    if not whole and len(commented) == 1 and commented[0][1].get("added"):
        lines.append("    the lines it is about:\n" + _snippet(commented[0][1]["added"]))
    return "\n".join(lines)


def _write(path: Path, text: str | None) -> None:
    if text is None:
        path.unlink(missing_ok=True)
        return
    from engine.core.atomic_write import atomic_write

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text.encode("utf-8"))


def _snippet(lines: list[str]) -> str:
    shown = [line.rstrip("\r\n")[:NOTE_LINE_CHARS] for line in lines[:NOTE_SNIPPET_LINES]]
    more = f"\n      ... ({len(lines) - NOTE_SNIPPET_LINES} more lines)" if len(lines) > NOTE_SNIPPET_LINES else ""
    return "\n".join(f"      | {line}" for line in shown) + more


def _hunk_note(relative: str, hunk: dict) -> str:
    added, removed = hunk.get("added") or [], hunk.get("removed") or []
    where = (f"lines {hunk['new_start']}-{hunk['new_start'] + len(added) - 1}" if added
             else f"at line {hunk['new_start']}")
    parts = [f"- REJECTED one of your changes in {relative} ({where}): the original text is back."]
    if added:
        parts.append("    your rejected lines:\n" + _snippet(added))
    if removed:
        parts.append("    original lines restored:\n" + _snippet(removed))
    return "\n".join(parts)


def reject(services: ChatWorkspace, conversation_id: str, path: str, hunk_id_value: str | None = None, hunk: dict | None = None,
           checkpoint_id: int | None = None, reason: str = "") -> dict:
    """
    Puts one hunk (hunk_id or an explicit hunk) or the whole file (neither) back to the original of the restore
    point. Returns the updated file entry. Leaves a note for the agent and makes it read the file again.
    """
    point, file_path, original = _target(services, conversation_id, checkpoint_id, path)
    root = _code_root(services, conversation_id)
    relative = _relative(file_path, root)
    with _lock:
        current = _read_exact(file_path)
        if hunk_id_value is None and hunk is None:
            if current == original:
                raise ReviewError("The file is already as in the restore point")
            _write(file_path, original)
            what = ("deleted the file you created" if original is None else
                    "restored the file you deleted" if current is None else "put the whole file back to the original")
            note = f"- REJECTED all your changes to {relative}: the user {what}."
        else:
            hunks = compute_hunks(original, current)
            chosen = next((h for h in hunks if h["id"] == hunk_id_value), None) if hunk_id_value else None
            if chosen is None and hunk is not None:
                chosen = hunk                                   # explicit hunk: validated by revert_hunk
            if chosen is None:
                raise ReviewError("The hunk is no longer in the file: refresh the review")
            updated = revert_hunk(original, current or "", chosen)        # validated against both texts
            if original is None and updated == "":
                updated = None                                  # the only hunk of a new file: the file goes
            _write(file_path, updated)                          # a deleted file comes back with its original text
            note = _hunk_note(relative, chosen)
        if reason.strip():
            note += f"\n    reason given by the user: {reason.strip()[:300]}"
    add_note(services, conversation_id, note)
    forget = getattr(getattr(services, "file_reads", None), "forget", None)
    if forget:
        forget(conversation_id, [str(file_path)])               # it must be read again before the next edit
    with _lock:
        state = _load(services, conversation_id)
    accepted = state["points"].get(_point_key(point), {}).get("accepted", {})
    return _file_entry(file_path, original, root, set(accepted.get(str(file_path), [])))


def reject_all(services: ChatWorkspace, conversation_id: str, checkpoint_id: int | None = None) -> dict:
    """Every file of the restore point back to the original (the point itself stays: it can still be undone)."""
    point = _point(services, conversation_id, checkpoint_id)
    if point is None:
        raise ReviewError("Restore point not found", 404)
    restored = []
    for path, original in _files_of(services, conversation_id, point).items():
        if _read_exact(Path(path)) != original:
            reject(services, conversation_id, path, checkpoint_id=point["id"])
            restored.append(path)
    return {"restored": restored}


def undo_turn(services: ChatWorkspace, conversation_id: str, checkpoint_id: int) -> dict:
    """The restore point applied (as the Undo button): the files go back to before that turn, the agent is told."""
    point = _point(services, conversation_id, checkpoint_id)
    if point is None:
        raise ReviewError("Restore point not found", 404)
    root = _code_root(services, conversation_id)
    restored = services.checkpoints.restore(conversation_id, point["id"])
    services.file_reads.forget(conversation_id, restored)
    listed = ", ".join(_relative(Path(p), root) for p in restored[:12])
    add_note(services, conversation_id,
             f"- UNDID the whole turn \"{str(point.get('label') or '')[:80]}\" (and any later one): these files are back "
             f"to how they were before it: {listed or 'none'}.")
    return {"restored": restored}
