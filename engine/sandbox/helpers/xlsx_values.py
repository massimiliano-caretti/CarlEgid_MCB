"""
Cached values for the formulas of the .xlsx files CarlEgid writes (standard library only: also run by the agent's Python).

openpyxl writes a formula with an empty value, so readers that do not recalculate (pandas, openpyxl data_only=True,
file previewers, mobile viewers) see an empty cell. This module computes the formulas of a small, safe subset and puts
their values into the saved file; Excel and LibreOffice still recalculate everything on open (fullCalcOnLoad).

  with_cached_values(workbook, fallback=None)   the .xlsx bytes of an openpyxl Workbook with the values filled in,
                                                how many formulas got a value and how many did not
  evaluate(sheets, fallback=None)               {(sheet, "A1"): value} of the formulas, and how many got none
  fill_xlsx(data, values)                       the .xlsx bytes with those values written next to their formulas

The subset: numbers, text, TRUE / FALSE, + - * / ^ & %, comparisons (= <> < > <= >=), cell references and ranges on
the same sheet or another one ('My sheet'!A1:B3), SUM, AVERAGE, MIN, MAX, COUNT, ROUND, IF and ABS. Errors follow
Excel: a division by zero is the error value #DIV/0! (written as an error, as Excel shows it), text in arithmetic is
#VALUE!. Anything else (another function, an array formula, a whole column, a cycle, a reference to such a cell) gets
no value, as before, and is counted as skipped. The page's own last value (`fallback`) fills a skipped formula when the
caller has one. Never used on files a user supplied: only on workbooks CarlEgid has just built.
"""

from __future__ import annotations

import datetime as dt
import io
import math
import re
import zipfile
from collections import namedtuple
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from xml.etree import ElementTree
from xml.sax.saxutils import escape

MAX_RANGE = 1_000_000          # cells in one range; a bigger one is skipped
MAX_FORMULA = 8192
EPOCH = dt.datetime(1899, 12, 30)
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class Unsupported(Exception):
    """The formula is outside the subset (or depends on one that is): no cached value."""


@dataclass(frozen=True)
class Error:
    code: str          # "#DIV/0!", "#VALUE!", "#NUM!"


Ref = namedtuple("Ref", "sheet top left bottom right")         # a cell or a range, rows and columns from 1


DIV0, VALUE, NUM = Error("#DIV/0!"), Error("#VALUE!"), Error("#NUM!")
ERRORS = {"#DIV/0!", "#VALUE!", "#NUM!", "#N/A", "#REF!", "#NAME?", "#NULL!"}


@lru_cache(maxsize=1 << 16)
def split_address(text: str) -> tuple[int, int]:
    found = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?([0-9]{1,7})", text)
    if not found or int(found.group(2)) == 0:
        raise Unsupported(text)
    column = 0
    for letter in found.group(1).upper():
        column = column * 26 + ord(letter) - 64
    return int(found.group(2)), column


