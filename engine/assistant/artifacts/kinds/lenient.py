"""
Forgiving readers for what a small local model writes (docs/ARTIFACTS.md §5 "simple sources"): the kinds repair what
they safely can instead of refusing, and say what is wrong in a few short, specific lines when they cannot.

  strip_fences(text)            the text without a ```lang ... ``` wrapper (the whole file fenced, as models do)
  loads(text, path)             (value, problems): JSON after removing fences, // and /* */ comments, trailing commas
                                and smart quotes; problems name the line and column when it still cannot be read
  number(text, decimal_comma)   a float from "1.234,56", "1,5", "€ 12,50", "12,5 %", "-3", "(4)"... or None
  rows(text)                    rows of cells from CSV (separator , ; tab or | sniffed), or from a Markdown table
  looks_like_json(text)         the text starts like a JSON object or list
  short(problems)               at most 3 problems, "(and N more)" after them
"""

from __future__ import annotations

import json
import re

MAX_SHOWN = 3
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})[^\n]*\n(.*?)\n?\s*\1\s*$", re.S)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "«": '"', "»": '"'})
_MD_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_CURRENCY = "€$£¥"


def strip_fences(text: str) -> str:
    found = _FENCE.match(text or "")
    return found.group(2) if found else (text or "")


def _without_comments(text: str) -> str:
    """// and /* */ comments removed outside strings."""
    out, i, quote = [], 0, False
    while i < len(text):
        char = text[i]
        if quote:
            out.append(char)
            if char == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif char == '"':
                quote = False
        elif char == '"':
            quote = True
            out.append(char)
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(char)
        i += 1
    return "".join(out)


def looks_like_json(text: str) -> bool:
    return strip_fences(text).lstrip()[:1] in ("{", "[")


def loads(text: str, path: str) -> tuple[object, list[str]]:
    body = strip_fences(text or "").strip()
    try:
        return json.loads(body), []
    except ValueError:
        pass
    repaired = _TRAILING_COMMA.sub(r"\1", _without_comments(body.translate(_SMART)))
    try:
        return json.loads(repaired), []
    except ValueError as error:
        line = getattr(error, "lineno", 0)
        column = getattr(error, "colno", 0)
        reason = getattr(error, "msg", str(error))
        return None, [f"{path} line {line} column {column}: {reason}"]


def number(text: str, decimal_comma: bool | None = None) -> tuple[float, str] | None:
    """(value, format) of a number written by a person: format "currency", "percent" or "" (plain); None for text.
    decimal_comma: True when the file writes decimals with a comma (a ; separated file), None to guess."""
    value = str(text).strip().replace(" ", " ").replace("−", "-")
    if not value or len(value) > 40:
        return None
    kind = ""
    if value[0] in _CURRENCY or value[-1] in _CURRENCY:
        kind = "currency"
        value = value.strip(_CURRENCY + " ")
    if value.endswith("%"):
        kind = "percent"
        value = value[:-1].strip()
    negative = value.startswith("(") and value.endswith(")")
    value = value.strip("()").replace(" ", "").replace("'", "")
    if value[:1] in _CURRENCY:
        kind, value = "currency", value[1:]
    if not re.fullmatch(r"[-+]?(\d[\d.,]*|[.,]\d+)([eE][-+]?\d+)?", value):
        return None
    if "," in value and "." in value:
        decimal = "," if value.rfind(",") > value.rfind(".") else "."
    elif "," in value:
        groups = value.lstrip("+-").split(",")
        thousands = len(groups) > 2 or (len(groups) == 2 and len(groups[1]) == 3 and decimal_comma is not True)
        decimal = "" if thousands and decimal_comma is not True else ","
    elif value.count(".") > 1 or (decimal_comma is True and re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+", value)):
        decimal = ""                                # 1.234.567, or 4.200 where decimals take a comma: thousands
    else:
        decimal = "."
    if decimal == ",":
        value = value.replace(".", "").replace(",", ".")
    elif decimal == ".":
        value = value.replace(",", "")
    else:
        value = value.replace(",", "").replace(".", "")
    try:
        result = float(value)
    except ValueError:
        return None
    if negative:
        result = -result
    if kind == "percent":
        result /= 100
    return result, kind


def markdown_table(text: str) -> list[list[str]] | None:
    """The rows of a Markdown pipe table (the |---| line dropped), None when the text is not one."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2 or not lines[0].startswith("|") or not any(_MD_RULE.match(line) for line in lines[1:3]):
        return None
    found = []
    for line in lines:
        if _MD_RULE.match(line) or not line.startswith("|"):
            continue
        cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        found.append([cell.strip().replace("\\|", "|") for cell in cells])
    return found


def decimal_comma(text: str, separator: str) -> bool | None:
    """True when the file writes decimals with a comma (a ; file, or 3,5 numbers and no 3.5 ones), None to guess."""
    if separator == ";":
        return True
    if separator != "," and re.search(r"\d,\d{1,2}(?!\d)", text) and not re.search(r"\d\.\d{1,2}(?!\d)", text):
        return True
    return None


def rows(text: str) -> tuple[list[list[str]], str]:
    """(rows, separator) of CSV / TSV text or of a Markdown table; separator "|" for a table."""
    body = strip_fences(text or "").strip("﻿\n\r ")
    table = markdown_table(body)
    if table is not None:
        return table, "|"
    sample = "\n".join(body.splitlines()[:20])
    counts = {sep: sum(line.count(sep) for line in sample.splitlines()) for sep in (";", "\t", ",", "|")}
    separator = max(counts, key=lambda sep: (counts[sep], sep == ","))
    if counts[separator] == 0:
        separator = ","
    found = [split_line(line, separator) for line in body.splitlines()]
    return [row for row in found if any(cell for cell in row)], separator


def split_line(line: str, separator: str) -> list[str]:
    """One CSV line: "quoted" fields ("" inside), and a formula read to the separator outside its parentheses and
    strings, so =IF(A1>3,"x","y") stays whole in a comma file."""
    cells, i, size = [], 0, len(line)
    while i <= size:
        while i < size and line[i] == " ":
            i += 1
        if i < size and line[i] == '"':
            value, i = [], i + 1
            while i < size:
                if line[i] == '"' and i + 1 < size and line[i + 1] == '"':
                    value.append('"')
                    i += 2
                elif line[i] == '"':
                    i += 1
                    break
                else:
                    value.append(line[i])
                    i += 1
            end = line.find(separator, i)
            end = size if end < 0 else end
            cells.append("".join(value) + line[i:end].strip())
        else:
            start, depth, quoted = i, 0, False
            formula = line[i:i + 1] == "="
            while i < size:
                char = line[i]
                if formula and char == '"':
                    quoted = not quoted
                elif formula and not quoted and char == "(":
                    depth += 1
                elif formula and not quoted and char == ")":
                    depth -= 1
                elif char == separator and not quoted and depth <= 0:
                    break
                i += 1
            end = i
            cells.append(line[start:end].strip())
        i = end + 1
    return cells


def short(problems: list[str]) -> list[str]:
    if len(problems) <= MAX_SHOWN:
        return problems
    return problems[:MAX_SHOWN] + [f"(and {len(problems) - MAX_SHOWN} more)"]
