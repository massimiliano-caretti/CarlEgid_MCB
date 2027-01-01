"""
The plan of a document's structural requests (plans/__init__.py), by section heading (edits/doc_ops.py); the writing
itself (rewrite, shorten, a new section's text) stays the model's, through `edits` on the raw source:

  delete    "elimina la sezione Terriccio", "delete the Water section"
  rename    "rinomina la sezione Luce in «Esposizione»", "cambia il titolo della sezione Acqua in Irrigazione"
  title     "cambia il titolo del documento in «Curare le piante di casa»", "change the document title to ..."
  move      "sposta la sezione Acqua dopo Terriccio", "sposta la sezione Terriccio all'inizio / prima di Luce"
  contents  "aggiungi un indice (delle sezioni) subito sotto il titolo", "add a table of contents"
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.edits import doc_ops
from engine.assistant.artifacts.plans import Step
from engine.assistant.artifacts.plans.words import plain, quoted, stem_match, strip_articles

SECTION = r"(?:sezione|section|paragrafo|capitolo|chapter|parte|part|voce)"
_DELETE = re.compile(r"^(?:elimina|cancella|togli|rimuovi|leva|delete|remove|drop)\s+(?:(?:la|il|the)\s+)?" + SECTION +
                     r"\s+(?P<a>.+)$", re.I)
_RENAME = re.compile(r"^(?:(?:rinomina|rename)\s+(?:(?:la|the)\s+)?" + SECTION + r"\s+(?P<a>.+?)|(?:cambia|modifica|change)"
                     r"\s+(?:(?:il|the)\s+)?(?:titolo|title|heading|intestazione)\s+(?:della|del|of\s+the|of)\s+" + SECTION +
                     r"\s+(?P<b>.+?))\s+(?:in|a|to|into|as|con)\s*:?\s+(?P<new>.+)$", re.I)
_TITLE = re.compile(r"^(?:cambia|modifica|imposta|change|set|rename)\s+(?:(?:il|the)\s+)?(?:titolo|title)\s+(?:(?:del|of\s+the|"
                    r"of)\s+(?:documento|document|testo|text|guida|guide|articolo|article)\s+)?(?:in|a|to|as|:)\s+(?P<t>.+)$",
                    re.I)
_MOVE = re.compile(r"^(?:sposta|metti|porta|move|put)\s+(?:(?:la|the)\s+)?" + SECTION + r"\s+(?P<a>.+?)\s+(?P<rel>(?:subito\s+)?"
                   r"dopo|after|prima\s+(?:di|del|della|dell')|before|all'inizio|in\s+cima|at\s+the\s+(?:start|top|beginning)|"
                   r"in\s+fondo|alla\s+fine|at\s+the\s+(?:end|bottom)|to\s+the\s+(?:start|top|end|bottom))\s*(?P<b>.*)$", re.I)
_CONTENTS = re.compile(r"^(?:aggiungi|inserisci|crea|metti|fai|add|insert|create|put|make)\s+(?:(?:un|una|l'|il|a|an|the)\s*)?"
                       r"(?P<w>indice|sommario|table\s+of\s+contents|contents|toc)\b(?P<rest>.*)$", re.I)


def _flat(files: dict[str, str]) -> list[doc_ops.Section]:
    return doc_ops.sections(files.get(doc_ops.ENTRY, ""))


def _heading(words: str, flat: list[doc_ops.Section]) -> str | None:
    """The heading of the one section `words` name ("Terriccio", "«Acqua»", "sull'acqua")."""
    text = strip_articles(re.sub(r"^" + SECTION + r"\s+", "", strip_articles(words.strip()), flags=re.I)).strip("«»\"' ")
    headings = [section.heading for section in flat if section.level > 1]
    exact = [heading for heading in headings if heading.lower() == text.lower()]
    if len(exact) == 1:
        return exact[0]
    found = stem_match(text, headings)
    return found if found is not None and headings.count(found) == 1 else None


def _new_text(words: str, clause: str) -> str:
    given = quoted(clause)
    if given:
        return given[-1]
    text = words.strip("«» ")
    at = clause.lower().rfind(text.lower())
    return clause[at:at + len(text)] if at >= 0 and text else text


def read(clause: str, files: dict[str, str], context: dict[str, Any]) -> Step | None:
    flat = _flat(files)
    if not any(section.level for section in flat):
        return None
    text = plain(clause)
    match = _DELETE.match(text)
    if match:
        name = _heading(match.group("a"), flat)
        return Step([{"op": "delete", "at": name}], f"deleted the section «{name}»") if name else None
    match = _RENAME.match(text)
    if match:
        name = _heading(match.group("a") or match.group("b"), flat)
        new = _new_text(match.group("new"), clause)
        if name is None or not new or len(new.split()) > 12:
            return None
        return Step([{"op": "rename", "at": name, "text": new}], f"renamed the section «{name}» to «{new}»")
    match = _TITLE.match(text)
    if match and not re.search(SECTION, text):
        title = next((section for section in flat if section.level == 1), None)
        new = _new_text(match.group("t"), clause)
        if title is None or not new or len(new.split()) > 14:
            return None
        return Step([{"op": "rename", "at": title.heading, "text": new}], f"the document's title is «{new}»")
    match = _MOVE.match(text)
    if match:
        name, rel, target = _heading(match.group("a"), flat), match.group("rel").lower(), match.group("b").strip()
        if name is None:
            return None
        if re.search(r"dopo|after", rel):
            other = _heading(target, flat)
            return Step([{"op": "move", "at": name, "to": other}], f"moved «{name}» after «{other}»") if other else None
        if re.search(r"prima\s|before", rel):
            other = _heading(target, flat)
            headings = [section.heading for section in flat]
            if other is None:
                return None
            before = headings.index(other) - 1
            to = headings[before] if before >= 0 and flat[before].level else 0
            return Step([{"op": "move", "at": name, "to": to}], f"moved «{name}» before «{other}»")
        if target:
            return None
        start = bool(re.search(r"inizio|cima|start|top|beginning", rel))
        first = next((section.heading for section in flat if section.level == 1), None)
        last = [section.heading for section in flat if section.level][-1]
        to = (first or 0) if start else last
        return Step([{"op": "move", "at": name, "to": to}], f"moved «{name}» to the {'start' if start else 'end'}")
    match = _CONTENTS.match(text)
    if match and not re.sub(r"\b(?:delle|dei|di|of|the|sezioni|sections|capitoli|chapters|subito|proprio|sotto|sopra|"
                            r"dopo|in\s+cima|all'inizio|under|below|after|at|top|start|beginning|il|al|titolo|title|"
                            r"documento|document)\b", " ", match.group("rest")).strip():
        return _contents(match.group("w"), flat, clause)
    return None


def _contents(word: str, flat: list[doc_ops.Section], clause: str) -> Step | None:
    """A list of the sections under the title (in the title's section, before its introduction)."""
    title = next((section for section in flat if section.level == 1), None)
    listed = [section for section in flat if section.level > 1]
    if title is None or len(listed) < 2:
        return None
    italian = bool(re.search(r"indice|sommario|aggiungi|inserisci|crea|metti", clause, re.I))
    name = ("Indice" if word.lower() == "indice" else "Sommario") if italian else "Contents"
    items = "\n".join(f"{'  ' * max(section.level - 2, 0)}- {section.heading}" for section in listed)
    intro = "\n".join(title.lines[1:]).strip("\n")
    body = f"{title.lines[0]}\n\n**{name}**\n\n{items}" + (f"\n\n{intro}" if intro.strip() else "")
    return Step([{"op": "replace", "at": title.heading, "text": body}], "added a table of contents under the title")