def column_letters(column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


# --------------------------------------------------------------------------- tokens and parsing

_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<string>"(?:[^"]|"")*")
  | (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?\$?[A-Za-z]{1,3}\$?[0-9]{1,7}(?::\$?[A-Za-z]{1,3}\$?[0-9]{1,7})?)
        (?![\w(!])
  | (?P<number>(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)
  | (?P<call>[A-Za-z_][\w.]*)\s*\(
  | (?P<name>[A-Za-z_][\w.]*)
  | (?P<op><>|<=|>=|[-+*/^&=<>%(),])
""", re.VERBOSE)


def tokens(formula: str) -> list[tuple[str, str]]:
    out, at = [], 0
    while at < len(formula):
        found = _TOKEN.match(formula, at)
        if not found:
            raise Unsupported(formula[at:at + 10])
        kind = found.lastgroup
        if kind != "space":
            out.append((kind, found.group(kind)))
        at = found.end()
    return out


class Parser:
    """Excel's precedence: comparison < & < + - < * / < ^ < unary - < %."""

    COMPARE = ("=", "<>", "<", ">", "<=", ">=")

    def __init__(self, formula: str, sheet: str, sheets: dict[str, str]):
        self.items = tokens(formula)
        self.at = 0
        self.sheet = sheet
        self.sheets = sheets          # lower-case name -> the workbook's name

    def peek(self):
        return self.items[self.at] if self.at < len(self.items) else ("end", "")

    def take(self, value: str | None = None):
        item = self.peek()
        if item[0] == "end" or (value is not None and item != ("op", value)):
            raise Unsupported(f"expected {value}")
        self.at += 1
        return item

    def parse(self):
        node = self.binary(0)
        if self.peek()[0] != "end":
            raise Unsupported("trailing text")
        return node

    LEVELS = (COMPARE, ("&",), ("+", "-"), ("*", "/"), ("^",))

    def binary(self, level: int):
        if level == len(self.LEVELS):
            return self.unary()
        node = self.binary(level + 1)
        while self.peek()[0] == "op" and self.peek()[1] in self.LEVELS[level]:
            operator = self.take()[1]
            node = ("bin", operator, node, self.binary(level + 1))
        return node

    def unary(self):
        if self.peek() in (("op", "-"), ("op", "+")):
            return ("neg" if self.take()[1] == "-" else "pos", self.unary())
        return self.postfix()

    def postfix(self):
        node = self.atom()
        while self.peek() == ("op", "%"):
            self.take()
            node = ("pct", node)
        return node

    def atom(self):
        kind, text = self.take()
        if kind == "number":
            return ("const", float(text))
        if kind == "string":
            return ("const", text[1:-1].replace('""', '"'))
        if kind == "name" and text.upper() in ("TRUE", "FALSE"):
            return ("const", text.upper() == "TRUE")
        if kind == "ref":
            return ("ref", self.reference(text))
        if kind == "call":
            return self.call(text.upper())
        if (kind, text) == ("op", "("):
            node = self.binary(0)
            self.take(")")
            return node
        raise Unsupported(text)

    def reference(self, text: str) -> Ref:
        sheet = self.sheet
        if "!" in text:
            name, text = text.rsplit("!", 1)
            if name.startswith("'"):
                name = name[1:-1].replace("''", "'")
            if name.lower() not in self.sheets:
                raise Unsupported(f"no sheet {name}")
            sheet = self.sheets[name.lower()]
        first, _, last = text.partition(":")
        top, left = split_address(first)
        bottom, right = split_address(last) if last else (top, left)
        top, bottom = min(top, bottom), max(top, bottom)
        left, right = min(left, right), max(left, right)
        if (bottom - top + 1) * (right - left + 1) > MAX_RANGE:
            raise Unsupported("range too big")
        return Ref(sheet, top, left, bottom, right)

    def call(self, name: str):
        if name not in FUNCTIONS:
            raise Unsupported(name)
        arguments = []
        if self.peek() != ("op", ")"):
            while True:
                arguments.append(self.binary(0))
                if self.peek() != ("op", ","):
                    break
                self.take(",")
        self.take(")")
        return ("call", name, arguments)


def references(node) -> list[Ref]:
    if node[0] == "ref":
        return [node[1]]
    if node[0] == "call":
        return [ref for argument in node[2] for ref in references(argument)]
    return [ref for child in node[1:] if isinstance(child, tuple) for ref in references(child)]


def number(value):
    """A scalar as a number, or an Error."""
    if isinstance(value, Error):
        return value
    if value is None:
        return 0.0
    if isinstance(value, (bool, int, float)):
        return float(value)
    try:
        return float(str(value).strip()) if str(value).strip() else VALUE
    except ValueError:
        return VALUE


def text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.15g}"
    return str(value)


def truth(value):
    if isinstance(value, Error):
        return value
    if isinstance(value, str):
        upper = value.strip().upper()
        return VALUE if upper not in ("TRUE", "FALSE") else upper == "TRUE"
    found = number(value)
    return found if isinstance(found, Error) else found != 0


def _rank(value) -> int:
    return 2 if isinstance(value, bool) else 1 if isinstance(value, str) else 0


def compare(operator: str, left, right):
    if left is None:
        left = "" if isinstance(right, str) else False if isinstance(right, bool) else 0.0
    if right is None:
        right = "" if isinstance(left, str) else False if isinstance(left, bool) else 0.0
    if _rank(left) != _rank(right):
        left, right = _rank(left), _rank(right)
    elif isinstance(left, str):
        left, right = left.lower(), right.lower()
    return {"=": left == right, "<>": left != right, "<": left < right, ">": left > right,
            "<=": left <= right, ">=": left >= right}[operator]


def arithmetic(operator: str, left, right):
    a, b = number(left), number(right)
    if isinstance(a, Error):
        return a
    if isinstance(b, Error):
        return b
    if operator == "/":
        return DIV0 if b == 0 else a / b
    if operator == "^":
        if a == 0 and b < 0:
            return DIV0
        try:
            result = a ** b
        except (OverflowError, ZeroDivisionError):
            return NUM
        return NUM if isinstance(result, complex) else result
    return a + b if operator == "+" else a - b if operator == "-" else a * b


def finite(value):
    return NUM if isinstance(value, float) and not math.isfinite(value) else value


# --------------------------------------------------------------------------- functions

def _numbers(context, arguments):
    """The numbers SUM / MIN / MAX / AVERAGE see: in ranges only numbers, direct arguments converted."""
    found = []
    for argument in arguments:
        if argument[0] == "ref":
            for value in context.cells(argument[1]):
                if isinstance(value, Error):
                    return value
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    found.append(float(value))
            continue
        value = number(context.scalar(argument))
        if isinstance(value, Error):
            return value
        found.append(value)
    return found


def _count(context, arguments) -> float:
    """COUNT: numbers in ranges; typed numbers, TRUE / FALSE and numeric text among the direct arguments."""
    total = 0
    for argument in arguments:
        if argument[0] == "ref":
            total += sum(1 for value in context.cells(argument[1])
                         if isinstance(value, (int, float)) and not isinstance(value, bool))
            continue
        value = context.scalar(argument)
        total += isinstance(number(value) if isinstance(value, str) else value, (bool, int, float))
    return float(total)


def _round(value, digits) -> float:
    exponent = Decimal(1).scaleb(-int(digits))
    return float(Decimal(repr(value)).quantize(exponent, rounding=ROUND_HALF_UP))


def call(context, name: str, arguments: list):
    if name == "IF":
        if not 1 < len(arguments) < 4:
            raise Unsupported("IF arguments")
        condition = truth(context.scalar(arguments[0]))
        if isinstance(condition, Error):
            return condition
        if condition:
            return context.scalar(arguments[1])
        return context.scalar(arguments[2]) if len(arguments) == 3 else False
    if name == "COUNT":
        return _count(context, arguments)
    if name in ("ROUND", "ABS"):
        if len(arguments) != (2 if name == "ROUND" else 1):
            raise Unsupported(f"{name} arguments")
        values = [number(context.scalar(argument)) for argument in arguments]
        if any(isinstance(value, Error) for value in values):
            return next(value for value in values if isinstance(value, Error))
        if name == "ABS":
            return abs(values[0])
        try:
            return _round(values[0], values[1])
        except (ArithmeticError, ValueError):
            return NUM
    if not arguments:
        raise Unsupported(f"{name} without arguments")
    found = _numbers(context, arguments)
    if isinstance(found, Error):
        return found
    if name == "SUM":
        return math.fsum(found)
    if name == "AVERAGE":
        return math.fsum(found) / len(found) if found else DIV0
    return (min(found) if name == "MIN" else max(found)) if found else 0.0


FUNCTIONS = frozenset(("SUM", "AVERAGE", "MIN", "MAX", "COUNT", "ROUND", "IF", "ABS"))


# --------------------------------------------------------------------------- evaluation

class Context:
    def __init__(self, sheets: dict[str, dict], results: dict):
        self.sheets = sheets
        self.results = results         # (sheet, address) -> computed value (formula cells)

    def value(self, sheet: str, row: int, column: int):
        address = f"{column_letters(column)}{row}"
        raw = self.sheets[sheet].get(address)
        if is_formula(raw):
            if (sheet, address) not in self.results:
                raise Unsupported(f"{sheet}!{address} has no value")
            return self.results[(sheet, address)]
        return plain(raw)

    def cells(self, ref: Ref):
        cells = self.sheets[ref.sheet]
        if (ref.bottom - ref.top + 1) * (ref.right - ref.left + 1) > len(cells):
            for address in list(cells):
                row, column = split_address(address)
                if ref.top <= row <= ref.bottom and ref.left <= column <= ref.right:
                    yield self.value(ref.sheet, row, column)
            return
        for row in range(ref.top, ref.bottom + 1):
            for column in range(ref.left, ref.right + 1):
                yield self.value(ref.sheet, row, column)

    def scalar(self, node):
        kind = node[0]
        if kind == "const":
            return node[1]
        if kind == "ref":
            ref = node[1]
            if (ref.top, ref.left) != (ref.bottom, ref.right):
                raise Unsupported("a range where one value is needed")
            return self.value(ref.sheet, ref.top, ref.left)
        if kind in ("neg", "pos", "pct"):
            found = number(self.scalar(node[1]))
            if isinstance(found, Error):
                return found
            return -found if kind == "neg" else found / 100 if kind == "pct" else found
        if kind == "call":
            return finite(call(self, node[1], node[2]))
        operator, left, right = node[1], self.scalar(node[2]), self.scalar(node[3])
        for side in (left, right):
            if isinstance(side, Error):
                return side
        if operator == "&":
            return text(left) + text(right)
        if operator in Parser.COMPARE:
            return compare(operator, left, right)
        return finite(arithmetic(operator, left, right))


def is_formula(raw) -> bool:
    return isinstance(raw, str) and raw.startswith("=") and len(raw) > 1


def plain(raw):
    """A stored cell as a value of the evaluator (dates as Excel's serial numbers, error text as Error)."""
    if isinstance(raw, dt.datetime):
        return (raw - EPOCH).total_seconds() / 86400
    if isinstance(raw, dt.date):
        return float((dt.datetime(raw.year, raw.month, raw.day) - EPOCH).days)
    if isinstance(raw, dt.time):
        return (raw.hour * 3600 + raw.minute * 60 + raw.second) / 86400
    if isinstance(raw, int) and not isinstance(raw, bool):
        return float(raw)
    if isinstance(raw, str) and raw in ERRORS:
        return Error(raw)
    return raw


def _dependencies(node, formulas: dict[str, dict]) -> list[tuple[str, str]]:
    """The formula cells a parsed formula reads (a range is walked or the sheet's formulas scanned: the smaller)."""
    found = []
    for ref in references(node):
        members = formulas.get(ref.sheet, {})
        if (ref.bottom - ref.top + 1) * (ref.right - ref.left + 1) > len(members):
            found += [(ref.sheet, address) for (row, column), address in members.items()
                      if ref.top <= row <= ref.bottom and ref.left <= column <= ref.right]
        else:
            found += [(ref.sheet, members[(row, column)]) for row in range(ref.top, ref.bottom + 1)
                      for column in range(ref.left, ref.right + 1) if (row, column) in members]
    return found


def evaluate(sheets: dict[str, dict], fallback: dict | None = None) -> tuple[dict, int]:
    """
    {(sheet, address): value} for the formulas of `sheets` ({name: {"A1": raw value or "=formula"}}), and how many
    formulas got no value. The dependencies are walked depth first without recursion (a long running total is fine);
    the cells of a cycle get no value. `fallback` {(sheet, address): value} fills a formula outside the subset.
    """
    fallback = fallback or {}
    names = {name.lower(): name for name in sheets}
    parsed, failed, everything = {}, set(), []
    sheet_cells: dict[str, dict] = {}
    for sheet, cells in sheets.items():
        for address, raw in cells.items():
            if not is_formula(raw):
                continue
            sheet_cells.setdefault(sheet, {})[split_address(address)] = address
            everything.append((sheet, address))
            try:
                if len(raw) > MAX_FORMULA:
                    raise Unsupported("too long")
                parsed[(sheet, address)] = Parser(raw[1:], sheet, names).parse()
            except (Unsupported, RecursionError):
                failed.add((sheet, address))
    results: dict = {}
    context = Context(sheets, results)
    done: set = set()

    def finish(key) -> None:
        if key not in failed:
            try:
                found = context.scalar(parsed[key])
                results[key] = 0.0 if found is None else found          # =A1 of an empty cell shows 0
            except (Unsupported, RecursionError, ArithmeticError, ValueError, TypeError):
                failed.add(key)
        if key in failed and key in fallback:
            results[key] = plain(fallback[key])
        done.add(key)

    for start in everything:
        if start in done:
            continue
        if start in failed:
            finish(start)
            continue
        stack = [(start, iter(_dependencies(parsed[start], sheet_cells)))]
        open_keys = {start}
        while stack:
            key, pending = stack[-1]
            dep = next(pending, None)
            if dep is None:
                stack.pop()
                open_keys.discard(key)
                finish(key)
            elif dep in done:
                continue
            elif dep in open_keys:                   # a cycle: every cell on it stays without a value
                keys = [item[0] for item in stack]
                failed.update(keys[keys.index(dep):])
            elif dep in failed:
                finish(dep)
            else:
                stack.append((dep, iter(_dependencies(parsed[dep], sheet_cells))))
                open_keys.add(dep)
    return results, len(everything) - len(results)


# --------------------------------------------------------------------------- the .xlsx file

_CELL = re.compile(r'<c r="(?P<ref>[A-Z]{1,3}[0-9]{1,7})"(?P<attrs>[^>]*)>(?P<f><f(?P<fattrs>[^>]*)>[^<]*</f>)'
                   r'(?:<v\s*/>|<v></v>)?</c>')
_TYPE = re.compile(r'\s+t="[^"]*"')


def _sheet_paths(archive: zipfile.ZipFile) -> dict[str, str]:
    """Sheet name -> its XML part, from xl/workbook.xml and its relationships."""
    book = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels.iter(f"{PACKAGE_REL}Relationship")}
    paths = {}
    for sheet in book.iter(f"{MAIN}sheet"):
        target = targets.get(sheet.get(f"{REL}id"), "")
        paths[sheet.get("name")] = target.lstrip("/") if target.startswith("/") else "xl/" + target
    return paths


def _cached(value) -> tuple[str, str] | None:
    """The cell type and the <v> text of a value."""
    if isinstance(value, Error):
        return "e", value.code
    if isinstance(value, bool):
        return "b", "1" if value else "0"
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return "e", NUM.code
        value = float(value)
        return "n", str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, str):
        return "str", escape(value)
    return None


