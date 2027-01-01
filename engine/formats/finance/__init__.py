"""
Accounting and bank files, read locally and checked (no taxonomy or schema is downloaded):

  xbrl.py    XBRL instances and inline XBRL reports: contexts, units, facts with decimals / scale, the
             Italian Registro Imprese taxonomy (itcc-ci) and IFRS mapped to readable lines, ratios with their
             formula, checks, comparison between years and files
  bank.py    bank files: CBI RH flat files, camt.052 / 053 / 054, pain.001 / pain.008 (read; pain.001.001.09
             created and validated), MT940, OFX, QIF; balance checks; movements matched against invoice dicts
  saft.py    OECD SAF-T 2.0: header, chart of accounts, customers / suppliers, general ledger, checks
  common.py  the notice every result carries ("Technical check, not tax/financial advice."), amounts, IBAN / BIC,
             the "financial data" mark of the confidentiality rule

Used by inspect_file / summarize_document (engine/tools/finance_tools.inspect_finance), the upload descriptions
(finance.describe_attachments), the financial_files tool and the knowledge index (load_finance_document).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.finance.common import read_head

XBRL_SUFFIXES = (".xbrl",)
BANK_SUFFIXES = (".ofx", ".qfx", ".qif", ".sta", ".mt940", ".940", ".cbi")
# Suffixes whose content is sniffed (shared with other formats)
SNIFFED_SUFFIXES = (".xml", ".xhtml", ".html", ".htm", ".txt", ".dat", ".rh", "")
MAX_SNIFF_HTML = 65536


def finance_kind(path: Path) -> str:
    """xbrl / ixbrl / saft / a bank kind (camt.053, pain.001, mt940, ofx, qif, cbi...) / '' (not a financial file)."""
    from engine.formats.finance.bank import bank_kind

    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in XBRL_SUFFIXES + BANK_SUFFIXES + SNIFFED_SUFFIXES or not path.is_file():
        return ""
    head = read_head(path)
    if not head:
        return ""
    if suffix in (".xbrl", ".xml") and b"http://www.xbrl.org/2003/instance" in head and b"xbrl" in head[:4096]:
        if re.search(rb"<(?:[\w.-]+:)?xbrl[\s>]", head):
            return "xbrl"
    if suffix in (".xhtml", ".html", ".htm", ".xml") and b"inlineXBRL" in head[:MAX_SNIFF_HTML]:
        return "ixbrl"
    if suffix in (".xml", "") and b"<" in head[:200]:
        from engine.formats.finance.saft import is_saft

        if is_saft(head):
            return "saft"
    if suffix in (".xhtml", ".html", ".htm"):
        return ""
    return bank_kind(head, suffix)


def is_finance_file(path: Path) -> bool:
    return bool(finance_kind(path))


def describe_file(path: Path, max_listed: int = 50, mask: bool = True) -> str:
    """
    The full readable view of a financial file (with its checks and the notice). Tax / registration numbers and
    account numbers / IBANs are masked unless mask is False (the user asked to see them).
    """
    kind = finance_kind(path)
    if kind in ("xbrl", "ixbrl"):
        from engine.formats.finance.xbrl import describe, read_file

        return describe(read_file(path), max_facts=max_listed, mask=mask)
    if kind == "saft":
        from engine.formats.finance.saft import describe, read_file

        return describe(read_file(path), max_listed, mask)
    if kind:
        from engine.formats.finance.bank import describe_bank_file

        return describe_bank_file(path, max_listed, mask)
    from engine.formats.finance.common import FinanceError

    raise FinanceError(f"{Path(path).name} is not a recognised accounting or bank file")


def short_description(path: Path) -> str:
    kind = finance_kind(path)
    if kind in ("xbrl", "ixbrl"):
        from engine.formats.finance.xbrl import read_file, short_description as describe_short

        return describe_short(read_file(path))
    if kind == "saft":
        from engine.formats.finance.saft import read_file, short_description as describe_short

        return describe_short(read_file(path))
    from engine.formats.finance.bank import short_description as describe_short

    return describe_short(path)


def load_finance_document(path: Path):
    """Knowledge index: the readable view split into sections (one per blank-line block)."""
    from engine.knowledge.loaders.documents import LoadedDocument, Section

    text = describe_file(Path(path), max_listed=500)
    blocks, current = [], []
    for line in text.splitlines():
        if not line.strip() and current:
            blocks.append("\n".join(current))
            current = []
        elif line.strip():
            current.append(line)
    if current:
        blocks.append("\n".join(current))
    sections = [Section(block, f"part {number}") for number, block in enumerate(blocks, 1)]
    return LoadedDocument(sections, Path(path).stem, extractor="finance")
