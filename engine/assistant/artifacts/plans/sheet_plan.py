"""
The plan of a sheet's requests (plans/__init__.py), on its active sheet: row 1 names the columns, the first column of
text names the rows ("Pane", "Latte").

  chart        "fai un grafico a barre dei prezzi (dei prodotti)", "crea un grafico a linee di B2:B10", "a pie chart
               of the quantities" -> the chart op (the categories column and the header row joined to the range;
               columns not side by side: only the asked ones drawn, series)
  column       "aggiungi una colonna Totale con Prezzo per Quantità (per ogni riga)", "aggiungi una colonna IVA 22%
               calcolata sul prezzo", "add a column Total = Price * Quantity", "aggiungi una colonna Note" (only its
               header) -> its header and one formula per data row (=B2*C2)
  total row    "aggiungi in fondo una riga Totale con la somma delle quantità", "add a total row" -> =SUM(C2:C4) under
               the named (or every numeric) column
  row          "aggiungi una riga: Caffè, prezzo 4, quantità 2", "add a row Coffee, 4, 2"
  set          "cambia il prezzo del latte a 1,80", "imposta B3 a 5", "set the price of milk to 1.8"
  delete       "elimina la riga delle uova", "elimina la riga 4", "elimina la colonna Quantità", "delete column C"
  format       "formatta la colonna Prezzo come valuta", "metti in grassetto l'intestazione"
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.kinds import sheet_model as model
from engine.assistant.artifacts.plans import Step
from engine.assistant.artifacts.plans.words import plain, quoted, stem_match, strip_articles, value_text

WRITE, CHART, ADD, DELETE = 0, 1, 2, 3
CHART_TYPES = (("bar", r"a\s+barre|a\s+colonne|istogramma|\bbar\b|\bcolumn\b|barre"), ("line", r"a\s+linee|lineare|\bline\b"),
               ("pie", r"a\s+torta|torta|\bpie\b"), ("area", r"ad?\s+aree?|\barea\b"),
               ("scatter", r"a\s+dispersione|a\s+punti|\bscatter\b"))
_CHART = re.compile(r"^(?:(?:crea|fai|fammi|aggiungi|inserisci|disegna|genera|metti|traccia|voglio|make|create|add|"
                    r"insert|draw|build|plot|show|mostra)\s+)?(?:(?:un|una|a|an|il|the)\s+)?(?:\w+\s+)?"
                    r"(?:grafico|chart|graph|diagramma|istogramma|plot)\b(?P<rest>.*)$", re.I)
_COLUMN = re.compile(r"^(?:aggiungi|inserisci|crea|metti|add|insert|create|append)\s+(?:(?:una|un'|la|a|an|the)\s+)?"
                     r"(?:(?:nuova|new)\s+)?(?:colonna|column)\s+(?P<name>«[^»]+»|.+?)(?:\s*(?::|=|\bcon\b|\bche\b|"
                     r"\bcalcolat\w*|\bwith\b|\bthat\b|\bas\b|equal\s+to|computed\s+as|uguale\s+a|pari\s+a)\s*"
                     r"(?P<expr>.+))?$", re.I)
_TOTAL_ROW = re.compile(r"^(?:aggiungi|inserisci|metti|add|insert|append)\s+(?:(?:in\s+fondo|alla\s+fine|sotto|at\s+the\s+"
                        r"(?:bottom|end))\s+)?(?:(?:una|un'|la|a|an|the)\s+)?(?:(?:riga|row)\s+(?:(?:di|del|dei|of|of\s+"
                        r"the)\s+)?(?P<w1>totale|totali|total|totals|somma|sum|media|average)|(?P<w2>total|totale|sum|"
                        r"average)\s+row)(?:\s+(?:in\s+fondo|alla\s+fine|sotto|at\s+the\s+(?:bottom|end)))?(?:\s*(?:,|:|"
                        r"\bcon\b|\bwith\b|\bche\b|\bthat\b|\bfor\b|\bper\b|\bdi\b|\bdel\w*|\bdei\b|\bof\b)\s*(?P<what>.+))?$",
                        re.I)
_ROW = re.compile(r"^(?:aggiungi|inserisci|add|insert|append)\s+(?:(?:una|un'|la|il|a|an|the)\s+)?(?:(?:nuova|new)\s+)?"
                  r"(?:riga|row|voce|record|entry)\b\s*(?::|\bcon\b|\bwith\b|\bper\b|\bfor\b)?\s*(?P<vals>.+)$", re.I)
_SET_CELL = re.compile(r"^(?:imposta|metti|scrivi|cambia|modifica|set|put|write|change|make)\s+(?:(?:la\s+)?cella\s+|"
                       r"(?:the\s+)?cell\s+)?(?P<cell>[a-z]{1,2}\d{1,6})\s+(?:a|in|=|to|con|come|:)\s*(?P<v>.+)$", re.I)
_SET_NAMED = re.compile(r"^(?:cambia|modifica|aggiorna|porta|imposta|metti|correggi|change|set|update|make)\s+"
                        r"(?P<col>.+?)\s+(?:del|della|dello|dell'|dei|delle|degli|di|per|of|for)\s+(?P<row>.+?)\s+"
                        r"(?:a|in|=|to|at|con|su|come|as)\s+(?P<v>[^\s].*)$", re.I)
_DELETE = re.compile(r"^(?:elimina|cancella|togli|rimuovi|leva|delete|remove|drop)\s+(?:(?:la|le|il|the)\s+)?"
                     r"(?P<what>riga|righe|row|rows|colonna|colonne|column|columns)\s+(?P<ref>.+)$", re.I)
_FORMAT = re.compile(r"^(?:formatta|imposta|metti|format|make|set)\s+(?:(?:la|the)\s+)?(?:colonna|column)?\s*(?P<col>.+?)"
                     r"\s+(?:come|in|as|to|a)\s+(?P<f>valuta|euro|currency|percentuale|percent|percentage|numero|number|"
                     r"data|date|testo|text)$", re.I)
_BOLD_HEADER = re.compile(r"^(?:metti|rendi|fai|make|set|put)\s+(?:in\s+grassetto\s+)?(?:(?:l'|la|il|the)\s*)?"
                          r"(?:intestazione|header|prima\s+riga|first\s+row|titoli)(?:\s+(?:in\s+)?(?:grassetto|bold))?$",
                          re.I)
FORMATS = {"valuta": "currency", "euro": "currency", "currency": "currency", "percentuale": "percent",
           "percent": "percent", "percentage": "percent", "numero": "number", "number": "number", "data": "date",
           "date": "date", "testo": "text", "text": "text"}
OPERATORS = ((r"\bper\b|\bx\b|×|\*|\btimes\b|moltiplicat\w*\s+per|multiplied\s+by", "*"),
             (r"\bpiù\b|\bpiu\b|\+|\bplus\b", "+"), (r"\bmeno\b|\bminus\b|-", "-"),
             (r"\bdiviso\b(?:\s+per)?|/|divided\s+by", "/"))
EVERY_ROW = re.compile(r"\s*(?:(?:per|in|su)\s+ogni\s+riga|riga\s+per\s+riga|for\s+(?:each|every)\s+row|per\s+riga|"
                       r"on\s+each\s+row)\s*$", re.I)


class Sheet:
    """The active sheet as the parser reads it."""

    def __init__(self, files: dict[str, str]):
        self.book = model.load(files.get(model.ENTRY, ""))
        sheets = self.book.get("sheets") or [{"name": model.DEFAULT_SHEET, "cells": {}}]
        self.sheet = sheets[self.book.get("active", 0) if 0 <= self.book.get("active", 0) < len(sheets) else 0]
        self.grid = model.grid(self.sheet)
        self.text = [[model.shown(cell) for cell in row] for row in self.grid]
        self.width = max((len(row) for row in self.grid), default=0)
        self.headers = self.text[0] if self.text else []
        self.last = len(self.grid)                         # 1-based number of the last row

    def numeric(self, col: int) -> bool:
        values = [row[col] for row in self.text[1:] if col < len(row) and row[col].strip()]
        return bool(values) and all(re.fullmatch(r"-?\d+(?:[.,]\d+)?%?", value.strip()) or value.startswith("=")
                                    for value in values) or any(isinstance((cell or {}).get("v"), (int, float))
                                                                for cell in (r[col] for r in self.grid[1:] if col < len(r)))

    def label_col(self) -> int | None:
        return next((col for col in range(self.width) if not self.numeric(col)), None)

    def column(self, words: str) -> int | None:
        """The column the words name: a letter ("C", "colonna C") or a header ("prezzi" -> Prezzo)."""
        text = strip_articles(re.sub(r"^(?:colonna|column)\s+", "", strip_articles(words.strip("«» ")), flags=re.I))
        if re.fullmatch(r"[a-z]{1,2}", text, re.I) and text.lower() not in ("a", "e", "i", "o", "la", "il"):
            index = model.col_index(text.upper())
            return index if index < self.width else None
        named = stem_match(text, [header for header in self.headers])
        return self.headers.index(named) if named is not None else None

    def row(self, words: str) -> int | None:
        """The 1-based data row the words name: its number, or its label ("delle uova" -> the row of Uova)."""
        text = strip_articles(words.strip("«» "))
        if text.isdigit():
            n = int(text)
            return n if 2 <= n <= self.last else None
        col = self.label_col()
        if col is None:
            return None
        labels = [row[col] if col < len(row) else "" for row in self.text[1:]]
        named = stem_match(text, [label for label in labels if label])
        return labels.index(named) + 2 if named is not None and labels.count(named) == 1 else None

    def free_col(self, context: dict[str, Any]) -> int:
        taken = context.setdefault("cols", set())
        col = self.width
        while col in taken:
            col += 1
        taken.add(col)
        return col

    def free_row(self, context: dict[str, Any]) -> int:
        taken = context.setdefault("rows", set())
        row = self.last + 1
        while row in taken:
            row += 1
        taken.add(row)
        return row


def _cell(col: int, row: int) -> str:
    return model.cell_name(row - 1, col)


def _letter(col: int) -> str:
    return model.col_name(col)


def _chart(clause: str, sheet: Sheet) -> Step | None:
    text = plain(clause)
    match = _CHART.match(text)
    if not match or not sheet.headers:
        return None
    kind = next((name for name, words in CHART_TYPES if re.search(words, text)), "bar")
    rest = match.group("rest")
    for _, words in CHART_TYPES:
        rest = re.sub(words, " ", rest)
    title = (quoted(clause) or [""])[-1]
    rest = re.sub(r"(?:intitolato|chiamato|titled|called|con\s+(?:il\s+)?titolo|with\s+(?:the\s+)?title)\s*«[^»]*»", " ",
                  rest)
    rest = re.sub(r"«[^»]*»", " ", rest)
    explicit = re.search(r"\b([a-z]{1,2})(\d{1,6})\s*:\s*([a-z]{1,2})(\d{1,6})\b", rest, re.I)
    if explicit:
        c1, r1 = model.col_index(explicit.group(1).upper()), int(explicit.group(2))
        c2, r2 = model.col_index(explicit.group(3).upper()), int(explicit.group(4))
        label = sheet.label_col()
        if label is not None and label < c1 and c1 == c2 and label == c1 - 1:
            c1 = label                                    # the names of the bars beside the values
        if r1 == 2 and sheet.headers:
            r1 = 1                                        # the header names the series
        box = f"{_letter(c1)}{r1}:{_letter(c2)}{min(r2, max(sheet.last, r1))}"
        return Step([{"op": "chart", "type": kind, "range": box, **({"title": title} if title else {})}],
                    f"added a {kind} chart of {box}", order=CHART)
    words = [word for word in re.split(r"[\s,]+|\b(?:e|and|ed)\b", re.sub(
        r"\b(?:dei|delle|degli|del|della|dello|di|da|per|con|il|lo|la|i|gli|le|l'|un|una|of|the|for|by|with|each|ogni|"
        r"tutti|tutte|all|valori|values|dati|data|colonna|colonne|column|columns|nel|nella|sul|sulla)\b", " ", rest))
             if word.strip()]
    cols = [col for col in (sheet.column(word) for word in words) if col is not None]
    if not words or len(cols) != len(words):
        return None                                       # a word the sheet does not name: the model reads it
    label = sheet.label_col()
    series = sorted({col for col in cols if sheet.numeric(col)})
    categories = next((col for col in cols if not sheet.numeric(col)), label)
    if not series or categories is None:
        return None
    first, last = min(series), max(series)
    if categories > first:
        return None
    box = f"{_letter(categories)}1:{_letter(last)}{sheet.last}"
    names = ", ".join(sheet.headers[col] for col in series)
    beside = categories == first - 1 and last - first + 1 == len(series)       # else only the asked columns are drawn
    only = {} if beside else {"series": [_letter(col) for col in series]}
    return Step([{"op": "chart", "type": kind, "range": box, **only, **({"title": title} if title else {})}],
                f"added a {kind} chart of {names} ({box}{' only ' + ','.join(only['series']) if only else ''})",
                order=CHART)


def _expression(expr: str, sheet: Sheet, row: int, percent: str) -> str | None:
    """=B2*C2 of "Prezzo per Quantità"; "calcolata sul prezzo" with a percent in the column's name: =B2*0.22."""
    text = EVERY_ROW.sub("", strip_articles(expr.strip())).strip()
    text = re.sub(r"^(?:il\s+|la\s+)?(?:prodotto|somma|differenza|rapporto)\s+(?:di|tra|fra|of|between)\s+", "", text)
    of_percent = re.match(r"^(?:il\s+)?(\d+(?:[.,]\d+)?)\s*%\s*(?:di|del|della|dello|dei|delle|sul|sulla|of|on)\s+(.+)$",
                          text)
    if of_percent:
        percent, text = of_percent.group(1), of_percent.group(2)
    text = re.sub(r"^(?:sul|sulla|sui|sulle|su|del|della|dei|di|on|of)\s+", "", text)
    verb = re.fullmatch(r"(?:moltiplic\w*|multipl\w*|somm\w*|add\w*|sum\w*)\s+(.+?)\s+(?:e|and|per|by|x|con|with)\s+(.+)",
                        text)                       # "che moltiplica prezzo e quantità", "that adds A and B"
    if verb:
        left, right = _operand(verb.group(1), sheet, row), _operand(verb.group(2), sheet, row)
        symbol = "*" if re.match(r"moltiplic|multipl", text) else "+"
        return f"={left}{symbol}{right}" if left and right else None
    operand = r"(.+?)"
    for pattern, symbol in OPERATORS:
        match = re.fullmatch(operand + r"\s*(?:" + pattern + r")\s*(.+)", text)
        if match:
            left, right = _operand(match.group(1), sheet, row), _operand(match.group(2), sheet, row)
            return f"={left}{symbol}{right}" if left and right else None
    if re.search(r"\b(?:e|and|tra|fra)\b", text) and re.search(r"somma|sum", expr):
        parts = re.split(r"\s+(?:e|and)\s+", text)
        found = [_operand(part, sheet, row) for part in parts]
        return "=" + "+".join(found) if len(found) > 1 and all(found) else None
    single = _operand(text, sheet, row)
    if single and percent:
        return f"={single}*{float(value_text(percent)) / 100:g}"
    return None


