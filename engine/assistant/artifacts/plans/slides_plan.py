"""
The plan of a deck's structural requests (plans/__init__.py), on the slides as the user sees them:

  move       "sposta la slide 4 (subito) dopo la prima", "mettila prima della 2", "porta l'ultima slide all'inizio",
             "move slide 3 after the first", "put slide 2 at the end", "move it to position 2"
  swap       "scambia la slide 2 con la 3", "swap slides 2 and 4"
  delete     "elimina la slide 4", "togli le slide 2 e 3", "delete the last slide"
  duplicate  "duplica la slide 2", "duplicate slide 2"
  rename     "cambia il titolo della slide 3 in «Quanto si risparmia»", "rinomina la slide 2 in Salute", "change the
             title of slide 3 to ..."
  theme      "cambia il tema in scuro", "tema scuro", "rendi la presentazione scura", "use the dark theme"
  layout     "rendi la slide 3 una slide di sezione / una citazione / un titolo" (two columns and image-text need
             new content: the model)

A slide is named by its number, an ordinal ("la terza", "the last"), or its title ("la slide Ambiente"). "it" /
"-la" names the slide of the request before it in the same message (sure), else the last slide named in the chat
(a guess: a candidate only).
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.edits.slides_ops import THEME_WORDS, slide_markdown
from engine.assistant.artifacts.kinds import slides_model as model
from engine.assistant.artifacts.plans import Step
from engine.assistant.artifacts.plans.words import NUM, plain, position, quoted, stem_match

SLIDE = r"(?:slides?|diapositiv[ae]|lucid[oi])"
_REF = re.compile(r"^(?:(?:la|le|il|the|una|a)\s+)?(?:" + SLIDE + r"\s+(?:n(?:umero|\.)?\s*|number\s+|#)?(?P<n>" + NUM
                  + r")|(?P<o>" + NUM + r")(?:\s+" + SLIDE + r")?|(?:l'|la\s+)(?P<lo>ultima|penultima|prima)(?:\s+"
                  + SLIDE + r")?|(?:" + SLIDE + r"\s+)?(?P<t>«[^»]+»|[\w' ]{2,60}?))(?:\s+one)?$", re.I)
_PRONOUN = re.compile(r"^(?:metti|sposta|porta|muovi|spost|mett|port)(?:la|lo)\b|^(?:move|put|place)\s+it\b", re.I)
_MOVE = re.compile(r"^(?:sposta|metti|porta|muovi|move|put|place)(?:la|lo)?\s+(?P<a>.*?)\s*(?P<rel>"
                   r"(?:subito\s+|proprio\s+|immediatamente\s+|right\s+|just\s+|directly\s+)?(?:dopo|after|"
                   r"prima\s+(?:di|del|della|dello|dell')|davanti\s+(?:a|alla|al)|before)|"
                   r"(?:in|at|to|alla|nella)\s+(?:posizione|position)|in\s+(?P<ord>" + NUM + r")\s+posizione|"
                   r"(?:come|per)\s+(?P<as>prima|ultima)|all'inizio|in\s+cima|in\s+testa|(?:alla|in)\s+fine|"
                   r"in\s+fondo|to\s+the\s+(?:start|beginning|front|top|end|bottom)|at\s+the\s+(?:start|beginning|"
                   r"front|top|end|bottom)|(?:first|last)(?=$))\s*(?P<b>.*)$", re.I)
_SWAP = re.compile(r"^(?:scambia|inverti|swap|switch)\s+(?:(?:le|la|the)\s+)?(?:" + SLIDE + r"\s+)?(?P<a>" + NUM +
                   r")\s+(?:con|e|and|with)\s+(?:(?:la|the)\s+)?(?:" + SLIDE + r"\s+)?(?P<b>" + NUM + r")$", re.I)
_TAKE = re.compile(r"^(?:prendi|seleziona|scegli|take|select|grab)\s+(?P<a>.+)$", re.I)
_DELETE = re.compile(r"^(?:elimina|cancella|togli|rimuovi|leva|delete|remove|drop)\s+(?P<a>.+)$", re.I)
_DUPLICATE = re.compile(r"^(?:duplica|copia|duplicate|copy|clone)\s+(?P<a>.+?)(?:\s+(?:dopo\s+di\s+s[eé]|after\s+"
                        r"itself))?$", re.I)
_RENAME = re.compile(r"^(?:(?:cambia|modifica|change|set|aggiorna|update)\s+(?:il\s+|the\s+)?(?:titolo|title)\s+"
                     r"(?:della|del|di|of|of\s+the|on)\s+(?P<a>.+?)|(?:rinomina|intitola|rename|retitle)\s+(?P<b>.+?)"
                     r")\s+(?:in|a|con|to|into|as|come)\s*:?\s+(?P<new>.+)$", re.I)
_THEME = re.compile(r"^(?:(?:cambia|imposta|metti|usa|rendi|applica|scegli|make|set|change|use|switch|apply|turn)"
                    r"\s+)?(?:(?:il|lo|un|the|a)\s+)?(?:(?:tema|theme|stile|style|presentazione|presentation|deck|"
                    r"slides?|tutto|it)\s+)?(?:(?:della|del|of|of\s+the)\s+(?:presentazione|presentation|deck|"
                    r"slides?)\s+)?(?:(?:in|a|al|to|into)\s+)?(?:(?:tema|theme|stile|style)\s+)?(?P<t>[\w-]+)"
                    r"(?:\s+(?:tema|theme|stile|style))?$", re.I)
THEME_FORMS = {**THEME_WORDS, "scura": "dark", "nera": "dark", "chiara": "minimal", "bianca": "minimal",
               "calda": "warm", "accademica": "academic", "minimalista": "minimal", "elegante": "minimal"}
_LAYOUT = re.compile(r"^(?:rendi|trasforma|fai|cambia|make|turn|change)\s+(?P<a>.+?)\s+(?:in\s+|into\s+|a\s+)?"
                     r"(?:(?:una|un|a|an)\s+)?(?:slide\s+(?:di|del|della)?\s*|layout\s+)?(?P<l>sezione|section|"
                     r"citazione|quote|titolo|title|copertina|cover|numero\s+grande|big\s+number|contenuto|content)"
                     r"(?:\s+(?:slide|layout))?$", re.I)
LAYOUT_WORDS = {"sezione": "section", "section": "section", "citazione": "quote", "quote": "quote", "titolo": "title",
                "title": "title", "copertina": "title", "cover": "title", "numero grande": "big-number",
                "big number": "big-number", "contenuto": "content", "content": "content"}
_LAST_NAMED = re.compile(r"\b" + SLIDE + r"\s+(?:n(?:umero|\.)?\s*)?(\d{1,3})\b", re.I)


def _deck(files: dict[str, str]) -> model.Deck:
    return model.read(files)


def titles(deck: model.Deck) -> list[str]:
    return [" ".join(slide.text("title").split()) for slide in deck.slides]


def slide_number(words: str, deck: model.Deck) -> int | None:
    """The slide `words` name (1-based), None when they name none or not one of the deck's."""
    text = " ".join(str(words or "").split()).strip(" ,").lower()
    match = _REF.match(text)
    if not match:
        return None
    total = len(deck.slides)
    if match.group("n") or match.group("o") or match.group("lo"):
        found = position(match.group("n") or match.group("o") or match.group("lo"), total)
    else:
        name = re.sub(r"^(?:sull?[ae']?|sui|about|on|titled|intitolata|chiamata|called)\s*", "",
                      match.group("t").strip("«» "))
        found = None
        named = stem_match(name, titles(deck))
        if named is not None:
            found = titles(deck).index(named) + 1
    return found if found is not None and 1 <= found <= total else None


