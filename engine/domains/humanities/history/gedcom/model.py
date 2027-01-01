"""The genealogy model (lines, facts, people, families, tree), its limits, and GEDCOM dates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


MAX_LINE = 255
MIN_PARENT_AGE, MAX_PARENT_AGE, MAX_LIFESPAN = 12, 70, 122
LINE = re.compile(r"^\s*(\d{1,2})\s+(?:(@[^@]+@)\s+)?([A-Za-z0-9_]+)(?:\s(.*))?$")
EVENTS = {"BIRT": "birth", "CHR": "baptism", "BAPM": "baptism", "DEAT": "death", "BURI": "burial", "MARR": "marriage",
          "DIV": "divorce"}
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class GedcomError(ValueError):
    """The file cannot be read or written (the text says why)."""


@dataclass
class Line:
    level: int
    tag: str
    value: str = ""
    xref: str = ""
    number: int = 0                       # line number in the file
    children: list["Line"] = field(default_factory=list)

    def first(self, tag: str) -> "Line | None":
        return next((child for child in self.children if child.tag == tag), None)

    def all(self, tag: str) -> list["Line"]:
        return [child for child in self.children if child.tag == tag]

    def text(self) -> str:
        """The value with its CONT / CONC continuations."""
        out = self.value
        for child in self.children:
            if child.tag == "CONC":
                out += child.value
            elif child.tag == "CONT":
                out += "\n" + child.value
        return out


@dataclass
class Fact:
    date: str = ""
    place: str = ""

    @property
    def year(self) -> int | None:
        return date_year(self.date)


@dataclass
class Person:
    id: str
    name: str = ""
    sex: str = ""
    events: dict[str, Fact] = field(default_factory=dict)
    famc: list[str] = field(default_factory=list)       # families where the person is a child
    fams: list[str] = field(default_factory=list)       # families where the person is a spouse / partner
    notes: list[str] = field(default_factory=list)

    @property
    def display(self) -> str:
        return " ".join(self.name.replace("/", " ").split()) or self.id

    def year(self, *kinds: str) -> int | None:
        for kind in kinds:
            fact = self.events.get(kind)
            if fact and fact.year is not None:
                return fact.year
        return None

    def life(self) -> str:
        born, died = self.year("birth", "baptism"), self.year("death", "burial")
        if born is None and died is None:
            return ""
        return f"{born if born is not None else '?'}-{died if died is not None else ''}"


@dataclass
class Family:
    id: str
    husband: str = ""
    wife: str = ""
    children: list[str] = field(default_factory=list)
    events: dict[str, Fact] = field(default_factory=dict)


@dataclass
class Tree:
    people: dict[str, Person] = field(default_factory=dict)
    families: dict[str, Family] = field(default_factory=dict)
    records: list[Line] = field(default_factory=list)
    encoding: str = "utf-8"
    source_format: str = "GEDCOM"
    problems: list[str] = field(default_factory=list)     # structural errors found while reading

    def parents(self, person_id: str) -> list[str]:
        person = self.people.get(person_id)
        result = []
        for family_id in person.famc if person else []:
            family = self.families.get(family_id)
            if family:
                result += [p for p in (family.husband, family.wife) if p]
        return result

    def children(self, person_id: str) -> list[str]:
        person = self.people.get(person_id)
        result = []
        for family_id in person.fams if person else []:
            family = self.families.get(family_id)
            if family:
                result += [c for c in family.children if c not in result]
        return result

    def find(self, query: str) -> Person | None:
        """A person by id ("@I1@" or "I1") or by (part of) the name."""
        text = str(query or "").strip()
        for key in (text, f"@{text.strip('@')}@"):
            if key in self.people:
                return self.people[key]
        lowered = text.lower()
        return next((p for p in self.people.values() if lowered and lowered in p.display.lower()), None)


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #

YEAR_IN_DATE = re.compile(r"(?<![\d/])(\d{1,4})(?:/\d{1,2})?(?:\s*(B\.?C\.?))?\s*$", re.IGNORECASE)


def date_year(text: str) -> int | None:
    """
    The year of a GEDCOM date (the first one of a range; negative for B.C.), None when unreadable. Gramps dates are
    ISO ("1850-03-12", "about 1850-03"): their year is the first field, not the last. A Hebrew / French republican
    year (@#DHEBREW@ 5600) is not a Gregorian year and cannot be compared with the others: None.
    """
    raw = str(text or "").upper()
    if any(escape not in ("@#DGREGORIAN@", "@#DJULIAN@", "@#DUNKNOWN@")
           for escape in re.findall(r"@#D[A-Z ]+@", raw)):
        return None
    iso = re.search(r"(?<![\d-])(\d{1,4})-\d{1,2}(?:-\d{1,2})?\b", raw)
    if iso:
        return int(iso.group(1))
    value = re.sub(r"@#D[A-Z ]+@", "", raw).strip()
    value = re.sub(r"^(ABT|CAL|EST|BEF|AFT|INT)\s+", "", value)
    value = re.sub(r"\(.*\)$", "", value).strip()
    match = re.match(r"^(?:BET|FROM)\s+(.+?)\s+(?:AND|TO)\s+.+$", value)
    if match:
        value = match.group(1)
    match = YEAR_IN_DATE.search(value)
    if not match:
        return None
    year = int(match.group(1))
    return -year if match.group(2) else year


def gedcom_date(value) -> str:
    """A GEDCOM date from ISO "1850-03-12" / "1850-03" / "1850" or text already in GEDCOM form."""
    text = str(value or "").strip()
    match = re.match(r"^(\d{3,4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$", text)
    if not match:
        return text.upper()
    year, month, day = match.groups()
    parts = ([str(int(day))] if day else []) + ([MONTHS[int(month) - 1]] if month else []) + [str(int(year))]
    return " ".join(parts)