def _operand(words: str, sheet: Sheet, row: int) -> str | None:
    text = strip_articles(words.strip())
    if re.fullmatch(r"\d+(?:[.,]\d+)?\s*%", text):
        return f"{float(value_text(text.rstrip('% '))) / 100:g}"
    if re.fullmatch(r"\d+(?:[.,]\d+)?", text):
        return value_text(text)
    col = sheet.column(text)
    return f"{_letter(col)}{row}" if col is not None and sheet.numeric(col) else None


def _column(clause: str, sheet: Sheet, context: dict[str, Any]) -> Step | None:
    match = _COLUMN.match(plain(clause))
    if not match:
        return None
    name = match.group("name").strip("«» ")
    given = quoted(clause)
    if given:
        name = given[0]
    else:
        at = clause.lower().find(name.lower())
        name = clause[at:at + len(name)] if at >= 0 else name
    if not name or len(name.split()) > 4 or re.match(r"^(?:con|che|per|di|da|with|for|of|that)\b", name, re.I):
        return None
    if sheet.column(name) is not None and stem_match(name, sheet.headers) == name:
        return None                                       # the sheet has it already: the model reads the request
    col, rows = sheet.free_col(context), range(2, sheet.last + 1)
    ops = [{"op": "set", "at": _cell(col, 1), "text": name}]
    expr = match.group("expr")
    if expr:
        percent = (re.search(r"(\d+(?:[.,]\d+)?)\s*%", name) or [None, ""])[1]
        formulas = [_expression(expr, sheet, row, percent) for row in rows]
        if not formulas or not all(formulas):
            return None
        ops += [{"op": "set", "at": _cell(col, row), "text": formula} for row, formula in zip(rows, formulas)]
        return Step(ops, f"added the column {_letter(col)} «{name}» ({formulas[0]} on each row)", order=WRITE)
    return Step(ops, f"added the column {_letter(col)} «{name}» (its header)", order=WRITE)


