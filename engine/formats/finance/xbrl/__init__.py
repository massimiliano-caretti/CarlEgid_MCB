"""
XBRL and inline XBRL (iXBRL) financial statements, read without downloading any taxonomy.

  - instance documents (.xbrl / .xml, root xbrli:xbrl) and inline XBRL (XHTML with ix:nonFraction /
    ix:nonNumeric, the European ESEF reports, the UK filings): contexts (entity, instant / duration, dimensions),
    units (measures, divide), facts (concept, value, decimals, scale and sign of the inline form, nil);
  - concepts mapped to readable lines: the Italian taxonomy of the Registro Imprese balance sheets (itcc-ci, XBRL
    Italia: balance sheet "stato patrimoniale" and income statement "conto economico", the names known here and a
    name-pattern fallback), IFRS (ifrs-full) and US GAAP for the main totals; any other concept is shown with its
    name split into words;
  - the main lines per year (the contexts without dimensions), ratios with the formula and the numbers used, and
    checks (assets = liabilities + equity, net income of the income statement = the one in equity, production
    value - costs = operating result, duplicate facts with different values, facts without context / unit);
  - comparison between the years of one file and between several files.

Without the taxonomy the labels and the calculation links are not known: the mapping works on the concept names,
which is why every result says what was recognised and what is shown by name only.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: concepts, model, description, reading. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import re
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.finance.common import NOTICE, FinanceError, fmt_amount, local, mask_id, parse_amount, to_decimal

from engine.formats.finance.xbrl.concepts import (
    COMPANY_FACTS,
    COMPILED,
    DERIVED_LABELS,
    LINES,
    LINE_BY_KEY,
    Line,
    RATIOS,
    _plain,
    checks,
    key_values,
    line_of,
    period_ends,
    ratios,
    readable,
    split_name,
)
from engine.formats.finance.xbrl.model import (
    Context,
    Fact,
    IX_NAMESPACES,
    Instance,
    MAX_COLUMNS,
    MAX_TEXT_FACT,
    NS_DECLARATION,
    TAXONOMY_NAMES,
    Unit,
    XBRLI,
    XLINK_HREF,
    XSI_NIL,
)
from engine.formats.finance.xbrl.description import (
    _company_fact,
    company_lines,
    compare_columns,
    compare_instances,
    describe,
    short_description,
)
from engine.formats.finance.xbrl.reading import (
    _check_references,
    _contexts_and_units,
    _guess_prefix,
    _numeric_from_xbrl,
    _prefixes,
    _qname,
    inline_number,
    read_file,
    read_instance,
)
