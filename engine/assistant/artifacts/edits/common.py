"""
The shared reading of an edit operation as a small local model writes it (docs/ARTIFACTS.md §6 "Edit operations").

  op(item)        {"op", "at", "to", "text", ...the other keys} with the model's synonyms folded in: "n" / "slide" /
                  "index" / "position" / "cell" / "heading" / "section" / "item" -> at, "markdown" / "content" /
                  "value" / "new" / "line" -> text; an op name in another word (insert -> add, update / edit / set
                  -> replace, remove -> delete) or Italian (aggiungi, sostituisci, elimina, sposta...)
  ops_of(value)   a list of ops from a list, one op object, or None
  number(value)   a 1-based position from 3, "3", "slide 3", "#3"; None otherwise
  Problem         the short reason an op cannot be applied: "op 2 (delete): there is no slide 7 (the deck has 4)"
"""

from __future__ import annotations

import re
from typing import Any

MAX_OPS = 60
AT_KEYS = ("at", "n", "slide", "index", "position", "number", "cell", "range", "heading", "section", "item", "row",
           "column", "chart", "target", "after", "where")
TEXT_KEYS = ("text", "markdown", "content", "value", "new", "line", "lines", "body", "title_text")
OP_NAMES = {
    "add": "add", "insert": "add", "append": "add", "new": "add", "create": "add", "aggiungi": "add",
    "inserisci": "add", "add_after": "add", "insert_after": "add",
    "replace": "replace", "update": "replace", "edit": "replace", "change": "replace", "modify": "replace",
    "rewrite": "replace", "sostituisci": "replace", "modifica": "replace", "cambia": "replace", "riscrivi": "replace",
    "set": "set", "write": "set", "imposta": "set",
    "delete": "delete", "remove": "delete", "drop": "delete", "elimina": "delete", "rimuovi": "delete",
    "togli": "delete", "cancella": "delete",
    "move": "move", "sposta": "move", "reorder": "move",
    "theme": "theme", "tema": "theme", "accent": "theme",
    "notes": "notes", "note": "notes", "speaker_notes": "notes", "note_del_relatore": "notes",
    "layout": "layout",
    "rename": "rename", "rinomina": "rename", "title": "rename", "titolo": "rename",
    "color": "color", "colour": "color", "colore": "color",
    "insert_row": "insert_row", "add_row": "add_row", "append_row": "add_row", "delete_row": "delete_row",
    "remove_row": "delete_row", "insert_column": "insert_column", "add_column": "insert_column",
    "delete_column": "delete_column", "remove_column": "delete_column", "chart": "chart", "add_chart": "add",
    "format": "format", "formato": "format", "sort": "sort", "ordina": "sort",
}


class Problem(ValueError):
    """An op that cannot be applied: its message is the short line the model reads."""


def op(item: Any) -> dict[str, Any]:
    """The op with its synonyms folded in (a copy); a non-object is an op of its own name ("delete")."""
    if isinstance(item, str):
        item = {"op": item}
    if not isinstance(item, dict):
        return {"op": ""}
    out = {str(key).strip().lower(): value for key, value in item.items()}
    name = str(out.get("op") or out.get("action") or out.get("type_of_change") or "").strip().lower()
    name = name.replace("-", "_").replace(" ", "_")
    out["op"] = OP_NAMES.get(name, name)
    if out.get("at") is None:
        out["at"] = next((out[key] for key in AT_KEYS if out.get(key) not in (None, "")), None)
    if out.get("text") is None:
        found = next((out[key] for key in TEXT_KEYS if out.get(key) is not None), None)
        out["text"] = "\n".join(map(str, found)) if isinstance(found, list) else found
    if isinstance(out.get("text"), (int, float)) and not isinstance(out.get("text"), bool):
        out["text"] = str(out["text"])
    return out


def ops_of(value: Any) -> list[dict[str, Any]]:
    """The ops given: a list, one op object, or none ([])."""
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise Problem("ops must be a list of {op, at, text}")
    if len(value) > MAX_OPS:
        raise Problem(f"at most {MAX_OPS} ops in one call")
    return [op(item) for item in value]


def number(value: Any) -> int | None:
    """A 1-based position from 3, "3", "slide 3", "#3", "n. 3"; None when it names none."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    found = re.search(r"-?\d+", str(value or ""))
    return int(found.group()) if found else None


def text_of(item: dict[str, Any], what: str = "text") -> str:
    """The op's text, refused when missing."""
    value = item.get("text")
    if value is None or (isinstance(value, str) and not value.strip()):
        head = f"{label(item['_n'], item)}: " if item.get("_n") else ""
        raise Problem(f"{head}give {what} (the new content) in text")
    return str(value)


def label(index: int, item: dict[str, Any]) -> str:
    """'op 2 (delete)': the head of a problem's line."""
    return f"op {index} ({item.get('op') or '?'})"