def _total_row(clause: str, sheet: Sheet, context: dict[str, Any]) -> Step | None:
    match = _TOTAL_ROW.match(plain(clause))
    label = sheet.label_col()
    if not match or sheet.last < 2:
        return None
    word = (match.group("w1") or match.group("w2") or "").lower()
    average = word in ("media", "average") or bool(re.search(r"\bmedia\b|average", match.group("what") or ""))
    what = re.sub(r"\b(?:la|le|il|i|the|of|di|dei|delle|degli|del|della|somma|sum|media|average|totale|total|"
                  r"colonna|colonne|column|columns)\b", " ", match.group("what") or "")
    parts = [part for part in re.split(r"[\s,]+|\b(?:e|and)\b", what) if part.strip()]
    cols = [sheet.column(part) for part in parts]
    if parts and (None in cols or not all(sheet.numeric(col) for col in cols if col is not None)):
        return None
    cols = cols or [col for col in range(sheet.width) if sheet.numeric(col) and col != label]
    if not cols:
        return None
    row = sheet.free_row(context)
    name = "Media" if average and re.search(r"\bmedia\b", clause, re.I) else "Average" if average else \
        "Totale" if re.search(r"total[ei]|somma", clause, re.I) else "Total"
    function = "AVERAGE" if average else "SUM"
    ops = [{"op": "set", "at": _cell(label, row), "text": name}] if label is not None and label not in cols else []
    ops += [{"op": "set", "at": _cell(col, row), "text": f"={function}({_letter(col)}2:{_letter(col)}{sheet.last})"}
            for col in cols]
    return Step(ops, f"added the row {row} «{name}» with {function} of " + ", ".join(sheet.headers[col] for col in cols),
                order=WRITE)


