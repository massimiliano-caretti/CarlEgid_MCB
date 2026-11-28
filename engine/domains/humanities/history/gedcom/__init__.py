"""
Genealogy files: GEDCOM 5.5.1 (.ged) read / write / validate, and the Gramps XML export (.gramps, gzip or plain) read.

GEDCOM lines are "LEVEL [@XREF@] TAG [VALUE]"; a value continues on CONT (new line) and CONC (same line) children.
read_gedcom() keeps every record as a tree of Line nodes (nothing is lost) and builds the family model used by the
checks and the charts: people (INDI: name, sex, birth / baptism / death / burial with date and place, FAMC / FAMS) and
families (FAM: HUSB, WIFE, CHIL, MARR). Encodings: UTF-8 (with or without BOM), UTF-16, ANSEL when the header
declares it (1 CHAR ANSEL: diacritics put back on their letters), else Latin-1 (the report says so).

validate() lists ERRORS (broken structure: no HEAD / TRLR, level jumps, duplicate or dangling pointers, links that
disagree between INDI and FAM) and WARNINGS (implausible facts computed from the dates: death before birth, a child
born before a parent or when a parent was under MIN_PARENT_AGE or over MAX_PARENT_AGE, more than MAX_LIFESPAN years
of life). Only the year of a date is compared, with the qualifiers of GEDCOM (ABT, BEF, AFT, BET ... AND, CAL, EST,
calendar escapes such as @#DJULIAN@) kept in the text; dates that cannot be read are listed, never guessed.

write_gedcom() writes a 5.5.1 UTF-8 file from {"people": [...], "families": [...]} with the links on both sides and
long values split with CONC (lines of at most 255 characters).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, reading, checks, writing. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import gzip
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from engine.formats.common.budget import check_size

from engine.domains.humanities.history.gedcom.model import (
    EVENTS, Fact, Family, GedcomError, LINE, Line, MAX_LIFESPAN, MAX_LINE, MAX_PARENT_AGE, MIN_PARENT_AGE, MONTHS,
    Person, Tree, YEAR_IN_DATE, date_year, gedcom_date,
)
from engine.domains.humanities.history.gedcom.reading import (
    ANSEL_DECLARED, ANSEL_LETTERS, ANSEL_MARKS, MAX_UNZIPPED, _fact, _gunzip, ansel_decode, decode, parse_lines,
    parse_xml, read_file, read_gedcom, read_gramps,
)
from engine.domains.humanities.history.gedcom.checks import (
    summary, validate,
)
from engine.domains.humanities.history.gedcom.writing import (
    _emit, _xref, write_gedcom,
)
