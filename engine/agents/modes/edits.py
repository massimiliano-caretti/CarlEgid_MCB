"""
One definition of "this tool call changed files" (agent loop, review evidence, verification, attempts, task store).

  FILE_CHANGING_TOOLS   tools that may write project files (checked BEFORE a call runs: baseline, snapshots)
  is_file_change()      a finished call changed files: any successful call whose result carries `edit_texts`
                        (path, before, after) or a non-empty `changed_files`, plus the single-path edit tools
  changed_paths()       the files a finished call changed: from the result first, else the "path" argument

A refactor in preview mode writes nothing (changed_files empty): it is not an edit.
"""

from __future__ import annotations

from pathlib import Path

# Tools that rewrite the file named by their "path" argument
PATH_EDIT_TOOLS = frozenset({"edit_file", "multi_edit", "write_file", "replace_symbol"})
# Every tool that may change project files (refactor and apply_patch report their files in result.changed_files)
FILE_CHANGING_TOOLS = PATH_EDIT_TOOLS | {"refactor", "apply_patch"}
# edit_notebook reports its writes in result.edit_texts (its "read" action changes nothing)
FILE_CHANGING_TOOLS |= {"edit_notebook"}


def may_change_files(name: str) -> bool:
    """Before the call runs: the tool may write files (snapshots and baseline must be taken first)."""
    return name in FILE_CHANGING_TOOLS


def is_file_change(name: str, result) -> bool:
    """After the call: it succeeded and changed at least one file."""
    if result is None or not getattr(result, "ok", False):
        return False
    if getattr(result, "edit_texts", None) or getattr(result, "changed_files", None):
        return True
    return name in PATH_EDIT_TOOLS


def changed_paths(name: str, arguments: dict | None, result) -> list[Path]:
    """Files changed by a successful call, as given (absolute from the result, or the raw "path" argument)."""
    if not is_file_change(name, result):
        return []
    changed = getattr(result, "changed_files", None)
    if changed:
        return [Path(p) for p in changed]
    edit = getattr(result, "edit_texts", None)
    if edit and isinstance(edit, (tuple, list)) and edit[0]:
        return [Path(edit[0])]
    raw = str((arguments or {}).get("path") or "").strip() if isinstance(arguments, dict) else ""
    return [Path(raw)] if raw else []
