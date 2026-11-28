"""Checks of a family tree (broken structure, implausible dates) and its short summary."""

from __future__ import annotations

from datetime import date

from engine.domains.humanities.history.gedcom.model import MAX_LIFESPAN, MAX_PARENT_AGE, MIN_PARENT_AGE, Tree


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def validate(tree: Tree) -> tuple[list[str], list[str]]:
    """(errors, warnings); see the module docstring."""
    errors = list(tree.problems)
    warnings: list[str] = []
    if tree.source_format == "GEDCOM":
        tags = [record.tag for record in tree.records]
        if not tags or tags[0] != "HEAD":
            errors.append("the file does not start with a HEAD record")
        if not tags or tags[-1] != "TRLR":
            errors.append("the file does not end with a TRLR record")
        head = tree.records[0] if tags and tags[0] == "HEAD" else None
        gedc = head.first("GEDC") if head else None
        version = gedc.first("VERS") if gedc else None
        if head is not None and version is None:
            warnings.append("HEAD has no GEDC.VERS (GEDCOM version)")
    for person in tree.people.values():
        for family_id in person.famc:
            family = tree.families.get(family_id)
            if family is None:
                errors.append(f"{person.id} {person.display}: FAMC {family_id} does not exist")
            elif person.id not in family.children:
                errors.append(f"{person.id} {person.display}: child of {family_id}, but {family_id} does not list them")
        for family_id in person.fams:
            family = tree.families.get(family_id)
            if family is None:
                errors.append(f"{person.id} {person.display}: FAMS {family_id} does not exist")
            elif person.id not in (family.husband, family.wife):
                errors.append(f"{person.id} {person.display}: spouse in {family_id}, but {family_id} does not list them")
        born, died = person.year("birth", "baptism"), person.year("death", "burial")
        if born is not None and died is not None:
            if died < born:
                warnings.append(f"{person.display}: dies ({died}) before being born ({born})")
            elif died - born > MAX_LIFESPAN:
                warnings.append(f"{person.display}: {died - born} years of life")
        elif born is not None and died is None and date.today().year - born > MAX_LIFESPAN:
            warnings.append(f"{person.display}: born {born}, no death recorded (would be {date.today().year - born})")
        for kind, fact in person.events.items():
            if fact.date and fact.year is None:
                warnings.append(f"{person.display}: {kind} date not readable: {fact.date!r}")
    for family in tree.families.values():
        for role, member in (("HUSB", family.husband), ("WIFE", family.wife)):
            if member and member not in tree.people:
                errors.append(f"family {family.id}: {role} {member} does not exist")
            elif member and family.id not in tree.people[member].fams:
                errors.append(f"family {family.id}: {role} {member} has no FAMS {family.id}")
        for child_id in family.children:
            child = tree.people.get(child_id)
            if child is None:
                errors.append(f"family {family.id}: CHIL {child_id} does not exist")
                continue
            if family.id not in child.famc:
                errors.append(f"family {family.id}: CHIL {child_id} has no FAMC {family.id}")
            child_born = child.year("birth", "baptism")
            for parent_id in (family.husband, family.wife):
                parent = tree.people.get(parent_id)
                parent_born = parent.year("birth", "baptism") if parent else None
                if parent is None or child_born is None or parent_born is None:
                    continue
                age = child_born - parent_born
                if age < 0:
                    warnings.append(f"{child.display} ({child_born}) born before the parent {parent.display} "
                                    f"({parent_born})")
                elif age < MIN_PARENT_AGE or age > MAX_PARENT_AGE:
                    warnings.append(f"{parent.display} was {age} at the birth of {child.display}")
                parent_died = parent.year("death")
                if parent_died is not None and parent.sex == "F" and child_born > parent_died:
                    warnings.append(f"{child.display} ({child_born}) born after the mother's death ({parent_died})")
    return errors, warnings


def summary(tree: Tree, max_listed: int = 30) -> str:
    years = [y for p in tree.people.values() for y in (p.year("birth", "baptism"), p.year("death", "burial"))
             if y is not None]
    lines = [f"{tree.source_format} ({tree.encoding}): {len(tree.people)} people, {len(tree.families)} families"
             + (f", years {min(years)}-{max(years)}" if years else "")]
    for person in list(tree.people.values())[:max_listed]:
        lines.append(f"- {person.id} {person.display} {person.sex} {person.life()}".rstrip())
    if len(tree.people) > max_listed:
        lines.append(f"... and {len(tree.people) - max_listed} more")
    return "\n".join(lines)
