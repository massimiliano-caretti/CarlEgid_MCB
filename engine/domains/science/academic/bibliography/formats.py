"""The four formats (BibTeX / BibLaTeX, RIS, CSL-JSON, EndNote XML) read and written, detection and citation keys."""

from __future__ import annotations

import json
import re
from typing import Any

from engine.domains.science.academic.bibliography.common import (
    BIB_TO_CSL, BIB_TO_RIS, BibliographyError, CSL_TYPES, ENDNOTE_TYPES, MONTHS, RIS_TYPES, join_authors, plain,
    split_authors, year_of,
)


# --------------------------------------------------------------------------- #
# BibTeX / BibLaTeX
# --------------------------------------------------------------------------- #

def _value(text: str, start: int, strings: dict[str, str]) -> tuple[str, int]:
    """A field value starting at `start` ({...}, "...", a number or a macro, joined with #): (value, end index)."""
    parts, index = [], start
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            raise BibliographyError("unexpected end of the file inside a value")
        char = text[index]
        if char == "{":
            depth, begin = 1, index + 1
            index += 1
            while index < len(text) and depth:
                if text[index] == "\\":
                    index += 2
                    continue
                depth += {"{": 1, "}": -1}.get(text[index], 0)
                index += 1
            if depth:
                raise BibliographyError("unbalanced braces in a value")
            parts.append(text[begin:index - 1])
        elif char == '"':
            depth, begin = 0, index + 1
            index += 1
            while index < len(text) and not (text[index] == '"' and depth == 0):
                if text[index] == "\\":
                    index += 2
                    continue
                depth += {"{": 1, "}": -1}.get(text[index], 0)
                index += 1
            parts.append(text[begin:index])
            index += 1
        else:
            match = re.compile(r"[\w.:+/-]+").match(text, index)
            if not match:
                raise BibliographyError(f"unexpected character {char!r} in a value")
            word = match.group(0)
            parts.append(strings.get(word.lower(), MONTHS.get(word.lower(), word)))
            index = match.end()
        while index < len(text) and text[index].isspace():
            index += 1
        if index < len(text) and text[index] == "#":
            index += 1
            continue
        return "".join(parts), index


def parse_bibtex(text: str) -> list[dict]:
    """The entries of a .bib text (@string macros expanded, @comment / @preamble skipped)."""
    entries, strings, index = [], {}, 0
    while True:
        at = text.find("@", index)
        if at < 0:
            return entries
        match = re.compile(r"@\s*([A-Za-z]+)\s*([{(])").match(text, at)
        if not match:
            index = at + 1
            continue
        kind, opener = match.group(1).lower(), match.group(2)
        closer = "}" if opener == "{" else ")"
        line = text.count("\n", 0, at) + 1
        index = match.end()
        if kind in ("comment", "preamble"):
            depth = 1
            while index < len(text) and depth:
                depth += {opener: 1, closer: -1}.get(text[index], 0)
                index += 1
            continue
        if kind == "string":
            name = re.compile(r"\s*([\w.:-]+)\s*=").match(text, index)
            if not name:
                raise BibliographyError(f"line {line}: malformed @string")
            value, index = _value(text, name.end(), strings)
            strings[name.group(1).lower()] = value
            index = text.find(closer, index) + 1 or len(text)
            continue
        key_match = re.compile(r"\s*([^,\s]*)\s*,").match(text, index)
        if not key_match:
            raise BibliographyError(f"line {line}: an entry @{kind} without a key")
        entry = {"type": kind, "key": key_match.group(1), "fields": {}, "line": line}
        index = key_match.end()
        while True:
            while index < len(text) and (text[index].isspace() or text[index] == ","):
                index += 1
            if index >= len(text):
                raise BibliographyError(f"line {line}: entry {entry['key']!r} is not closed")
            if text[index] == closer:
                index += 1
                break
            field = re.compile(r"([\w.:+-]+)\s*=").match(text, index)
            if not field:
                raise BibliographyError(f"line {text.count(chr(10), 0, index) + 1}: malformed field in entry "
                                        f"{entry['key']!r}")
            value, index = _value(text, field.end(), strings)
            entry["fields"][field.group(1).lower()] = " ".join(value.split())
        entries.append(entry)


def write_bibtex(entries: list[dict]) -> str:
    blocks = []
    for entry in entries:
        lines = [f"@{entry['type']}{{{entry['key']},"]
        width = max((len(name) for name in entry["fields"]), default=0)
        for name, value in entry["fields"].items():
            lines.append(f"  {name.ljust(width)} = {{{value}}},")
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


# --------------------------------------------------------------------------- #
# RIS
# --------------------------------------------------------------------------- #

RIS_LINE = re.compile(r"^([A-Z][A-Z0-9])  -\s?(.*)$")


