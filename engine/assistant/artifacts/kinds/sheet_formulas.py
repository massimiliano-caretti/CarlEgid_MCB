"""
Formulas of the spreadsheet kind between CarlEgid's page and .xlsx files.

The page's engine (assets/formula*.js) reads Excel's English names and the names of assets/formula_names.json (SOMMA,
CERCA.VERT...; ";" between arguments). An .xlsx stores only English names, "," separators and a prefix on the functions
newer than Excel 2007 (_xlfn.XLOOKUP, _xlfn._xlws.FILTER), or Excel shows #NAME?.

  aliases()              {name in another language (accents optional): English name}
  alias_script()         the line that hands those names to the page's engine (after formula.js)
  to_excel(formula)      "=SOMMA(A1;B1)" -> "=SUM(A1,B1)", VERO / FALSO -> TRUE / FALSE,
                         "=FILTER(...)" -> "=_xlfn._xlws.FILTER(...)"
  from_excel(formula)    the prefixes removed again
  implied_format(f)      the number format a formula's result takes in a cell without one (=TODAY(): date)
Text inside "..." is never changed.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import cache

from engine.assistant.artifacts.kinds.base import ASSETS

NAMES_FILE = "formula_names.json"
# Excel 2010+ functions: written with _xlfn. (the sheet-only ones with _xlfn._xlws.)
NEWER = frozenset((
    "XLOOKUP XMATCH IFS SWITCH XOR IFNA MAXIFS MINIFS CONCAT TEXTJOIN UNIQUE SORTBY SEQUENCE RANDARRAY STDEV.S STDEV.P "
    "VAR.S VAR.P MODE.SNGL PERCENTILE.INC PERCENTILE.EXC QUARTILE.INC QUARTILE.EXC RANK.EQ RANK.AVG CEILING.MATH "
    "FLOOR.MATH ISOWEEKNUM DAYS NUMBERVALUE UNICHAR UNICODE ISFORMULA TEXTBEFORE TEXTAFTER TEXTSPLIT TAKE DROP VSTACK "
    "HSTACK CHOOSECOLS CHOOSEROWS AGGREGATE").split())
SHEET_ONLY = frozenset(("FILTER", "SORT"))
_STRING = re.compile(r'("(?:[^"]|"")*")')
_CALL = re.compile(r"(?<![A-Za-z0-9_.À-ɏ])([A-Za-z_À-ɏ][A-Za-z0-9_.À-ɏ]*)(\s*\()")
_BOOLEAN = re.compile(r"(?<![A-Za-z0-9_.!$'])(VERO|FALSO)(?![A-Za-z0-9_.(!])", re.IGNORECASE)
_PREFIX = re.compile(r"_xlfn\.(?:_xlws\.)?", re.IGNORECASE)
# as the page's sheet_format.js: a date function's result shown as a date, as Excel and Sheets do
DATED = {"TODAY": "date", "DATE": "date", "DATEVALUE": "date", "EDATE": "date", "EOMONTH": "date", "WORKDAY": "date",
         "WORKDAY.INTL": "date", "NOW": "datetime", "TIME": "time", "TIMEVALUE": "time"}
_OUTER = re.compile(r"^=\s*([A-Za-z_À-ɏ][A-Za-z0-9_.À-ɏ]*)\s*\(")


def plain(name: str) -> str:
    """Upper case without accents (PIÙ -> PIU)."""
    return "".join(char for char in unicodedata.normalize("NFD", name.upper()) if unicodedata.category(char) != "Mn")


@cache
def aliases() -> dict[str, str]:
    table = json.loads((ASSETS / NAMES_FILE).read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for language, names in table.items():
        if language == "about" or not isinstance(names, dict):
            continue
        for alias, target in names.items():
            found[alias.upper()] = target
            found[plain(alias)] = target
    return found


def alias_script() -> str:
    return f"CarlEgidFormula.ALIASES = {json.dumps(aliases(), ensure_ascii=False, separators=(',', ':'))};"


def _outside_strings(formula: str, change) -> str:
    return "".join(part if index % 2 else change(part) for index, part in enumerate(_STRING.split(formula)))


def _separators(part: str, depth: list[int]) -> str:
    out = []
    for char in part:
        if char == "{":
            depth[0] += 1
        elif char == "}":
            depth[0] = max(0, depth[0] - 1)
        out.append("," if char == ";" and depth[0] == 0 else char)
    return "".join(out)


def to_excel(formula: str) -> str:
    names = aliases()
    depth = [0]

    def change(part: str) -> str:
        def call(found: re.Match) -> str:
            name = _PREFIX.sub("", found.group(1)).upper()
            name = names.get(name) or names.get(plain(name)) or name
            prefix = "_xlfn._xlws." if name in SHEET_ONLY else "_xlfn." if name in NEWER else ""
            return prefix + name + found.group(2)
        part = _BOOLEAN.sub(lambda found: "TRUE" if found.group(1).upper() == "VERO" else "FALSE", _CALL.sub(call, part))
        return _separators(part, depth)

    return _outside_strings(formula, change)


def implied_format(formula) -> str | None:
    found = _OUTER.match(formula) if isinstance(formula, str) else None
    if not found:
        return None
    name = _PREFIX.sub("", found.group(1)).upper()
    return DATED.get(aliases().get(name) or aliases().get(plain(name)) or name)


def from_excel(formula: str) -> str:
    return _outside_strings(formula, lambda part: _PREFIX.sub("", part))
