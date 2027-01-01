"""Reading GEDCOM (encodings incl. ANSEL, CONT / CONC lines) and Gramps XML into a Tree."""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from engine.formats.common.budget import check_size

from engine.domains.humanities.history.gedcom.model import EVENTS, Fact, Family, GedcomError, LINE, Line, Person, Tree


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

# ANSEL (ANSI Z39.47), the historical GEDCOM character set: ASCII, special letters at 0xA1-0xCF, and diacritics
# 0xE0-0xFE written BEFORE the letter they go on (Unicode puts the combining mark after it)
ANSEL_LETTERS = {
    0xA1: "\u0141", 0xA2: "\u00d8", 0xA3: "\u0110", 0xA4: "\u00de", 0xA5: "\u00c6", 0xA6: "\u0152", 0xA7: "\u02b9",
    0xA8: "\u00b7", 0xA9: "\u266d", 0xAA: "\u00ae", 0xAB: "\u00b1", 0xAC: "\u01a0", 0xAD: "\u01af", 0xAE: "\u02bc",
    0xB0: "\u02bb", 0xB1: "\u0142", 0xB2: "\u00f8", 0xB3: "\u0111", 0xB4: "\u00fe", 0xB5: "\u00e6", 0xB6: "\u0153",
    0xB7: "\u02ba", 0xB8: "\u0131", 0xB9: "\u00a3", 0xBA: "\u00f0", 0xBC: "\u01a1", 0xBD: "\u01b0", 0xBE: "\u25a1",
    0xBF: "\u25a0", 0xC0: "\u00b0", 0xC1: "\u2113", 0xC2: "\u2117", 0xC3: "\u00a9", 0xC4: "\u266f", 0xC5: "\u00bf",
    0xC6: "\u00a1", 0xC7: "\u00df", 0xC8: "\u20ac", 0xCD: "\u0065", 0xCE: "\u006f", 0xCF: "\u00df",
}
ANSEL_MARKS = {
    0xE0: "\u0309", 0xE1: "\u0300", 0xE2: "\u0301", 0xE3: "\u0302", 0xE4: "\u0303", 0xE5: "\u0304", 0xE6: "\u0306",
    0xE7: "\u0307", 0xE8: "\u0308", 0xE9: "\u030c", 0xEA: "\u030a", 0xEB: "\ufe20", 0xEC: "\ufe21", 0xED: "\u0315",
    0xEE: "\u030b", 0xEF: "\u0310", 0xF0: "\u0327", 0xF1: "\u0328", 0xF2: "\u0323", 0xF3: "\u0324", 0xF4: "\u0325",
    0xF5: "\u0333", 0xF6: "\u0332", 0xF7: "\u0326", 0xF8: "\u031c", 0xF9: "\u032e", 0xFA: "\ufe22", 0xFB: "\ufe23",
    0xFE: "\u0313",
}
ANSEL_DECLARED = re.compile(rb"^\s*1\s+CHAR\s+ANSEL\s*$", re.MULTILINE | re.IGNORECASE)


def ansel_decode(data: bytes) -> str:
    """ANSEL bytes as Unicode (NFC): each diacritic moves after the letter it precedes; unknown bytes become U+FFFD."""
    import unicodedata

    out: list[str] = []
    marks: list[str] = []
    for byte in data:
        if byte in ANSEL_MARKS:
            marks.append(ANSEL_MARKS[byte])
            continue
        char = chr(byte) if byte < 0x80 else ANSEL_LETTERS.get(byte, "\ufffd")
        out.append(char + "".join(marks))
        marks = []
    out.extend(marks)
    return unicodedata.normalize("NFC", "".join(out))


def decode(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace"), "utf-8"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace"), "utf-16"
    if ANSEL_DECLARED.search(data[:4096]):
        return ansel_decode(data), "ansel"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1 (no CHAR ANSEL declared: accented letters may be wrong)"


def parse_lines(text: str, problems: list[str]) -> list[Line]:
    records: list[Line] = []
    stack: list[Line] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        match = LINE.match(raw)
        if not match:
            problems.append(f"line {number}: not a GEDCOM line: {raw[:60]!r}")
            continue
        level, xref, tag, value = int(match.group(1)), match.group(2) or "", match.group(3).upper(), match.group(4) or ""
        line = Line(level, tag, value, xref, number)
        if level == 0:
            records.append(line)
            stack = [line]
            continue
        if not stack:
            problems.append(f"line {number}: level {level} before any record")
            continue
        if level > stack[-1].level + 1:
            problems.append(f"line {number}: level jumps from {stack[-1].level} to {level}")
        while stack and stack[-1].level >= level:
            stack.pop()
        if not stack:
            problems.append(f"line {number}: no parent line for level {level}")
            continue
        stack[-1].children.append(line)
        stack.append(line)
    return records


def _fact(line: Line) -> Fact:
    date_line, place_line = line.first("DATE"), line.first("PLAC")
    return Fact(date_line.value.strip() if date_line else "", place_line.text().strip() if place_line else "")


