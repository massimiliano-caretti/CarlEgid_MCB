"""
The scope of a change to the open artifact (the owner, 2026-11-16: "never lose a part"): what the user's message did
not ask is kept, deterministically, whatever the local model publishes (measured live: "accorcia la sezione Luce"
published as a delete op of that section; "riscrivi l'introduzione" rewrote the other sections too).

    problem = refused_ops(ops, message)        # "" or why a delete op the message never asked is refused
    files   = kept_sections(kind, before, files, message)
                                               # a document: the sections the message does not name keep their
                                               # text (only when it names some and asks nothing of the whole)

The model reads the refusal and publishes again (replace with the shorter text, for one); the sections it rewrote
beyond the request come back from the version it edited.
"""

from __future__ import annotations

import re
from typing import Any

DELETE = re.compile(r"\b(?:elimin|cancell|togli|rimuov|lev[ai]\b|scarta|delet|remov|drop|erase|supprim|borr|entfern|"
                    r"lösch|удал)\w*", re.I)
EVERYTHING = re.compile(r"\b(?:tutt[oaei]|intero|intera|ogni|ciascun\w*|all|whole|entire|every|each|everything|"
                        r"anche|also|resto|rest)\b", re.I)
INTRO = re.compile(r"\b(?:introduzione|intro|introduction|apertura|premessa|incipit|primo\s+paragrafo|first\s+paragraph)\b",
                   re.I)


def refused_ops(ops: list[dict[str, Any]], message: str) -> str:
    """Why the ops cannot be published ("" when they can): a delete the message never asked for."""
    if not message or DELETE.search(message):
        return ""
    deleting = [item for item in ops if str(item.get("op") or "") in ("delete", "delete_row", "delete_column")]
    if not deleting:
        return ""
    return ("the message asks no deletion, so op {n} (delete) is refused: to shorten or rewrite something use replace "
            "with its new text").format(n=deleting[0].get("_n") or 1)


def _named(message: str, headings: list[str]) -> set[str]:
    from engine.assistant.artifacts.plans.words import stem_match

    words = re.findall(r"[\wÀ-ÿ']{3,}", message.lower())
    named = set()
    for heading in headings:
        if heading.lower() in message.lower() or any(stem_match(word, [heading]) for word in words):
            named.add(heading)
    return named


def kept_sections(kind: str, before: dict[str, str], files: list[dict], message: str) -> list[dict]:
    """The document's files with the sections the message does not name restored from `before` (see the module doc)."""
    from engine.assistant.artifacts.edits import doc_ops

    if kind != "document" or not message:
        return files
    entry = next((item for item in files if item.get("path") == doc_ops.ENTRY and isinstance(item.get("content"), str)),
                 None)
    old_text = before.get(doc_ops.ENTRY)
    if entry is None or not isinstance(old_text, str):
        return files
    old, new = doc_ops.sections(old_text), doc_ops.sections(entry["content"])
    headings = [section.heading for section in old if section.level > 1]
    named = _named(message, headings)
    intro = bool(INTRO.search(message))
    if not (named or intro) or EVERYTHING.search(message):
        return files                                   # a change of the whole (or of nothing it can name): as written
    previous = {section.heading: section for section in old if section.level}
    changed = False
    for section in new:
        if not section.level or section.heading in named or section.heading not in previous:
            continue
        if section.level == 1 and intro:
            continue
        kept = previous[section.heading]
        if kept.level == section.level and kept.text.strip() != section.text.strip():
            section.lines = list(kept.lines)
            changed = True
    if not changed:
        return files
    text = "\n".join("\n".join(section.lines) for section in new)
    text = text if text.endswith("\n") else text + "\n"
    return [item for item in files if item is not entry] + [{**entry, "content": text}]


def message_of(context: Any, artifact_id: str) -> str:
    """The user's message of the turn when the call changes the artifact open beside the chat, else ""."""
    opened = str(getattr(context, "open_artifact_id", "") or "")
    return str(getattr(context, "open_artifact_message", "") or "") if opened and opened == artifact_id else ""


def guarded(service: Any, viewer: Any, record: dict, files: list[dict], message: str) -> list[dict]:
    """kept_sections on the stored version of a document (the files unchanged for the other kinds)."""
    from engine.assistant.artifacts.edits import doc_ops
    from engine.assistant.artifacts.service import MAX_SOURCE_CHARS

    if record.get("kind") != "document" or not message or not any(item.get("path") == doc_ops.ENTRY for item in files):
        return files
    found = service.read(record["id"], viewer, path=doc_ops.ENTRY, limit=MAX_SOURCE_CHARS)
    if found.get("truncated") or not isinstance(found.get("content"), str):
        return files
    return kept_sections("document", {doc_ops.ENTRY: found["content"]}, files, message)


__all__ = ["guarded", "kept_sections", "message_of", "refused_ops"]