def _new_row(clause: str, sheet: Sheet, context: dict[str, Any]) -> Step | None:
    match = _ROW.match(plain(clause))
    if not match or not sheet.headers:
        return None
    at = clause.lower().find(match.group("vals"))
    values = clause[at:at + len(match.group("vals"))] if at >= 0 else match.group("vals")
    pieces = [piece.strip() for piece in re.split(r"\s*(?:,|;|\bcon\b|\bwith\b|\be\b|\band\b)\s*", values) if piece.strip()]
    placed: dict[int, str] = {}
    loose: list[str] = []
    for piece in pieces:
        named = re.fullmatch(r"(?P<name>[^\d:=]+?)\s*(?::|=|\ba\b|\bdi\b)?\s*(?P<v>-?[\d.,]+%?|«[^»]+»)", piece) or \
            re.fullmatch(r"(?P<v>-?[\d.,]+%?)\s+(?:di\s+)?(?P<name>[^\d]+)", piece)
        col = sheet.column(named.group("name")) if named else None
        if named and col is not None:
            placed[col] = value_text(named.group("v").strip("«»"))
            continue
        word = re.fullmatch(r"(?P<name>\w+)\s+(?P<v>.+)", piece)
        col = sheet.column(word.group("name")) if word and not sheet.numeric(sheet.column(word.group("name")) or 0) \
            else None
        if word and col is not None and len(pieces) > 1:
            placed[col] = word.group("v").strip("«» ")
            continue
        loose.append(value_text(piece.strip("«» ")))
    free = [col for col in range(sheet.width) if col not in placed]
    if len(loose) > len(free) or not pieces or len(pieces) > sheet.width:
        return None
    for col, value in zip(free, loose):
        placed[col] = value
    row = sheet.free_row(context)
    ops = [{"op": "set", "at": _cell(col, row), "text": value} for col, value in sorted(placed.items())]
    return Step(ops, f"added the row {row}: " + ", ".join(value for _, value in sorted(placed.items())), order=WRITE)