def parse_ris(text: str) -> list[dict]:
    entries, record, line_number = [], None, 0
    for line_number, raw in enumerate(text.splitlines(), 1):
        match = RIS_LINE.match(raw.rstrip())
        if not match:
            continue
        tag, value = match.group(1), match.group(2).strip()
        if tag == "TY":
            record = {"TY": value, "line": line_number, "tags": []}
        elif record is None:
            raise BibliographyError(f"line {line_number}: a {tag} tag before TY")
        elif tag == "ER":
            entries.append(_ris_entry(record, len(entries) + 1))
            record = None
        else:
            record["tags"].append((tag, value))
    if record is not None:
        raise BibliographyError(f"line {line_number}: the last record has no ER")
    return entries


def _ris_entry(record: dict, number: int) -> dict:
    fields: dict[str, str] = {}
    authors, editors, keywords = [], [], []
    start = end = key = ""
    for tag, value in record["tags"]:
        if tag in ("AU", "A1"):
            authors.append(value)
        elif tag in ("A2", "ED"):
            editors.append(value)
        elif tag in ("TI", "T1"):
            fields.setdefault("title", value)
        elif tag in ("JO", "JF", "T2", "JA", "BT"):
            fields.setdefault("journal" if record["TY"] in ("JOUR", "JFULL", "MGZN", "NEWS") else "booktitle", value)
        elif tag in ("PY", "Y1", "DA"):
            year = re.search(r"\d{4}", value)
            if year:
                fields.setdefault("year", year.group(0))
        elif tag == "SP":
            start = value
        elif tag == "EP":
            end = value
        elif tag == "KW":
            keywords.append(value)
        elif tag == "ID" and re.fullmatch(r"[^\s,{}]+", value):
            key = value
        else:
            name = {"VL": "volume", "IS": "number", "DO": "doi", "UR": "url", "PB": "publisher", "SN": "issn",
                    "AB": "abstract", "CY": "address", "N1": "note", "LA": "language"}.get(tag)
            if name:
                fields.setdefault(name, value)
    if authors:
        fields["author"] = " and ".join(authors)
    if editors:
        fields["editor"] = " and ".join(editors)
    if start:
        fields["pages"] = f"{start}--{end}" if end else start
    if keywords:
        fields["keywords"] = ", ".join(keywords)
    kind = RIS_TYPES.get(record["TY"], "misc")
    entry = {"type": kind, "key": key, "fields": fields, "line": record["line"]}
    entry["key"] = key or make_key(entry, number)
    return entry


def write_ris(entries: list[dict]) -> str:
    out = []
    for entry in entries:
        fields = entry["fields"]
        out.append(f"TY  - {BIB_TO_RIS.get(entry['type'], 'GEN')}")
        for family, given in split_authors(fields.get("author", "")):
            out.append(f"AU  - {family}, {given}".rstrip(", "))
        for tag, name in (("TI", "title"), ("T2", "journal"), ("T2", "journaltitle"), ("T2", "booktitle"),
                          ("PY", "year"), ("VL", "volume"), ("IS", "number"), ("PB", "publisher"), ("DO", "doi"),
                          ("UR", "url"), ("SN", "issn"), ("AB", "abstract")):
            if fields.get(name):
                out.append(f"{tag}  - {fields[name]}")
        pages = str(fields.get("pages") or "")
        if pages:
            first, *rest = re.split(r"\s*(?:-+|–)\s*", pages, maxsplit=1)
            out.append(f"SP  - {first.strip()}")
            if rest and rest[0].strip():
                out.append(f"EP  - {rest[0].strip()}")
        out.append(f"ID  - {entry['key']}")
        out.append("ER  - ")
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# CSL-JSON
# --------------------------------------------------------------------------- #

