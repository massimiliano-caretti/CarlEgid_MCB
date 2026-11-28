"""
Editor context (VS Code, JetBrains IDEs): what the user is looking at.

The extension integrations/vscode-carlegid (and the JetBrains plugin integrations/jetbrains-carlegid) sends,
whenever it changes, the active file, the selection, the visible lines, the errors reported by the editor and the
open files; "editor" names the IDE (empty: VS Code, the clients that predate the field).
VS Code also pushes, when the diagnostics of files change, those files' diagnostics with the hash of each document's
text ("file_diagnostics"; "pushes_file_diagnostics" says it does): the store keeps the newest entry per path, which
the edit tools read right after a write (engine/coding/analysis/edit_lsp.py).
CarlEgid uses it in programming requests ("this function", "the error
I see") and with the editor_context tool. The context is valid only while recent.
"""

from __future__ import annotations

import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FRESH_FOR_S = 15 * 60
MAX_SELECTION_CHARS = 4000
MAX_DIAGNOSTICS = 25
MAX_EDITOR_NAME = 40
MAX_PUSHED_FILES = 10                # files of one push
MAX_FILE_DIAGNOSTICS = 50            # diagnostics kept per pushed file
MAX_KEPT_FILES = 64                  # pushed files remembered per user (the least recently pushed go first)


@dataclass
class EditorContext:
    workspace: str = ""
    file: str = ""
    language: str = ""
    selection: dict[str, Any] = field(default_factory=dict)       # {start_line, end_line, text}
    visible: dict[str, Any] = field(default_factory=dict)         # {start_line, end_line}
    diagnostics: list[dict[str, Any]] = field(default_factory=list)  # [{file, line, severity, message}]
    open_files: list[str] = field(default_factory=list)
    editor: str = ""                                               # e.g. "PyCharm"; empty = VS Code
    pushes_file_diagnostics: bool = False                          # the extension pushes file_diagnostics
    received_at: float = field(default_factory=time.time)

    @property
    def fresh(self) -> bool:
        return time.time() - self.received_at < FRESH_FOR_S

    @property
    def editor_name(self) -> str:
        """The IDE named by the client, reduced to a short plain name (it goes into the prompt)."""
        name = re.sub(r"[^\w .+#-]", "", str(self.editor or ""))[:MAX_EDITOR_NAME].strip()
        return name or "VS Code"

    def shows(self, path: str) -> bool:
        """The editor has this file open (active or in a tab); `path` absolute and real."""
        names = [self.file, *self.open_files]
        workspace = self.real(self.workspace) if self.workspace else ""
        for name in names:
            if not name:
                continue
            full = name if os.path.isabs(name) or not workspace else os.path.join(workspace, name)
            if self.real(full) == path:
                return True
        return False

    def real(self, path: str) -> str:
        """A path as it really is on disk: the editor may name the project through a link (live 2026-11-06, chat
        00000000: VS Code opened it through the Desktop link "Scrivania/ PYTHON CODE", whose name begins with a space,
        and the model dropped the space: three calls on a folder that does not exist)."""
        text = str(path or "")
        if not text:
            return text
        root = self.workspace
        real_root = os.path.realpath(root) if root and os.path.isdir(root) else root
        if root and real_root != root and (text == root or text.startswith(root.rstrip("/") + "/")):
            return real_root + text[len(root.rstrip("/")):] if text != root else real_root
        return os.path.realpath(text) if os.path.exists(text) else text

    def describe(self) -> str:
        lines = [f"## What the user is looking at in {self.editor_name}"]
        if self.workspace:
            lines.append(f"- Project open in the editor: {self.real(self.workspace)}")
        if self.file:
            visible = (f" (visible lines {self.visible.get('start_line')}-{self.visible.get('end_line')})"
                       if self.visible else "")
            lines.append(f"- Active file: {self.real(self.file)} [{self.language}]{visible}")
        text = (self.selection or {}).get("text") or ""
        if text.strip():
            lines.append(f"- Selection (lines {self.selection.get('start_line')}-{self.selection.get('end_line')}):\n"
                         f"```{self.language}\n{text[:MAX_SELECTION_CHARS]}\n```")
        if self.diagnostics:
            lines.append("- Problems reported by the editor:")
            lines += [f"  - {self.real(d.get('file', ''))}:{d.get('line')}: [{d.get('severity')}] {d.get('message', '')[:200]}"
                      for d in self.diagnostics[:MAX_DIAGNOSTICS]]
        if self.open_files:
            lines.append("- Other open files: " + ", ".join(self.real(item) for item in self.open_files[:15]))
        return "\n".join(lines)


def same_project(editor: Any, project_root: Any) -> bool:
    """False when the editor shows another project than the open one (its note would send the model there)."""
    workspace = str(getattr(editor, "workspace", "") or "")
    if not workspace or not project_root:
        return True
    open_project, shown = Path(project_root).resolve(), Path(workspace).resolve()
    return shown == open_project or shown in open_project.parents or open_project in shown.parents