def _referent(words: str, deck: model.Deck, context: dict[str, Any], pronoun: bool) -> tuple[int | None, bool]:
    """(the slide, sure): its words, else the slide of the request before (sure), else the last named in the chat."""
    if words.strip():
        return slide_number(words, deck), True
    if not pronoun:
        return None, False
    if context.get("last"):
        return context["last"], True
    named = _LAST_NAMED.findall(str(context.get("history") or ""))
    found = int(named[-1]) if named else None
    return (found, False) if found and 1 <= found <= len(deck.slides) else (None, False)


def _move(clause: str, deck: model.Deck, context: dict[str, Any]) -> Step | None:
    text = plain(clause)
    match = _MOVE.match(text)
    if not match:
        return None
    rel, target = match.group("rel").lower(), match.group("b").strip()
    n, sure = _referent(match.group("a"), deck, context, bool(_PRONOUN.match(text)))
    total = len(deck.slides)
    if n is None:
        return None
    if re.search(r"dopo|after", rel):
        after = slide_number(target, deck)
        if after is None and target.lower() in ("quella", "that one"):
            return None
        if after is None:
            return None
        op, done = {"op": "move", "at": n, "after": after}, f"moved slide {n} after slide {after}"
    elif re.search(r"prima\s|davanti|before", rel):
        before = slide_number(target, deck)
        if before is None:
            return None
        op = {"op": "move", "at": n, "after": before - 1} if before > 1 else {"op": "move", "at": n, "to": 1}
        done = f"moved slide {n} before slide {before}"
    elif re.search(r"posizione|position", rel) or match.group("ord"):
        to = position(match.group("ord") or target.split()[0] if (match.group("ord") or target) else "", total)
        if to is None or not 1 <= to <= total or target and not match.group("ord") and len(target.split()) > 1:
            return None
        op, done = {"op": "move", "at": n, "to": to}, f"moved slide {n} to position {to}"
    elif target:
        return None
    else:
        first = bool(re.search(r"inizio|cima|testa|start|beginning|front|top|prima|first", rel))
        op = {"op": "move", "at": n, "to": 1 if first else total}
        done = f"moved slide {n} to the {'start' if first else 'end'}"
    if op.get("to") == n and "after" not in op or op.get("after") in (n, n - 1) and op.get("after") is not None:
        return None                                  # it is there already: nothing to do, the model answers
    context["last"] = n
    return Step([op], done + (f" («{titles(deck)[n - 1]}»)" if titles(deck)[n - 1] else ""), sure)


