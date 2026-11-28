"""Writing a GEDCOM 5.5.1 UTF-8 file from people and families."""

from __future__ import annotations

import re
from datetime import date

from engine.domains.humanities.history.gedcom.model import GedcomError, MAX_LINE, gedcom_date


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _xref(value, prefix: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_]", "", str(value or "").strip("@"))
    if not text:
        raise GedcomError(f"an {prefix} record needs an id")
    return f"@{text}@"


def _emit(lines: list[str], level: int, tag: str, value: str = "") -> None:
    """One line; a long value is split with CONC, line breaks become CONT."""
    for index, part in enumerate(str(value).split("\n")):
        current_tag, current_level = (tag, level) if index == 0 else ("CONT", level + 1)
        prefix = f"{current_level} {current_tag}"
        room = MAX_LINE - len(prefix) - 1
        lines.append(f"{prefix} {part[:room]}" if part else prefix)
        rest = part[room:]
        while rest:
            room = MAX_LINE - len(f"{level + 1} CONC ")
            lines.append(f"{level + 1} CONC {rest[:room]}")
            rest = rest[room:]


def write_gedcom(spec: dict, source: str = "CarlEgid") -> str:
    """
    {"people": [{"id", "name" ("Given /Surname/"), "sex": M|F|U, "birth": {"date", "place"}, "baptism", "death",
    "burial", "note"}], "families": [{"id", "husband", "wife", "children": [...], "marriage": {"date", "place"}}]}.
    Dates: ISO (1850-03-12) or GEDCOM text (ABT 1850). Raises GedcomError on dangling ids.
    """
    people = list(spec.get("people") or [])
    families = list(spec.get("families") or [])
    ids = {_xref(p.get("id"), "INDI") for p in people}
    famc: dict[str, list[str]] = {}
    fams: dict[str, list[str]] = {}
    for family in families:
        family_id = _xref(family.get("id"), "FAM")
        for role in ("husband", "wife"):
            if family.get(role):
                member = _xref(family[role], "INDI")
                if member not in ids:
                    raise GedcomError(f"family {family_id}: {role} {member} is not among the people")
                fams.setdefault(member, []).append(family_id)
        for child in family.get("children") or []:
            member = _xref(child, "INDI")
            if member not in ids:
                raise GedcomError(f"family {family_id}: child {member} is not among the people")
            famc.setdefault(member, []).append(family_id)
    lines = ["0 HEAD", f"1 SOUR {source}", "1 GEDC", "2 VERS 5.5.1", "2 FORM LINEAGE-LINKED", "1 CHAR UTF-8",
             f"1 DATE {gedcom_date(date.today().isoformat())}"]
    events = (("birth", "BIRT"), ("baptism", "CHR"), ("death", "DEAT"), ("burial", "BURI"))
    for person in people:
        person_id = _xref(person.get("id"), "INDI")
        lines.append(f"0 {person_id} INDI")
        if person.get("name"):
            _emit(lines, 1, "NAME", person["name"])
        sex = str(person.get("sex") or "").strip().upper()[:1]
        if sex in ("M", "F", "U", "X"):
            lines.append(f"1 SEX {sex}")
        for key, tag in events:
            fact = person.get(key)
            if fact:
                fact = fact if isinstance(fact, dict) else {"date": fact}
                lines.append(f"1 {tag}")
                if fact.get("date"):
                    lines.append(f"2 DATE {gedcom_date(fact['date'])}")
                if fact.get("place"):
                    _emit(lines, 2, "PLAC", fact["place"])
        for family_id in famc.get(person_id, []):
            lines.append(f"1 FAMC {family_id}")
        for family_id in fams.get(person_id, []):
            lines.append(f"1 FAMS {family_id}")
        if person.get("note"):
            _emit(lines, 1, "NOTE", person["note"])
    for family in families:
        family_id = _xref(family.get("id"), "FAM")
        lines.append(f"0 {family_id} FAM")
        if family.get("husband"):
            lines.append(f"1 HUSB {_xref(family['husband'], 'INDI')}")
        if family.get("wife"):
            lines.append(f"1 WIFE {_xref(family['wife'], 'INDI')}")
        for child in family.get("children") or []:
            lines.append(f"1 CHIL {_xref(child, 'INDI')}")
        marriage = family.get("marriage")
        if marriage:
            marriage = marriage if isinstance(marriage, dict) else {"date": marriage}
            lines.append("1 MARR")
            if marriage.get("date"):
                lines.append(f"2 DATE {gedcom_date(marriage['date'])}")
            if marriage.get("place"):
                _emit(lines, 2, "PLAC", marriage["place"])
    lines.append("0 TRLR")
    return "\n".join(lines) + "\n"