def _set(clause: str, sheet: Sheet) -> Step | None:
    text = plain(clause)
    match = _SET_CELL.match(text)
    if match:
        place = model.split_cell(match.group("cell").upper())
        value = value_text(match.group("v").strip("«» "))
        if place is None or not value:
            return None
        given = quoted(clause)
        value = given[0] if given else value
        return Step([{"op": "set", "at": match.group("cell").upper(), "text": value}],
                    f"{match.group('cell').upper()} = {value}", order=WRITE)
    match = _SET_NAMED.match(text)
    if not match:
        return None
    col, row = sheet.column(match.group("col")), sheet.row(match.group("row"))
    raw = match.group("v").strip("«» ")
    if col is None or row is None or len(raw.split()) > 3:
        return None
    value = value_text(raw)
    return Step([{"op": "set", "at": _cell(col, row), "text": value}],
                f"{_cell(col, row)} ({sheet.headers[col]} of {sheet.text[row - 1][sheet.label_col() or 0]}) = {value}",
                order=WRITE)


def _delete(clause: str, sheet: Sheet) -> Step | None:
    match = _DELETE.match(plain(clause))
    if not match:
        return None
    ref = match.group("ref")
    if match.group("what").startswith(("col", "column")):
        cols = [sheet.column(part) for part in re.split(r"\s*(?:,|\be\b|\band\b)\s*", ref) if part.strip()]
        if not cols or None in cols:
            return None
        letters = ",".join(_letter(col) for col in sorted(cols, reverse=True))
        return Step([{"op": "delete_column", "at": letters}], f"deleted the column(s) {letters}", order=DELETE + 1)
    rows = [sheet.row(part) for part in re.split(r"\s*(?:,|\be\b|\band\b)\s*", ref) if part.strip()]
    if not rows or None in rows:
        return None
    numbers = ",".join(str(row) for row in sorted(rows))
    return Step([{"op": "delete_row", "at": numbers}], f"deleted the row(s) {numbers}", order=DELETE)