def read_gedcom(data: bytes) -> Tree:
    text, encoding = decode(data)
    tree = Tree(encoding=encoding)
    tree.records = parse_lines(text, tree.problems)
    seen: set[str] = set()
    for record in tree.records:
        if record.xref:
            if record.xref in seen:
                tree.problems.append(f"line {record.number}: duplicate identifier {record.xref}")
            seen.add(record.xref)
        if record.xref and (record.xref in tree.people or record.xref in tree.families):
            continue                                      # a duplicate: the first record is kept (reported above)
        if record.tag == "INDI":
            name_line = record.first("NAME")
            sex_line = record.first("SEX")
            person = Person(record.xref, name_line.value.strip() if name_line else "",
                            sex_line.value.strip().upper() if sex_line else "")
            for child in record.children:
                if child.tag in EVENTS and EVENTS[child.tag] not in person.events:
                    person.events[EVENTS[child.tag]] = _fact(child)
                elif child.tag == "FAMC":
                    person.famc.append(child.value.strip())
                elif child.tag == "FAMS":
                    person.fams.append(child.value.strip())
                elif child.tag == "NOTE" and not child.value.startswith("@"):
                    person.notes.append(child.text())
            tree.people[record.xref] = person
        elif record.tag == "FAM":
            family = Family(record.xref)
            for child in record.children:
                if child.tag == "HUSB":
                    family.husband = child.value.strip()
                elif child.tag == "WIFE":
                    family.wife = child.value.strip()
                elif child.tag == "CHIL":
                    family.children.append(child.value.strip())
                elif child.tag in EVENTS:
                    family.events.setdefault(EVENTS[child.tag], _fact(child))
            tree.families[record.xref] = family
    return tree


# --------------------------------------------------------------------------- #
# Gramps XML (.gramps: gzip-compressed XML, any version of the namespace)
# --------------------------------------------------------------------------- #

def parse_xml(data: bytes, what: str):
    """Safe XML (entities and DTD subsets refused, engine/formats/common/safety.py)."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise GedcomError(f"{what} refused: {exc}") from exc
    except ET.ParseError as exc:
        raise GedcomError(f"{what} is not valid XML: {exc}") from exc


MAX_UNZIPPED = 256 * 1024 * 1024


def _gunzip(data: bytes) -> bytes:
    """Bounded decompression (a small .gramps cannot expand into gigabytes)."""
    import io

    from engine.formats.common.budget import read_capped

    with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
        return read_capped(handle, MAX_UNZIPPED, GedcomError, "the .gramps file expands beyond 256 MB")


def read_gramps(data: bytes) -> Tree:
    if data[:2] == b"\x1f\x8b":
        try:
            data = _gunzip(data)
        except (OSError, EOFError) as exc:
            raise GedcomError(f"not a readable .gramps file: {exc}") from exc
    root = parse_xml(data, "Gramps XML")

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def children(node, name):
        return [c for c in node if local(c.tag) == name]

    def find(node, name):
        return next((c for c in node.iter() if local(c.tag) == name), None)

    tree = Tree(source_format="Gramps XML")
    events: dict[str, tuple[str, Fact]] = {}
    places: dict[str, str] = {}
    for node in root.iter():
        kind = local(node.tag)
        if kind == "placeobj":
            name = find(node, "pname")
            title = find(node, "ptitle")
            places[node.get("handle", "")] = (name.get("value", "") if name is not None else "") or \
                (title.text or "" if title is not None else "")
        elif kind == "event":
            type_node = find(node, "type")
            date_node = next((c for c in node if local(c.tag) in ("dateval", "daterange", "datespan", "datestr")), None)
            when = ""
            if date_node is not None:
                when = date_node.get("val") or date_node.get("start") or ""
                if date_node.get("type"):
                    when = f"{date_node.get('type')} {when}"
            place = find(node, "place")
            events[node.get("handle", "")] = ((type_node.text or "").strip().lower() if type_node is not None else "",
                                              Fact(when, place.get("hlink", "") if place is not None else ""))
    kinds = {"birth": "birth", "baptism": "baptism", "christening": "baptism", "death": "death", "burial": "burial",
             "marriage": "marriage", "divorce": "divorce"}
    for node in root.iter():
        kind = local(node.tag)
        if kind == "person":
            handle = node.get("handle", "")
            name = find(node, "name")
            first = find(name, "first") if name is not None else None
            surname = find(name, "surname") if name is not None else None
            gender = find(node, "gender")
            person = Person(handle, f"{(first.text or '') if first is not None else ''} "
                                    f"/{(surname.text or '') if surname is not None else ''}/".strip(),
                            (gender.text or "").strip()[:1].upper() if gender is not None else "")
            for ref in children(node, "eventref"):
                event_kind, fact = events.get(ref.get("hlink", ""), ("", Fact()))
                if event_kind in kinds and kinds[event_kind] not in person.events:
                    person.events[kinds[event_kind]] = Fact(fact.date, places.get(fact.place, fact.place))
            person.famc = [ref.get("hlink", "") for ref in children(node, "childof")]
            person.fams = [ref.get("hlink", "") for ref in children(node, "parentin")]
            tree.people[handle] = person
        elif kind == "family":
            handle = node.get("handle", "")
            father, mother = find(node, "father"), find(node, "mother")
            family = Family(handle, father.get("hlink", "") if father is not None else "",
                            mother.get("hlink", "") if mother is not None else "",
                            [ref.get("hlink", "") for ref in children(node, "childref")])
            for ref in children(node, "eventref"):
                event_kind, fact = events.get(ref.get("hlink", ""), ("", Fact()))
                if event_kind in kinds:
                    family.events.setdefault(kinds[event_kind], Fact(fact.date, places.get(fact.place, fact.place)))
            tree.families[handle] = family
    return tree


def read_file(path: Path, max_bytes: int = 64 * 1024 * 1024) -> Tree:
    check_size(path, max_bytes, GedcomError, "{name} is larger than {mb} MB")
    data = path.read_bytes()
    if path.suffix.lower() == ".gramps" or data[:2] == b"\x1f\x8b" or data.lstrip()[:5] == b"<?xml":
        return read_gramps(data)
    return read_gedcom(data)
