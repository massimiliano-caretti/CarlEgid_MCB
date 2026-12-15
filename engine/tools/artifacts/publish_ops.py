"""
The kind-aware edit operations of artifact_publish (engine/assistant/artifacts/edits): `ops` (and `cells`, or what a
small model writes beside them: slides, section, theme) applied on the artifact's current version.

    files, problem = ops_files(service, viewer, record, arguments, given)
        files    the changed source files to publish (on top of `given`, the call's own files)
        problem  "" or the one short line the model reads ("op 2 (delete): there is no slide 7 (the deck has 4)")
    before = before_texts(service, viewer, record, files, version)    # the files' text before the publish
    note = changes_note(before, files, merged_with)                    # "What changed: index.html: lines 12-14..."
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts import edits
from engine.assistant.artifacts.edits.change_report import report
from engine.assistant.artifacts.service import MAX_SOURCE_CHARS


def ops_files(service: Any, viewer: Any, record: dict, arguments: dict, given: list[dict]) -> tuple[list[dict], str]:
    """(the files with the ops applied, "") or ([], why); `given` files of the call win over the stored ones."""
    kind = record.get("kind") or "page"
    try:
        ops, cells = edits.ops_from(arguments), edits.cells_of(arguments)
        listing = service.files(record["id"], viewer)
        paths = edits.source_paths(kind, [entry["path"] for entry in listing["files"]])
        if kind in edits.KINDS and not paths:
            return [], f"this {kind} has no source file the ops can change: give content"
        texts = {item["path"]: item["content"] for item in given if isinstance(item.get("content"), str)}
        for path in paths:
            if path not in texts:
                found = service.read(record["id"], viewer, path=path, limit=MAX_SOURCE_CHARS)
                texts[path] = found.get("content") if isinstance(found.get("content"), str) else ""
        changed = edits.apply(kind, texts, ops, cells)
    except edits.Problem as problem:
        return [], str(problem)
    if all(_same(kind, path, texts.get(path, ""), item["content"]) for item in changed for path in [item["path"]]):
        if kind in edits.SOURCE_KINDS or kind == "notebook":
            return [], "these ops change nothing: give the new text of what the message asks to change"
        return [], ("these ops change nothing (an empty column or row at the end is not a change): write the new "
                    "values too (cells for a sheet), or the ops that change what the message asks")
    touched = {item["path"] for item in changed}
    return [item for item in given if item.get("path") not in touched] + changed, ""


def before_texts(service: Any, viewer: Any, record: dict, files: list[dict], version: int) -> dict[str, str]:
    """{path: text} at `version` of the text files a publish changes (what change_report compares with)."""
    listing = {entry["path"] for entry in service.files(record["id"], viewer, version)["files"]}
    found = {}
    for item in files:
        path = item.get("path")
        if path in listing and path not in found:
            read = service.read(record["id"], viewer, path=path, version=version, limit=MAX_SOURCE_CHARS)
            if isinstance(read.get("content"), str) and not read.get("truncated"):
                found[path] = read["content"]
    return found


def changes_note(before: dict[str, str], files: list[dict], merged_with: int | None) -> str:
    """The lines of the tool result that say what the publish changed (the model checks its own change)."""
    lines = report(before, files)
    if merged_with:
        lines.append(f"Merged with version {merged_with}, saved meanwhile by the user: their changes are kept too.")
    return ("\nWhat changed: " + "; ".join(lines)) if lines else ""


def _same(kind: str, path: str, before: str, after: str) -> bool:
    """True when the new text of a source file says what the old one did (JSON compared as data, a deck as it reads)."""
    import json

    if path.endswith(".json"):
        try:
            if kind == "spreadsheet":
                from engine.assistant.artifacts.kinds import sheet_model
                return sheet_model.load(before) == sheet_model.load(after)
            return json.loads(before or "{}") == json.loads(after or "{}")
        except ValueError:
            return False
    if kind == "slides":
        from engine.assistant.artifacts.kinds import slides_model
        return slides_model.deck_markdown(slides_model.read({path: before})) == after
    return before.strip() == after.strip()


def slide_edits(service: Any, viewer: Any, record: dict, changes: Any, given: list[dict], problem: str) -> tuple[list, str]:
    """`edits` of a deck whose old texts are slides as the note shows them, applied as replace ops (with the call's
    other files); else ([], the edits' own problem)."""
    from engine.assistant.artifacts.edits import slides_ops

    texts = {item["path"]: item["content"] for item in given if isinstance(item.get("content"), str)}
    listing = service.files(record["id"], viewer)
    for path in edits.source_paths("slides", [entry["path"] for entry in listing["files"]]):
        if path not in texts:
            texts[path] = service.read(record["id"], viewer, path=path, limit=MAX_SOURCE_CHARS).get("content") or ""
    ops = slides_ops.edits_as_ops(texts, changes)
    if not ops:
        return [], problem
    try:
        changed = edits.apply("slides", texts, ops)
    except edits.Problem as error:
        return [], str(error)
    touched = {item["path"] for item in changed}
    return [item for item in given if item.get("path") not in touched] + changed, ""
