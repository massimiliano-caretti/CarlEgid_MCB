"""
The plan of a dashboard's requests (plans/__init__.py), on its charts and its first data file (row 1 = the header):

  add chart    "aggiungi un grafico a linee dei costi", "add a pie chart of sales by month" -> "line x=mese y=costi"
  kpi          "aggiungi un indicatore KPI con il totale delle vendite", "add a KPI with the average of costs"
  table        "aggiungi una tabella con tutti i dati", "add a table"
  type         "trasforma il grafico in un grafico a linee", "make chart 2 a pie chart" (the one chart, or the one named)
  together     "mostra vendite e costi nello stesso grafico a barre": the chart of one of them shows both
  delete       "elimina il grafico 2", "elimina il grafico a torta"
  data row     "aggiungi il mese di luglio con vendite 1500 e costi 900", "add July with sales 1500 and costs 900"
  value        "cambia le vendite di marzo a 1150"
  title        "cambia il titolo in «Vendite 2026»"
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from engine.assistant.artifacts.edits import dash_ops
from engine.assistant.artifacts.kinds import lenient, sheet_model
from engine.assistant.artifacts.plans import Step
from engine.assistant.artifacts.plans.words import NUM, plain, position, quoted, stem_match, strip_articles, value_text

TYPES = (("table", r"\btabella\b|\btable\b"), ("kpi", r"\bkpi\b|indicatore|\bindicator\b|\bcard\b|numero\s+grande"),
         ("stacked", r"impilat\w*|stacked"), ("line", r"a\s+linee|lineare|\blinea\b|\bline\b"),
         ("pie", r"a\s+torta|\btorta\b|\bpie\b"), ("area", r"ad?\s+aree?|\barea\b"),
         ("scatter", r"a\s+dispersione|a\s+punti|\bscatter\b"), ("bar", r"a\s+barre|a\s+colonne|istogramma|\bbar\b|"
                                                                        r"\bcolumn\b|\bbarre\b"))
CHART_WORD = r"(?:grafico|chart|graph|diagramma|istogramma|plot|kpi|indicatore|indicator|tabella|table)"
_ADD = re.compile(r"^(?:aggiungi|crea|fai|fammi|inserisci|metti|disegna|add|create|make|insert|draw|show|mostra)\s+"
                  r"(?:(?:un|una|un'|a|an|the|il|la)\s+)?(?:(?:nuovo|nuova|new|altro|altra|another)\s+)?(?:\w+\s+)?"
                  + CHART_WORD + r"\b(?P<rest>.*)$", re.I)
_TYPE = re.compile(r"^(?:trasforma|cambia|converti|rendi|fai\s+diventare|make|turn|change|convert|switch)\s+"
                   r"(?:(?:il|lo|the)\s+)?(?:(?P<o>" + NUM + r")\s+)?(?:grafico|chart|graph)(?:\s+(?P<n>" + NUM + r"))?(?P<which>(?:(?!\s(?:in|into|to)\s).)*?)"
                   r"\s+(?:in|into|to|a|an)"
                   r"\s+(?:(?:un|una|a|an)\s+)?(?:grafico\s+|chart\s+)?(?P<t>.+?)(?:\s+(?:chart|graph))?$", re.I)
_TOGETHER = re.compile(r"^(?:mostra|metti|unisci|visualizza|show|put|combine|display)\s+(?P<cols>.+?)\s+(?:nello\s+stesso|"
                       r"in\s+un\s+(?:unico|solo)|insieme\s+nel|in\s+the\s+same|in\s+one|together\s+in\s+the|on\s+the\s+"
                       r"same)\s+(?:grafico|chart|graph)(?P<rest>.*)$", re.I)
_DELETE = re.compile(r"^(?:elimina|cancella|togli|rimuovi|delete|remove|drop)\s+(?:(?:il|lo|la|the)\s+)?(?:grafico|chart|"
                     r"graph|kpi|indicatore|tabella|table)\s*(?P<n>" + NUM + r")?(?P<which>.*)$", re.I)
_TITLE = re.compile(r"^(?:cambia|modifica|imposta|metti|rinomina|change|set|rename)\s+(?:(?:il|the)\s+)?(?:titolo|title|"
                    r"nome|name)?\s*(?:(?:della|del|of\s+the|of)\s+(?:dashboard|cruscotto|pannello))?\s*(?:in|a|to|as|:)"
                    r"\s+(?P<t>.+)$", re.I)
_DATA_ROW = re.compile(r"^(?:aggiungi|inserisci|add|insert|append)\s+(?:(?:il|lo|la|l'|un|una|the|a)\s*)?(?:(?:mese|riga|"
                       r"row|giorno|anno|settimana|month|day|year|week|voce|dato|dati|record)\s+(?:(?:di|del|of|for)\s+)?)?"
                       r"(?P<label>[\w'-]+)\s*(?:,|:|\bcon\b|\bwith\b|\bdove\b)\s*(?P<vals>.+)$", re.I)
_VALUE = re.compile(r"^(?:cambia|modifica|aggiorna|correggi|porta|imposta|metti|change|set|update|make)\s+(?P<col>.+?)\s+"
                    r"(?:di|del|della|dello|dell'|dei|in|a|for|of|in)\s+(?P<row>.+?)\s+(?:a|in|=|to|at|con|su)\s+"
                    r"(?P<v>-?[\d.,]+)$", re.I)
AGG = (("avg", r"\bmedia\b|average|\bmean\b"), ("count", r"conteggio|\bconta\b|\bcount\b|numero\s+di"),
       ("max", r"massim\w*|\bmax\b|highest|il\s+più\s+alto"), ("min", r"minim\w*|\bmin\b|lowest"),
       ("last", r"ultimo|\blast\b|latest"), ("sum", r"totale|\bsomma\b|\btotal\b|\bsum\b"))


class Board:
    def __init__(self, files: dict[str, str]):
        self.spec = dash_ops._spec(files)
        self.charts = [chart for chart in self.spec.get("charts", []) if isinstance(chart, dict)]
        self.paths = dash_ops.data_paths(files)
        self.path = self.paths[0] if self.paths else ""
        self.rows = [row for row in csv.reader(io.StringIO(files.get(self.path, ""))) if row] if self.path else []
        self.header = self.rows[0] if self.rows else []

    def numeric(self, col: int) -> bool:
        values = [row[col] for row in self.rows[1:] if col < len(row) and row[col].strip()]
        return bool(values) and all(lenient.number(value) is not None for value in values)

    def column(self, words: str) -> str | None:
        return stem_match(strip_articles(words.strip("«» ")), self.header)

    def x(self) -> str | None:
        return next((name for index, name in enumerate(self.header) if not self.numeric(index)), None)


def _kind(text: str) -> str | None:
    return next((name for name, words in TYPES if re.search(words, text)), None)


def _columns(words: str, board: Board) -> list[str] | None:
    """The data columns `words` name ("dei costi", "vendite e costi"), None when a word names none."""
    text = re.sub(r"\b(?:dei|delle|degli|del|della|dello|di|con|il|lo|la|i|gli|le|l'|un|una|of|the|for|with|all|tutti|"
                  r"tutte|valori|values|mensili|monthly|nel|nella|sul|sulla|grafico|chart)\b", " ", words)
    parts = [part for part in re.split(r"[\s,]+|\b(?:e|and|ed)\b", text) if part.strip()]
    found = [board.column(part) for part in parts]
    return found if found and None not in found else None


def _line(kind: str, board: Board, ys: list[str], x: str | None, title: str = "", agg: str = "") -> str:
    parts = ["stacked" if kind == "stacked" else kind]
    if x and kind not in ("kpi", "table"):
        parts.append(f"x={x}")
    if ys and kind != "table":
        parts.append("y=" + ",".join(ys))
    if agg:
        parts.append(f"agg={agg}")
    if len(board.paths) > 1:
        parts.append(f"data={board.path}")
    if title:
        parts.append(f"title={title}")
    return " ".join(parts)


def _strip_types(text: str) -> str:
    for _, words in TYPES:
        text = re.sub(words, " ", text)
    return text


def _add(clause: str, board: Board) -> Step | None:
    text = plain(clause)
    match = _ADD.match(text)
    kind = _kind(text) or "bar"
    title = (quoted(clause) or [""])[-1]
    rest = re.sub(r"«[^»]*»", " ", _strip_types(match.group("rest")))
    rest = re.sub(r"\b(?:intitolato|chiamato|titled|called|con\s+(?:il\s+)?titolo|with\s+(?:the\s+)?title)\b", " ", rest)
    if kind == "table":
        if re.sub(r"\b(?:con|di|dei|delle|with|of|all|the|tutti|i|dati|data|tutte|le|righe|rows)\b", " ", rest).strip():
            return None
        return Step([{"op": "add", "text": _line("table", board, [], None, title)}], "added a table of the data")
    agg = ""
    if kind == "kpi":
        agg = next((name for name, words in AGG if re.search(words, rest)), "sum")
        for _, words in AGG:
            rest = re.sub(words, " ", rest)
    by = re.search(r"\s(?:per|by|per\s+ogni|for\s+each)\s+(?P<x>[\w' ]+)$", rest)
    x = board.column(by.group("x")) if by else board.x()
    if by:
        rest = rest[:by.start()]
    ys = _columns(rest, board) if rest.strip() else None
    if not ys or (by and x is None) or any(not board.numeric(board.header.index(name)) for name in ys):
        return None
    if kind == "kpi" and not title:
        names = " ".join(ys)
        title = {"sum": f"Totale {names}", "avg": f"Media {names}"}.get(agg, "") if re.search(
            r"\b(?:il|la|delle|dei|con)\b", text) else {"sum": f"Total {names}", "avg": f"Average {names}"}.get(agg, "")
    line = _line(kind, board, ys, x, title, agg)
    return Step([{"op": "add", "text": line}], f"added the chart «{line}»")


def _which(words: str, n: str | None, board: Board) -> int | None:
    """The chart (1-based) a request names: its number, its type or a column it shows, or the only one."""
    if n:
        found = position(n, len(board.charts))
        return found if found and 1 <= found <= len(board.charts) else None
    text = words.strip()
    kind = _kind(text)
    if kind:
        hits = [at for at, chart in enumerate(board.charts, 1) if chart.get("type") == kind]
        return hits[0] if len(hits) == 1 else None
    cols = _columns(text, board) if text and re.search(r"\w", text) else None
    if cols:
        hits = [at for at, chart in enumerate(board.charts, 1) if set(cols) <= set(_ys(chart))]
        return hits[0] if len(hits) == 1 else None
    return 1 if len(board.charts) == 1 and not re.search(r"\w", text) else None


def _ys(chart: dict) -> list[str]:
    y = chart.get("y")
    return [str(value) for value in (y if isinstance(y, list) else [y] if y else [])]


def _retyped(chart: dict, kind: str, board: Board, ys: list[str] | None = None) -> str:
    return _line(kind, board, ys or _ys(chart), chart.get("x"), chart.get("title") or "", chart.get("agg") or "")


def read(clause: str, files: dict[str, str], context: dict[str, Any]) -> Step | None:
    board = Board(files)
    text = plain(clause)
    match = _TYPE.match(text)
    if match and board.charts:
        at, kind = _which(match.group("which"), match.group("n") or match.group("o"), board), _kind(match.group("t"))
        if at is None or kind is None or kind in ("kpi", "table") or board.charts[at - 1].get("type") == kind:
            return None
        return Step([{"op": "replace", "at": at, "text": _retyped(board.charts[at - 1], kind, board)}],
                    f"chart {at} is now a {kind} chart")
    match = _TOGETHER.match(text)
    if match:
        cols = _columns(match.group("cols"), board)
        if not cols or len(cols) < 2:
            return None
        kind = _kind(match.group("rest")) or None
        hits = [at for at, chart in enumerate(board.charts, 1) if set(_ys(chart)) & set(cols) and (
            kind is None or chart.get("type") == kind)]
        if len(hits) == 1:
            chart = board.charts[hits[0] - 1]
            return Step([{"op": "replace", "at": hits[0], "text": _retyped(chart, kind or chart.get("type", "bar"), board,
                                                                         cols)}],
                        f"chart {hits[0]} shows {', '.join(cols)}")
        return Step([{"op": "add", "text": _line(kind or "bar", board, cols, board.x())}],
                    f"added a {kind or 'bar'} chart of {', '.join(cols)}") if not hits else None
    match = _DELETE.match(text)
    if match and board.charts:
        at = _which(match.group("which"), match.group("n"), board)
        if at is None or len(board.charts) < 2:
            return None
        return Step([{"op": "delete", "at": at}], f"deleted chart {at}")
    if _ADD.match(text):
        return _add(clause, board)
    match = _TITLE.match(text)
    if match and re.search(r"titolo|title|nome|name", text):
        title = (quoted(clause) or [match.group("t")])[-1].strip("«» ")
        return Step([{"op": "rename", "text": title}], f"title «{title}»") if title else None
    match = _DATA_ROW.match(text)
    if match and board.header:
        return _data_row(clause, match, board)
    match = _VALUE.match(text)
    if match and board.header:
        col, label = board.column(match.group("col")), strip_articles(match.group("row"))
        x = board.x()
        labels = [row[board.header.index(x)] if x and board.header.index(x) < len(row) else "" for row in board.rows[1:]]
        named = stem_match(label, [name for name in labels if name]) if x else None
        if col is None or named is None or labels.count(named) != 1:
            return None
        cell = sheet_model.cell_name(labels.index(named) + 1, board.header.index(col))
        value = value_text(match.group("v"))
        return Step([{"op": "set", "at": cell, "text": value}], f"{col} of {named} = {value}")
    return None


def _data_row(clause: str, match: re.Match, board: Board) -> Step | None:
    label = match.group("label")
    at = clause.lower().find(label)
    label = clause[at:at + len(label)] if at >= 0 else label
    values: dict[str, str] = {}
    for piece in re.split(r"\s*(?:,|;|\be\b|\band\b|\bcon\b|\bwith\b)\s*", match.group("vals")):
        if not piece.strip():
            continue
        named = re.fullmatch(r"(?P<name>[^\d=:]+?)\s*(?::|=|\ba\b|\bdi\b)?\s*(?P<v>-?[\d.,]+)", piece.strip()) or \
            re.fullmatch(r"(?P<v>-?[\d.,]+)\s+(?:di\s+)?(?P<name>[^\d]+)", piece.strip())
        col = board.column(named.group("name")) if named else None
        if col is None:
            return None
        values[col] = value_text(named.group("v"))
    x = board.x()
    if not values or x is None or x in values:
        return None
    row = [label if name == x else values.get(name, "") for name in board.header]
    out = io.StringIO()
    csv.writer(out, lineterminator="").writerow(row)
    return Step([{"op": "add_row", "text": out.getvalue()}], f"added the data row {out.getvalue()}")