def _numbers(words: str, deck: model.Deck) -> list[int] | None:
    text = re.sub(r"^(?:(?:le|la|the)\s+)?(?:" + SLIDE + r"\s+)?(?:n(?:umero|\.)?\s*)?", "", words.strip(), flags=re.I)
    parts = [part for part in re.split(r"\s*(?:,|\be\b|\band\b|&)\s*", text) if part]
    if len(parts) > 1 and all(re.fullmatch(NUM, part, re.I) for part in parts):
        found = [position(part, len(deck.slides)) for part in parts]
        return found if all(item and 1 <= item <= len(deck.slides) for item in found) else None
    one = slide_number(words, deck)
    return [one] if one else None


def read(clause: str, files: dict[str, str], context: dict[str, Any]) -> Step | None:
    deck = _deck(files)
    if not deck.slides:
        return None
    text = plain(clause)
    if _MOVE.match(text):
        return _move(clause, deck, context)
    match = _TAKE.match(text)
    if match and slide_number(match.group("a"), deck):        # "prendi la slide 4 (e mettila...)": named, no change
        context["last"] = slide_number(match.group("a"), deck)
        return Step([], "")
    match = _SWAP.match(text)
    if match:
        a, b = sorted((position(match.group("a"), len(deck.slides)), position(match.group("b"), len(deck.slides))))
        if a is None or b is None or a == b or b > len(deck.slides) or a < 1:
            return None
        return Step([{"op": "move", "at": a, "after": b}, {"op": "move", "at": b, "after": a - 1} if a > 1 else
                     {"op": "move", "at": b, "to": 1}], f"swapped slides {a} and {b}")
    match = _RENAME.match(text)
    if match:
        n = slide_number(match.group("a") or match.group("b") or "", deck)
        given = quoted(clause)
        new = given[-1] if given else match.group("new").strip("«» ")
        if n is None or not new or (not given and len(new.split()) > 8):
            return None
        if not given:                                    # keep the user's own case of the new title
            at = clause.lower().rfind(new.lower())
            new = clause[at:at + len(new)] if at >= 0 else new
        context["last"] = n
        return Step([{"op": "rename", "at": n, "text": new}], f"renamed slide {n} to «{new}»")
    match = _DELETE.match(text)
    if match:
        found = _numbers(match.group("a"), deck)
        if not found or len(found) >= len(deck.slides):
            return None
        return Step([{"op": "delete", "at": ",".join(map(str, found))}],
                    "deleted slide" + ("s " if len(found) > 1 else " ") + ", ".join(map(str, found)))
    match = _DUPLICATE.match(text)
    if match:
        n = slide_number(match.group("a"), deck)
        if n is None:
            return None
        return Step([{"op": "add", "at": n, "text": slide_markdown(deck.slides[n - 1])}], f"duplicated slide {n}")
    match = _LAYOUT.match(text)
    if match:
        n = slide_number(match.group("a"), deck)
        layout = LAYOUT_WORDS.get(" ".join(match.group("l").split()))
        if n is None or not layout:
            return None
        return Step([{"op": "layout", "at": n, "text": layout}], f"slide {n} in the {layout} layout")
    match = _THEME.match(text)
    if match and re.search(r"tema|theme|stile|style|presentazion|presentation|deck|slide|tutto|\bit\b", text) or (
            match and len(text.split()) <= 2):
        theme = THEME_FORMS.get(match.group("t").lower())
        if theme:
            return Step([{"op": "theme", "text": theme}], f"theme {theme}")
    return None


def annotate(rest: list[str], before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The requests left to the model with every "slide N" that moved named as it is now: "slide 3 (now slide 4,
    «Risparmio»)" (titles found once in each deck)."""
    old = titles(model.read(before))
    new = titles(model.read({**before, **after}))

    def now(match: re.Match) -> str:
        n = int(match.group(1))
        if not 1 <= n <= len(old) or old.count(old[n - 1]) != 1 or new.count(old[n - 1]) != 1:
            return match.group(0)
        m = new.index(old[n - 1]) + 1
        return match.group(0) if m == n else f"{match.group(0)} (now slide {m}, «{old[n - 1]}»)"

    return [_LAST_NAMED.sub(now, clause) for clause in rest]
