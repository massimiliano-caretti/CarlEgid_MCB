"""
The plan of a whiteboard's requests (plans/__init__.py), on its things named by their text:

  add      "aggiungi una nota «Pulizie» dopo Trasporto, con una freccia da Trasporto", "aggiungi un riquadro «Budget»
           collegato con una freccia a Scatoloni", "add a pink note Cleaning next to Moving"
  delete   "elimina la nota Imballare", "delete the Packing note"
  colour   "rendi rosa la nota Trasporto", "colora di blu Scatoloni", "make the Moving note green"
  rename   "rinomina la nota Scatoloni in «Comprare scatoloni»", "rename Packing to Wrap"
  title    "cambia il titolo in «Trasloco a marzo»"
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.edits import board_ops
from engine.assistant.artifacts.kinds import whiteboard
from engine.assistant.artifacts.plans import Step
from engine.assistant.artifacts.plans.words import plain, quoted, stem_match, strip_articles

COLOURS = {**board_ops.COLOUR_WORDS, "yellow": "yellow", "pink": "pink", "blue": "blue", "green": "green",
           "orange": "orange", "purple": "purple", "violet": "purple", "violetto": "purple", "gialle": "yellow",
           "verdi": "green", "blue-ish": "blue"}
COLOUR = r"(?P<c>" + "|".join(sorted(COLOURS, key=len, reverse=True)) + r")"
KINDS = {"nota": "note", "note": "note", "post-it": "note", "postit": "note", "sticky": "note", "riquadro": "box",
         "box": "box", "rettangolo": "box", "rectangle": "box", "casella": "box", "cerchio": "circle",
         "circle": "circle", "testo": "text", "text": "text", "scritta": "text"}
THING = r"(?:nota|note|post-it|postit|sticky|riquadro|box|rettangolo|rectangle|casella|cerchio|circle|testo|text|" \
        r"scritta|elemento|item|cosa|thing)"
_ADD = re.compile(r"^(?:aggiungi|crea|inserisci|metti|disegna|add|create|insert|put|draw)\s+(?:(?:una|un|un'|uno|a|an)\s*)?"
                  r"(?:(?:nuova|nuovo|new)\s+)?(?P<kind>" + THING + r")\b(?P<rest>.*)$", re.I)
_LINK = re.compile(r"[\s,]*(?:(?:e\s+|and\s+)?(?:con|with)\s+(?:una\s+|a\s+|an\s+)?(?:freccia|arrow|linea|line)\s+|"
                   r"(?:collegat[oa]|connected|linked|unit[oa])\s+(?:con\s+(?:una\s+)?(?:freccia|arrow)\s+|with\s+an?\s+"
                   r"arrow\s+)?)(?P<dir>da|dal|dalla|dallo|from|verso|a|al|alla|allo|to|towards|con|with)\s+(?P<other>.+?)$",
                   re.I)
_NEAR = re.compile(r"[\s,]*(?P<rel>dopo|accanto\s+a|vicino\s+a|di\s+fianco\s+a|a\s+destra\s+di|after|next\s+to|beside|"
                   r"near|to\s+the\s+right\s+of)\s+(?P<near>.+?)$", re.I)
_DELETE = re.compile(r"^(?:elimina|cancella|togli|rimuovi|leva|delete|remove|drop)\s+(?P<a>.+)$", re.I)
_COLOUR = re.compile(r"^(?:rendi|colora|fai|metti|cambia\s+(?:il\s+)?colore\s+(?:di|della|del)|make|color|colour|paint|turn)"
                     r"\s+(?:(?:di|in)\s+)?(?:" + COLOUR.replace("?P<c>", "?P<c1>") + r"\s+)?(?P<a>.+?)(?:\s+(?:di|in|to|a)?"
                     r"\s*" + COLOUR.replace("?P<c>", "?P<c2>") + r")?$", re.I)
_RENAME = re.compile(r"^(?:rinomina|cambia|modifica|rename|change|retitle)\s+(?:(?:il\s+)?testo\s+(?:della|del)\s+|"
                     r"(?:the\s+)?text\s+of\s+)?(?P<a>.+?)\s+(?:in|a|to|into|con|as)\s*:?\s+(?P<new>.+)$", re.I)
_TITLE = re.compile(r"^(?:cambia|modifica|imposta|rinomina|change|set|rename)\s+(?:(?:il|the)\s+)?(?:titolo|title)"
                    r"(?:\s+(?:della\s+lavagna|of\s+the\s+board))?\s+(?:in|a|to|as|:)\s+(?P<t>.+)$", re.I)


def _things(files: dict[str, str]) -> list[dict]:
    board = whiteboard.load({whiteboard.ENTRY: files.get(whiteboard.ENTRY, "")})
    return board_ops.things(board)[0]


def _named(words: str, things: list[dict]) -> str | None:
    """The label of the one thing `words` name ("la nota Trasporto", "«Imballare»", "Scatoloni")."""
    text = strip_articles(words.strip())
    text = re.sub(r"^" + THING + r"\s+", "", text, flags=re.I)
    text = strip_articles(text).strip("«»\"' ")
    text = re.sub(r"\s+" + THING + r"$", "", text, flags=re.I)
    labels = [thing["label"] for thing in things if thing["label"]]
    exact = [label for label in labels if label.lower() == text.lower()]
    if len(exact) == 1:
        return exact[0]
    found = stem_match(text, labels)
    return found if found is not None and labels.count(found) == 1 else None


def _text_of(words: str, clause: str) -> str:
    """The new thing's text: the quoted one, else the words as the user wrote them."""
    given = quoted(clause)
    if given:
        return given[0]
    text = strip_articles(words.strip(" ,:")).strip("«» ")
    at = clause.lower().find(text.lower())
    return clause[at:at + len(text)] if at >= 0 and text else text


