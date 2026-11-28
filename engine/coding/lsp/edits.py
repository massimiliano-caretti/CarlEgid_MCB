"""
Workspace edits: LSP WorkspaceEdit (or new file texts from jedi) -> an EditPlan -> applied atomically.

  plan_from_workspace_edit(edit, encoding, versions)   resolves text edits, create/rename/delete operations in
                                                       memory (nothing touched yet); raises EditPlanError on
                                                       overlapping edits, stale document versions, bad ranges
  plan_from_texts({path: new_text}, renames)           the same from complete new texts (jedi refactoring)
  plan.diff(root)                                      unified preview diff
  apply_plan(plan, ...)                                checks every file is still what the plan was computed on,
                                                       saves the originals in the turn's restore point (one undo
                                                       reverts all the files), writes each file atomically
                                                       (atomic_write) and rolls back the ones already written if a
                                                       later write fails; updates the per-chat file versions
"""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.core.atomic_write import atomic_write
from engine.coding.lsp.protocol import UTF16, units_to_char, uri_to_path

MAX_DIFF_LINES = 200


class EditPlanError(ValueError):
    """The edit cannot be applied safely (overlaps, stale versions, files changed meanwhile...)."""


@dataclass
class FileChange:
    path: Path
    before: str | None          # None: the file does not exist yet
    after: str | None           # None: the file is deleted
    edits: int = 0

    @property
    def kind(self) -> str:
        if self.before is None:
            return "created"
        if self.after is None:
            return "deleted"
        return "modified"


@dataclass
class EditPlan:
    changes: dict[Path, FileChange] = field(default_factory=dict)
    renames: list[tuple[Path, Path]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not any(c.before != c.after for c in self.changes.values())

    def files(self) -> list[Path]:
        return [p for p, c in self.changes.items() if c.before != c.after]

    def edit_count(self) -> int:
        return sum(c.edits for c in self.changes.values())

    def diff(self, root: Path | None = None, max_lines: int = MAX_DIFF_LINES) -> str:
        lines: list[str] = []
        sources = {old: new for old, new in self.renames}
        targets = {new: old for old, new in self.renames}
        for path, change in self.changes.items():
            if change.before == change.after:
                continue
            if change.after is None and path in sources:
                continue                                         # shown with the rename target
            name = _relative(path, root)
            before = (change.before or "").splitlines()
            after = (change.after or "").splitlines()
            source = "/dev/null" if change.before is None else f"a/{name}"
            target = "/dev/null" if change.after is None else f"b/{name}"
            if change.before is None and path in targets:
                old = targets[path]
                old_change = self.changes.get(old)
                before = (old_change.before or "").splitlines() if old_change else []
                source = f"a/{_relative(old, root)}"
                lines.append(f"rename {_relative(old, root)} -> {name}")
                if before == after:
                    continue
            lines += list(difflib.unified_diff(before, after, source, target, lineterm="", n=1))
        if len(lines) > max_lines:
            lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more diff lines)"]
        return "\n".join(lines)


