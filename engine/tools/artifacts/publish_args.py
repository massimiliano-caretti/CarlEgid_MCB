"""
The arguments of artifact_publish as a small local model writes them (docs/ARTIFACTS.md §6), read leniently:

  kind_of(value)               "spreadsheet", "foglio di calcolo", "Tabella", "presentazione"... -> a kind, else None
  files_of(value)              a list of {path, content}, a dict {path: content}, one {path, content} object -> a list
  with_entry(files, content, kind)
                               `content` as the kind's entry file (index.html, index.md, sheet.json...): every kind
                               reads its simple source there (a CSV for a sheet, 'chart:' lines + CSV for a dashboard)
  apply_edits(edits, read, given)
                               partial changes [{path?, old, new}]: each `old` must be found exactly once in the file
                               (the entry file when no path); (files, "") or ([], the reason with the nearest line)
"""

from __future__ import annotations

import difflib
from typing import Any, Callable

from engine.assistant.artifacts.store import ENTRY_HTML, KINDS

# Words a model puts in `kind` instead of the kind's name (lower-cased; the rest goes through the guess of the words)
KIND_SYNONYMS = {
    "foglio di calcolo": "spreadsheet", "foglio": "spreadsheet", "tabella": "spreadsheet", "excel": "spreadsheet",
    "sheet": "spreadsheet", "table": "spreadsheet", "csv": "spreadsheet", "xlsx": "spreadsheet",
    "documento": "document", "doc": "document", "docx": "document", "markdown": "document", "md": "document",
    "text": "document", "testo": "document", "presentazione": "slides", "slide": "slides", "deck": "slides",
    "presentation": "slides", "pptx": "slides", "cruscotto": "dashboard", "grafico": "dashboard", "chart": "dashboard",
    "data": "dashboard", "lavagna": "whiteboard", "board": "whiteboard", "diagramma": "mermaid", "diagram": "mermaid",
    "flowchart": "mermaid", "image": "svg", "immagine": "svg", "logo": "svg", "codice": "code", "snippet": "code",
    "pagina": "page", "html": "page", "web": "page", "jsx": "react", "app": "react", "component": "react",
    "componente": "react", "lista": "tracker", "list": "tracker", "elenco": "tracker", "checklist": "tracker",
    "todo": "tracker", "to-do": "tracker", "to do": "tracker",
}
MAX_EDITS = 50


def kind_of(value: Any) -> str | None:
    """The kind `value` names (a kind, a synonym, words of the 8 languages), None when it names none."""
    text = " ".join(str(value or "").strip().lower().replace("_", " ").split())
    if not text:
        return None
    if text in KINDS:
        return text
    if text in KIND_SYNONYMS:
        return KIND_SYNONYMS[text]
    from engine.assistant.artifacts.turn_intent import guess_kind
    return guess_kind(text, lists=True)              # a kind the model wrote: "lista di controllo" is a tracker


def files_of(value: Any) -> list[dict]:
    """The files argument as a list of {path, content} dicts, whatever shape the model gave it."""
    if isinstance(value, dict):
        if "path" in value or "from" in value:
            return [dict(value)]
        return [{"path": str(path), "content": content} for path, content in value.items()]
    if not isinstance(value, list):
        return []
    files = []
    for item in value:
        if isinstance(item, dict) and ("path" in item or "from" in item):     # "from": a picture of the chat
            files.append(dict(item))
        elif isinstance(item, dict) and len(item) == 1:           # [{"index.md": "..."}]
            (path, content), = item.items()
            files.append({"path": str(path), "content": content})
    return files


def with_entry(files: list, content: Any, kind: str) -> list:
    """`content` as the entry file of the kind: it replaces an entry given in files too."""
    if content is None:
        return files
    from engine.assistant.artifacts import kinds           # lazy: the kinds load only when an artifact is made
    found = kinds.kind(kind)
    entry = found.entry if found is not None and found.entry else ENTRY_HTML
    return [item for item in files if item.get("path") != entry] + [{"path": entry, "content": str(content)}]


def _nearest(text: str, old: str) -> str:
    """The line of `text` closest to the first line of `old` (cut to 120 characters), "" when none is close."""
    probe = next((line.strip() for line in old.splitlines() if line.strip()), "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found = difflib.get_close_matches(probe, lines, n=1, cutoff=0.4) if probe and lines else []
    return found[0][:120] if found else ""


def apply_edits(edits: Any, read: Callable[[str | None], tuple[str, str]], given: list[dict]) -> tuple[list, str]:
    """
    edits [{path?, old, new}] applied in order; read(path) -> (path, text) of the current version (the entry file for
    None); a file also given in `given` is edited there. (changed files, "") or ([], why it could not be applied).
    """
    if not isinstance(edits, list) or not edits:
        return [], "edits must be a list of {old, new}"
    if len(edits) > MAX_EDITS:
        return [], f"at most {MAX_EDITS} edits in one call"
    texts: dict[str, str] = {}
    for item in given:
        if isinstance(item.get("content"), str):
            texts[str(item["path"])] = item["content"]
    for number, edit in enumerate(edits, 1):
        if not isinstance(edit, dict) or not isinstance(edit.get("old"), str) or edit.get("new") is None:
            return [], f"edit {number}: give old (the exact text to change) and new"
        path = str(edit.get("path") or "").strip() or None
        if path is None or path not in texts:
            path, current = read(path)
            texts.setdefault(path, current)
        text, old, new = texts[path], edit["old"], str(edit["new"])
        count = text.count(old) if old else 0
        if count == 0 and old.strip() and text.count(old.strip()) == 1:
            old, count = old.strip(), 1                    # the model's own leading / trailing spaces
        if count == 1:
            texts[path] = text.replace(old, new, 1)
            continue
        if count > 1:
            return [], f"edit {number}: the old text is found {count} times in {path}: add the words around it"
        near = _nearest(text, old)
        hint = f'; the nearest line is: "{near}"' if near else ""
        return [], f"edit {number}: the old text is not in {path} (copy it exactly){hint}"
    return [{"path": path, "content": text} for path, text in texts.items()], ""


def sorted_changes(arguments: dict) -> dict:
    """The call with what a small model puts in the wrong place moved where it belongs: op objects given as `edits`
    join `ops`, an empty edit ({"old": "", "new": ""}) is dropped (and `edits` with it when nothing is left)."""
    edits = arguments.get("edits")
    if not isinstance(edits, list):
        return arguments
    moved = [item for item in edits if isinstance(item, dict) and "op" in item and not item.get("old")]
    kept = [item for item in edits if item not in moved and not (isinstance(item, dict) and not item.get("old")
                                                                  and not item.get("new"))]
    if len(kept) == len(edits):
        return arguments
    ops = arguments.get("ops") if isinstance(arguments.get("ops"), list) else []
    return {**arguments, "edits": kept or None, "ops": ops + moved if (ops or moved) else arguments.get("ops")}