def _format(clause: str, sheet: Sheet) -> Step | None:
    text = plain(clause)
    if _BOLD_HEADER.match(text) and re.search(r"grassetto|bold", text) and sheet.width:
        return Step([{"op": "format", "at": f"A1:{_letter(sheet.width - 1)}1", "text": "bold"}], "header in bold",
                    order=WRITE)
    match = _FORMAT.match(text)
    if not match:
        return None
    col = sheet.column(match.group("col"))
    if col is None:
        return None
    box = f"{_letter(col)}2:{_letter(col)}{max(sheet.last, 2)}"
    fmt = FORMATS[match.group("f")]
    return Step([{"op": "format", "at": box, "text": fmt}], f"{box} as {fmt}", order=WRITE)


def read(clause: str, files: dict[str, str], context: dict[str, Any]) -> Step | None:
    sheet = Sheet(files)
    if not sheet.grid:
        return None
    text = plain(clause)
    if _TOTAL_ROW.match(text):
        return _total_row(clause, sheet, context)
    if _COLUMN.match(text):
        return _column(clause, sheet, context)
    if _ROW.match(text):
        return _new_row(clause, sheet, context)
    if _CHART.match(text):
        return _chart(clause, sheet)
    if _DELETE.match(text):
        return _delete(clause, sheet)
    return _format(clause, sheet) or _set(clause, sheet)