def _relative(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return str(Path(path).resolve().relative_to(Path(root).resolve()))
        except ValueError:
            pass
    return str(path)


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")              # line ends kept as they are
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as exc:
        raise EditPlanError(f"{path.name} is not a UTF-8 text file: it cannot be edited") from exc
    except OSError as exc:
        raise EditPlanError(f"cannot read {path}: {exc}") from exc


_LSP_LINE_END = re.compile(r"\r\n|\n|\r")


def _line_starts(text: str) -> list[tuple[int, str]]:
    """(offset, line text without its end) for every line, line ends as LSP sees them (\\r\\n, \\n, \\r)."""
    # not str.splitlines(): it also breaks on \x0b, \x0c, \x1c-\x1e, \x85, U+2028/U+2029, which LSP does not
    result = []
    offset = 0
    while True:
        end = _LSP_LINE_END.search(text, offset)
        if end is None:
            result.append((offset, text[offset:]))
            return result
        result.append((offset, text[offset:end.start()]))
        offset = end.end()


def _offset(starts: list[tuple[int, str]], position: dict[str, Any], encoding: str) -> int:
    line = int(position.get("line", 0))
    units = int(position.get("character", 0))
    if line < 0:
        raise EditPlanError("edit with a negative line")
    if line >= len(starts):                                       # past the end: clamp to the end of the text
        last_offset, last_text = starts[-1]
        return last_offset + len(last_text)
    base, text = starts[line]
    return base + units_to_char(text, units, encoding)


def apply_text_edits(text: str, edits: list[dict[str, Any]], encoding: str = UTF16) -> str:
    """Applies LSP TextEdits (all relative to the original text) and returns the new text."""
    starts = _line_starts(text)
    spans = []
    for edit in edits:
        rng = edit.get("range") or {}
        begin = _offset(starts, rng.get("start") or {}, encoding)
        end = _offset(starts, rng.get("end") or {}, encoding)
        if end < begin:
            raise EditPlanError("edit with an inverted range")
        spans.append((begin, end, str(edit.get("newText", ""))))
    spans.sort(key=lambda item: (item[0], item[1]))
    for previous, current in zip(spans, spans[1:]):
        if current[0] < previous[1]:
            raise EditPlanError("the server returned overlapping edits")
    for begin, end, new_text in reversed(spans):
        text = text[:begin] + new_text + text[end:]
    return text


class _Workspace:
    """Virtual file system for planning: original disk content, current planned content."""

    def __init__(self):
        self.original: dict[Path, str | None] = {}
        self.current: dict[Path, str | None] = {}
        self.edits: dict[Path, int] = {}
        self.renames: list[tuple[Path, Path]] = []

    def _load(self, path: Path) -> None:
        if path not in self.original:
            self.original[path] = _read(path)
            self.current[path] = self.original[path]

    def text(self, path: Path) -> str | None:
        self._load(path)
        return self.current[path]

    def set(self, path: Path, text: str | None, edits: int = 0) -> None:
        self._load(path)
        self.current[path] = text
        self.edits[path] = self.edits.get(path, 0) + edits

    def plan(self) -> EditPlan:
        plan = EditPlan(renames=list(self.renames))
        for path in self.original:
            plan.changes[path] = FileChange(path, self.original[path], self.current[path], self.edits.get(path, 0))
        return plan


def _resolve(path: Path) -> Path:
    return Path(os.path.realpath(path))


def plan_from_workspace_edit(edit: dict[str, Any] | None, encoding: str = UTF16,
                             versions: Callable[[Path], int | None] | None = None) -> EditPlan:
    if not edit:
        return EditPlan()
    workspace = _Workspace()

    def text_edits(path: Path, edits: list[dict], version: int | None = None) -> None:
        if version is not None and versions is not None:
            known = versions(path)
            if known is not None and known != version:
                raise EditPlanError(f"the edit was computed on another version of {path.name} (stale): try again")
        current = workspace.text(path)
        if current is None:
            raise EditPlanError(f"the edit changes a file that does not exist: {path}")
        workspace.set(path, apply_text_edits(current, edits, encoding), len(edits))

    document_changes = edit.get("documentChanges")
    if document_changes:
        for change in document_changes:
            kind = change.get("kind")
            if kind == "create":
                path = _resolve(uri_to_path(change["uri"]))
                options = change.get("options") or {}
                if workspace.text(path) is not None:
                    if options.get("ignoreIfExists"):
                        continue
                    if not options.get("overwrite"):
                        raise EditPlanError(f"the edit creates {path.name}, which already exists")
                workspace.set(path, "")
            elif kind == "rename":
                old, new = _resolve(uri_to_path(change["oldUri"])), _resolve(uri_to_path(change["newUri"]))
                options = change.get("options") or {}
                content = workspace.text(old)
                if content is None:
                    raise EditPlanError(f"the edit renames {old.name}, which does not exist")
                if workspace.text(new) is not None:
                    if options.get("ignoreIfExists"):
                        continue
                    if not options.get("overwrite"):
                        raise EditPlanError(f"the edit renames {old.name} to {new.name}, which already exists")
                workspace.set(new, content)
                workspace.set(old, None)
                workspace.renames.append((old, new))
            elif kind == "delete":
                path = _resolve(uri_to_path(change["uri"]))
                if workspace.text(path) is None:
                    if (change.get("options") or {}).get("ignoreIfNotExists"):
                        continue
                    raise EditPlanError(f"the edit deletes {path.name}, which does not exist")
                if path.is_dir():
                    raise EditPlanError("the edit deletes a folder: not supported")
                workspace.set(path, None)
            else:
                document = change.get("textDocument") or {}
                text_edits(_resolve(uri_to_path(document["uri"])), list(change.get("edits") or []), document.get("version"))
    else:
        for uri, edits in (edit.get("changes") or {}).items():
            text_edits(_resolve(uri_to_path(uri)), list(edits or []))
    return workspace.plan()


def plan_from_texts(new_texts: dict[Path, str], renames: list[tuple[Path, Path]] | None = None) -> EditPlan:
    """Plan from complete new file texts (paths of the renamed files: their NEW path) and file renames."""
    workspace = _Workspace()
    for old, new in renames or []:
        old, new = _resolve(old), _resolve(new)
        content = workspace.text(old)
        if content is None:
            raise EditPlanError(f"cannot rename {old.name}: it does not exist")
        if workspace.text(new) is not None:
            raise EditPlanError(f"cannot rename {old.name} to {new.name}: it already exists")
        workspace.set(new, content)
        workspace.set(old, None)
        workspace.renames.append((old, new))
    for path, text in new_texts.items():
        path = _resolve(path)
        before = workspace.text(path)
        if before != text:
            workspace.set(path, text, 1)
    return workspace.plan()


def add_file_rename(plan: EditPlan, old: Path, new: Path) -> EditPlan:
    """The plan plus the rename old -> new (applied after the plan's text edits of `old`)."""
    old, new = _resolve(old), _resolve(new)
    change = plan.changes.get(old)
    content = change.after if change is not None else _read(old)
    before = change.before if change is not None else content
    if content is None:
        raise EditPlanError(f"cannot move {old.name}: it does not exist")
    if new in plan.changes or new.exists():
        raise EditPlanError(f"cannot move {old.name} to {new}: the destination already exists")
    changes = dict(plan.changes)
    changes[old] = FileChange(old, before, None, change.edits if change is not None else 0)
    changes[new] = FileChange(new, None, content)
    return EditPlan(changes=changes, renames=plan.renames + [(old, new)])


def merge_plans(first: EditPlan, second: EditPlan) -> EditPlan:
    """second applied on top of first (second must have been computed on first's result for shared files)."""
    merged = EditPlan(changes=dict(first.changes), renames=first.renames + second.renames)
    for path, change in second.changes.items():
        if path in merged.changes:
            previous = merged.changes[path]
            merged.changes[path] = FileChange(path, previous.before, change.after, previous.edits + change.edits)
        else:
            merged.changes[path] = change
    return merged


# --------------------------------------------------------------------------- #
# Applying
# --------------------------------------------------------------------------- #

def check_unchanged(plan: EditPlan) -> None:
    """Every file must still have the content the plan was computed on."""
    for path, change in plan.changes.items():
        if change.before == change.after:
            continue
        current = _read(path)
        if current != change.before:
            raise EditPlanError(f"{path.name} changed on disk while the refactor was prepared: read it again and retry")


def apply_plan(plan: EditPlan, *, record_original: Callable[[Path, bytes | None], None] | None = None,
               record_version: Callable[[Path, bytes], None] | None = None,
               forget: Callable[[list[Path]], None] | None = None) -> list[Path]:
    """
    Writes the plan (all files or none: on a failure the files already written are put back). Returns the changed
    paths. record_original(path, original bytes|None) is called for every file BEFORE anything is written (restore point).
    """
    check_unchanged(plan)
    changed = [c for c in plan.changes.values() if c.before != c.after]
    for change in changed:
        if change.after is not None and change.before is not None:
            from engine.core.atomic_write import replace_problem
            problem = replace_problem(change.path)
            if problem:
                raise EditPlanError(problem)
    if record_original is not None:
        for change in changed:
            # the exact bytes (the text was read as UTF-8 with its line ends untouched): checkpoints store bytes
            record_original(change.path, change.before.encode("utf-8") if change.before is not None else None)
    done: list[FileChange] = []
    try:
        for change in changed:
            if change.after is None:
                change.path.unlink(missing_ok=True)
            else:
                change.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(change.path, change.after.encode("utf-8"))
            done.append(change)
    except OSError as exc:
        stuck = []
        for change in reversed(done):                            # roll back what was already written
            try:
                if change.before is None:
                    change.path.unlink(missing_ok=True)
                else:
                    change.path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(change.path, change.before.encode("utf-8"))
            except OSError:
                stuck.append(change.path.name)
        failed = Path(getattr(exc, 'filename', '') or '?').name
        if stuck:                                                # never "no file was changed" when some still are
            raise EditPlanError(f"writing {failed} failed ({exc}) and {len(stuck)} file(s) could not be restored: "
                                f"{', '.join(stuck)}; use undo to restore them") from exc
        raise EditPlanError(f"writing {failed} failed ({exc}): no file was changed") from exc
    deleted = [c.path for c in done if c.after is None]
    if record_version is not None:
        for change in done:
            if change.after is not None:
                record_version(change.path, change.after.encode("utf-8"))
    if forget is not None and deleted:
        forget(deleted)
    return [c.path for c in done]
