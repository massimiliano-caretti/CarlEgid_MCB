"""
Bibliographies: BibTeX / BibLaTeX, RIS, CSL-JSON and EndNote XML read into one form, cleaned and written back.

One entry is a dict {"type": "article", "key": "smith2020", "fields": {"author": ..., "title": ...}, "line": 12}
(field names lower-case, values as written in BibTeX without the outer braces / quotes). Every reader turns its format
into entries, every writer turns entries into its format, so a conversion is reader + writer.

clean() never invents anything: it normalises what is there (the DOI without its resolver prefix, page ranges with
"--", white space), lists the required fields that are missing for the entry type, the malformed DOIs and years, and
the duplicates (same DOI, same arXiv id, same title + year). With merge=True the duplicates become one entry (the
fields of the others added when missing) and the old keys are listed so the \\cite commands can be updated.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, formats, cleaning. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import json
import re
import unicodedata
from typing import Any

from engine.domains.science.academic.bibliography.common import (
    arxiv_id, ARXIV_IN_TEXT, BIB_TO_CSL, BIB_TO_RIS, BibliographyError, CONTAINERS, CSL_TYPES, DOI, DOI_IN_TEXT,
    DOI_PREFIX, ENDNOTE_TYPES, join_authors, MONTHS, normal_doi, plain, REQUIRED, RIS_TYPES, split_authors, year_of,
)
from engine.domains.science.academic.bibliography.formats import (
    detect_format, FORMATS, make_key, parse, parse_bibtex, parse_csl_json, parse_endnote_xml, parse_ris, RIS_LINE,
    write, write_bibtex, write_csl_json, write_ris, _ris_entry, _value,
)
from engine.domains.science.academic.bibliography.cleaning import (
    clean, duplicate_groups, missing_fields, _identity,
)