MAX_PATH_CHARS = 1000
MAX_OPEN_FILES = 50


def _text(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _lines(value: Any) -> dict[str, Any]:
    """{start_line, end_line[, text]} of a selection / visible range; anything else is dropped."""
    if not isinstance(value, dict):
        return {}
    cleaned = {key: value[key] for key in ("start_line", "end_line")
               if isinstance(value.get(key), int) and not isinstance(value.get(key), bool)}
    if isinstance(value.get("text"), str):
        cleaned["text"] = value["text"][:MAX_SELECTION_CHARS]
    return cleaned


def clean_fields(data: Any) -> dict[str, Any]:
    """
    The fields of a context sent by an editor, typed and bounded: the context goes into the prompt, so a client with a
    bug (a number for a path, a string for the selection, a huge list) must never break the turn that reads it.
    """
    data = data if isinstance(data, dict) else {}
    diagnostics = []
    for item in data.get("diagnostics") if isinstance(data.get("diagnostics"), list) else []:
        if isinstance(item, dict):
            line = item.get("line")
            diagnostics.append({"file": _text(item.get("file"), MAX_PATH_CHARS),
                                "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
                                "severity": _text(item.get("severity"), 20), "message": _text(item.get("message"), 1000)})
        if len(diagnostics) >= MAX_DIAGNOSTICS:
            break
    open_files = [name[:MAX_PATH_CHARS] for name in (data.get("open_files") if isinstance(data.get("open_files"), list)
                                                     else []) if isinstance(name, str)][:MAX_OPEN_FILES]
    return {"workspace": _text(data.get("workspace"), MAX_PATH_CHARS), "file": _text(data.get("file"), MAX_PATH_CHARS),
            "language": _text(data.get("language"), 64), "selection": _lines(data.get("selection")),
            "visible": _lines(data.get("visible")), "diagnostics": diagnostics, "open_files": open_files,
            "editor": _text(data.get("editor"), MAX_EDITOR_NAME * 2),
            "pushes_file_diagnostics": data.get("pushes_file_diagnostics") is True}


@dataclass
class FileDiagnostics:
    """The editor's diagnostics of one file as pushed: the sha1 of the text they describe, items {line, severity,
    code, message}, the monotonic time of arrival."""
    hash: str
    items: list[dict[str, Any]]
    received_at: float


def clean_file_diagnostics(data: Any) -> dict[str, FileDiagnostics]:
    """The pushed per-file diagnostics of a context (real path -> entry), typed and bounded; entries without a hash
    (a document with unsaved changes) are dropped: they describe no content on disk."""
    entries = data.get("file_diagnostics") if isinstance(data, dict) else None
    result: dict[str, FileDiagnostics] = {}
    now = time.monotonic()
    for entry in (entries if isinstance(entries, list) else [])[:MAX_PUSHED_FILES]:
        if not isinstance(entry, dict) or not _text(entry.get("file"), MAX_PATH_CHARS) or not _text(entry.get("hash"), 64):
            continue
        items = []
        for item in entry.get("diagnostics") if isinstance(entry.get("diagnostics"), list) else []:
            line = item.get("line") if isinstance(item, dict) else None
            if isinstance(line, int) and not isinstance(line, bool):
                items.append({"line": line, "severity": _text(item.get("severity"), 20),
                              "code": str(item.get("code") or "")[:80], "message": _text(item.get("message"), 1000)})
            if len(items) >= MAX_FILE_DIAGNOSTICS:
                break
        result[os.path.realpath(entry["file"])] = FileDiagnostics(entry["hash"], items, now)
    return result


class EditorContextStore:
    """Last editor context per user (in memory: it is a momentary state)."""

    def __init__(self):
        self._contexts: dict[str | None, EditorContext] = {}
        self._files: dict[str | None, OrderedDict[str, FileDiagnostics]] = {}

    def update(self, user_id: str | None, data: dict[str, Any]) -> EditorContext:
        context = EditorContext(**clean_fields(data))
        self._contexts[user_id] = context
        pushed = clean_file_diagnostics(data)
        if pushed:
            files = self._files.setdefault(user_id, OrderedDict())
            for path, entry in pushed.items():
                files[path] = entry
                files.move_to_end(path)
            while len(files) > MAX_KEPT_FILES:
                files.popitem(last=False)
        return context

    def file_diagnostics(self, user_id: str | None, path: str) -> FileDiagnostics | None:
        """The newest pushed diagnostics of the file (`path` real), None when the editor never pushed it."""
        return self._files.get(user_id, {}).get(path)

    def current(self, user_id: str | None) -> EditorContext | None:
        context = self._contexts.get(user_id)
        return context if context and context.fresh else None