def parse_csl_json(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise BibliographyError(f"not valid JSON: {exc}") from exc
    items = data if isinstance(data, list) else data.get("items", []) if isinstance(data, dict) else []
    entries = []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue
        fields: dict[str, str] = {}
        if item.get("title"):
            fields["title"] = str(item["title"])
        names = [(str(a.get("family") or a.get("literal") or ""), str(a.get("given") or ""))
                 for a in item.get("author") or [] if isinstance(a, dict)]
        if names:
            fields["author"] = join_authors(names)
        kind = CSL_TYPES.get(str(item.get("type") or ""), "misc")
        container = item.get("container-title")
        if container:
            fields["journal" if kind == "article" else "booktitle"] = str(container)
        parts = ((item.get("issued") or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            fields["year"] = str(parts[0])
        for name, source in (("volume", "volume"), ("number", "issue"), ("pages", "page"), ("doi", "DOI"),
                             ("url", "URL"), ("publisher", "publisher"), ("abstract", "abstract")):
            if item.get(source):
                fields[name] = str(item[source]).replace("-", "--") if name == "pages" else str(item[source])
        entry = {"type": kind, "key": str(item.get("id") or "") or "", "fields": fields, "line": number}
        if not entry["key"] or not re.fullmatch(r"[^\s,{}]+", entry["key"]):
            entry["key"] = make_key(entry, number)
        entries.append(entry)
    return entries


def write_csl_json(entries: list[dict]) -> str:
    items = []
    for entry in entries:
        fields = entry["fields"]
        item: dict[str, Any] = {"id": entry["key"], "type": BIB_TO_CSL.get(entry["type"], "document")}
        if fields.get("title"):
            item["title"] = re.sub(r"[{}]", "", fields["title"])
        authors = split_authors(fields.get("author", ""))
        if authors:
            item["author"] = [{"family": f, "given": g} if g else {"literal": f} for f, g in authors]
        container = fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle")
        if container:
            item["container-title"] = container
        year = year_of(entry)
        if year:
            item["issued"] = {"date-parts": [[int(year)]]}
        for name, target in (("volume", "volume"), ("number", "issue"), ("pages", "page"), ("doi", "DOI"),
                             ("url", "URL"), ("publisher", "publisher")):
            if fields.get(name):
                item[target] = fields[name].replace("--", "-") if name == "pages" else fields[name]
        items.append(item)
    return json.dumps(items, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- #
# EndNote XML
# --------------------------------------------------------------------------- #

def parse_endnote_xml(data: bytes | str) -> list[dict]:
    from xml.etree.ElementTree import ParseError

    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise BibliographyError(f"the XML declares a DTD / entities: refused ({exc})") from exc
    except ParseError as exc:
        raise BibliographyError(f"not valid XML: {exc}") from exc

    def text(node) -> str:
        return " ".join("".join(node.itertext()).split()) if node is not None else ""

    entries = []
    for number, record in enumerate(root.iter("record"), 1):
        kind_node = record.find("ref-type")
        kind = ENDNOTE_TYPES.get(str(kind_node.get("name") if kind_node is not None else "").lower(), "misc")
        fields: dict[str, str] = {}
        authors = [text(a) for a in record.findall("./contributors/authors/author")]
        if authors:
            fields["author"] = " and ".join(a for a in authors if a)
        for name, path in (("title", "./titles/title"), ("year", "./dates/year"), ("volume", "./volume"),
                           ("number", "./number"), ("pages", "./pages"), ("publisher", "./publisher"),
                           ("doi", "./electronic-resource-num"), ("url", "./urls/related-urls/url"),
                           ("abstract", "./abstract")):
            value = text(record.find(path))
            if value:
                fields[name] = value
        secondary = text(record.find("./titles/secondary-title"))
        if secondary:
            fields["journal" if kind == "article" else "booktitle"] = secondary
        entry = {"type": kind, "key": "", "fields": fields, "line": number}
        entry["key"] = make_key(entry, number)
        entries.append(entry)
    return entries


# --------------------------------------------------------------------------- #
# Reading by format, keys
# --------------------------------------------------------------------------- #

FORMATS = ("bibtex", "ris", "csljson", "endnote")


def detect_format(name: str, text: str) -> str:
    lower = name.lower()
    if lower.endswith((".bib", ".bibtex")):
        return "bibtex"
    if lower.endswith((".ris", ".txt")) and re.search(r"^TY  - ", text, re.MULTILINE):
        return "ris"
    if lower.endswith(".ris"):
        return "ris"
    if lower.endswith(".json"):
        return "csljson"
    if lower.endswith(".xml") or text.lstrip().startswith("<"):
        return "endnote"
    if re.search(r"^TY  - ", text, re.MULTILINE):
        return "ris"
    if text.lstrip().startswith(("[", "{")):
        return "csljson"
    return "bibtex"


def parse(text: str, fmt: str) -> list[dict]:
    if fmt == "bibtex":
        return parse_bibtex(text)
    if fmt == "ris":
        return parse_ris(text)
    if fmt == "csljson":
        return parse_csl_json(text)
    if fmt == "endnote":
        return parse_endnote_xml(text)
    raise BibliographyError(f"unknown format {fmt!r}: one of {', '.join(FORMATS)}")


def write(entries: list[dict], fmt: str) -> str:
    if fmt in ("bibtex", "biblatex"):
        return write_bibtex(entries)
    if fmt == "ris":
        return write_ris(entries)
    if fmt == "csljson":
        return write_csl_json(entries)
    raise BibliographyError(f"cannot write {fmt!r}: bibtex, ris or csljson")


def make_key(entry: dict, number: int = 0) -> str:
    """familyYEARfirstword (ASCII), e.g. 'vaswani2017attention'."""
    fields = entry.get("fields", {})
    authors = split_authors(fields.get("author") or fields.get("editor") or "")
    family = plain(authors[0][0]).split(" ")[-1] if authors else "anon"
    words = [w for w in plain(fields.get("title", "")).split() if w not in {"a", "an", "the", "on", "of", "in", "for"}]
    key = f"{family}{year_of(entry)}{words[0] if words else ''}"
    key = re.sub(r"[^a-z0-9]", "", key.lower()) or f"ref{number}"
    return key