def fill_xlsx(data: bytes, values: dict) -> bytes:
    """The .xlsx with <v> written for every (sheet, address) of `values` whose cell holds a plain formula."""
    by_sheet: dict[str, dict] = {}
    for (sheet, address), value in values.items():
        found = _cached(value)
        if found:
            by_sheet.setdefault(sheet, {})[address] = found
    if not by_sheet:
        return data
    source = zipfile.ZipFile(io.BytesIO(data))
    parts = {path: by_sheet[name] for name, path in _sheet_paths(source).items() if name in by_sheet}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            body = source.read(item.filename)
            if item.filename in parts:
                body = _fill_part(body.decode("utf-8"), parts[item.filename]).encode("utf-8")
            target.writestr(item, body)
    return out.getvalue()


def _fill_part(xml: str, cells: dict) -> str:
    def put(found: re.Match) -> str:
        cached = cells.get(found.group("ref"))
        if cached is None or 't="array"' in found.group("fattrs") or 't="shared"' in found.group("fattrs"):
            return found.group(0)
        kind, body = cached
        attrs = _TYPE.sub("", found.group("attrs")) + ("" if kind == "n" else f' t="{kind}"')
        return f'<c r="{found.group("ref")}"{attrs}>{found.group("f")}<v>{body}</v></c>'

    return _CELL.sub(put, xml)


def _raw(cell):
    """An openpyxl cell's content for evaluate (an array formula is an object: "=\\0" never parses, so skipped)."""
    return "=\x00" if cell.data_type == "f" and not isinstance(cell.value, str) else cell.value


def with_cached_values(workbook, fallback: dict | None = None) -> tuple[bytes, int, int]:
    """Save an openpyxl Workbook CarlEgid built, with the cached values of its formulas (and the counts)."""
    sheets = {sheet.title: {cell.coordinate: _raw(cell) for cell in sheet._cells.values() if cell.value is not None}
              for sheet in workbook.worksheets}
    out = io.BytesIO()
    workbook.save(out)
    try:
        values, skipped = evaluate(sheets, fallback)
        return fill_xlsx(out.getvalue(), values), len(values), skipped
    except Exception:          # noqa: BLE001 - a defect here must never cost the file: saved without values, as before
        return out.getvalue(), 0, sum(is_formula(raw) for cells in sheets.values() for raw in cells.values())
