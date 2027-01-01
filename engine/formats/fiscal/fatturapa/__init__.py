"""
Italian electronic invoices (FatturaPA): ordinary FPA12 (to public administrations) / FPR12 (to private parties),
schema 1.2.x, and the simplified invoice FSM10 (schema 1.0.x). Rules follow the "Specifiche tecniche operative del
formato della FatturaPA", Allegato A, versione 1.9 (codes.SPEC_VERSION), and the SdI checks of its "elenco
controlli" (error codes 00400-00475 cited where a check mirrors one).

  parse_invoice(data, name)   bytes of one XML (plain; .p7m envelopes are opened by the caller) -> Invoice
  check_invoice(invoice)      mandatory fields, codes, identifiers, line / summary / total arithmetic -> [Issue]
  describe_invoice(invoice)   the readable view (parties, lines, VAT summary, totals, payment, attachments, checks)
  summary_rows(invoices)      one row per document for the CSV / XLSX summary of many invoices

Elements are matched by their local name (files use p:, ns2:, ns3: or no prefix). The XML schema itself is not
loaded: these checks cover what the SdI rejects most often plus totals a schema cannot check, they are not a full
XSD validation. Every result is a technical check of the file, not tax advice.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, check, describe, read. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree

from engine.formats.fiscal import codes
from engine.formats.fiscal.ids import identifier_problem

from engine.formats.fiscal.fatturapa.model import (
    Body,
    CENT,
    DECIMAL_TEXT,
    Fund,
    Invoice,
    InvoiceError,
    Issue,
    Line,
    MAX_SDI_FILE_BYTES,
    ONE_EURO,
    Party,
    Payment,
    SDI_FILE_NAME,
    SIMPLIFIED_LIMIT,
    SummaryRow,
    Withholding,
    _money,
    _rate,
    _round,
)
from engine.formats.fiscal.fatturapa.check import (
    _check_body,
    _check_header,
    _check_ordinary_body,
    _check_party,
    _check_rate_nature,
    _iban_ok,
    _line_expected,
    _valid_date,
    check_invoice,
    counts,
)
from engine.formats.fiscal.fatturapa.describe import (
    SUMMARY_HEADER,
    describe_invoice,
    summary_rows,
)
from engine.formats.fiscal.fatturapa.read import (
    _Numbers,
    _address,
    _attachments,
    _discounts,
    _kid,
    _kids,
    _local,
    _ordinary_body,
    _party,
    _simplified_body,
    _text,
    describe_notification,
    is_invoice_root,
    notification_kind,
    parse_invoice,
    root_of,
)