def _add(clause: str, match: re.Match, things: list[dict]) -> Step | None:
    kind = KINDS.get(match.group("kind").lower(), "note")
    rest = match.group("rest").strip()
    colour = None
    found = re.match(r"^" + COLOUR + r"\b\s*", rest, re.I) if kind == "note" else None
    if found:
        colour, rest = COLOURS[found.group("c").lower()], rest[found.end():]
    link = _LINK.search(rest)
    other = None
    if link:
        other = _named(link.group("other"), things)
        if other is None:
            return None
        rest = rest[:link.start()]
    near = _NEAR.search(rest)
    beside = None
    if near:
        beside = _named(near.group("near"), things)
        if beside is None:
            return None
        rest = rest[:near.start()]
    text = _text_of(rest, clause)
    if not text or len(text.split()) > 8 or _named(text, things) is not None:
        return None
    head = f"{kind} {colour}" if colour else kind
    lines = [f"{head}: {text}"]
    if other:
        backwards = link.group("dir").lower() in ("da", "dal", "dalla", "dallo", "from")
        lines.append(f"arrow: {other} -> {text}" if backwards else f"arrow: {text} -> {other}")
    ops = [{"op": "add", "text": "\n".join(lines)}]
    if beside and not other:
        ops.append({"op": "move", "at": text, "to": beside})
    return Step(ops, f"added the {kind} «{text}»" + (f" with an arrow {'from' if other and backwards else 'to'} «{other}»"
                                                     if other else ""))


def read(clause: str, files: dict[str, str], context: dict[str, Any]) -> Step | None:
    things = _things(files)
    text = plain(clause)
    match = _TITLE.match(text)
    title = next((thing["label"] for thing in things if thing["kind"] == "title"), None)
    if match and title:
        new = (quoted(clause) or [match.group("t")])[-1].strip("«» ")
        return Step([{"op": "replace", "at": title, "text": new}], f"title «{new}»") if new else None
    match = _ADD.match(text)
    if match:
        return _add(clause, match, things)
    match = _COLOUR.match(text)
    if match and (match.group("c1") or match.group("c2")) and not text.startswith(("cambia", "change")) or (
            match and text.startswith(("cambia il colore", "cambia colore"))):
        name = _named(match.group("a"), things)
        colour = COLOURS.get((match.group("c1") or match.group("c2") or "").lower())
        if name is None or colour is None:
            return None
        return Step([{"op": "color", "at": name, "text": colour}], f"«{name}» is now {colour}")
    match = _RENAME.match(text)
    if match:
        name = _named(match.group("a"), things)
        new = (quoted(clause) or [""])[-1] or _text_of(match.group("new"), clause)
        if name is None or not new or len(new.split()) > 10:
            return None
        return Step([{"op": "replace", "at": name, "text": new}], f"«{name}» renamed «{new}»")
    match = _DELETE.match(text)
    if match:
        name = _named(match.group("a"), things)
        return Step([{"op": "delete", "at": name}], f"deleted «{name}»") if name else None
    return None
