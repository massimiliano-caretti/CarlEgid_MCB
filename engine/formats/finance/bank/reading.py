"""Which bank format a file is, and reading it."""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.finance.common import (FinanceError)

from engine.formats.finance.bank.common import CAMT_PAIN, CBI_XML, _decode
from engine.formats.finance.bank.camt import read_camt
from engine.formats.finance.bank.cbi import read_cbi
from engine.formats.finance.bank.mt940 import read_mt940
from engine.formats.finance.bank.ofx import read_ofx
from engine.formats.finance.bank.pain import read_pain
from engine.formats.finance.bank.qif import read_qif
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.finance.bank.model import PaymentOrder, Statement


def bank_kind(head: bytes, suffix: str = "") -> str:
    """camt.053 / camt.054 / camt.052 / pain.001 / pain.008 / mt940 / ofx / qif / cbi, '' when not a bank file."""
    match = CAMT_PAIN.search(head)
    if match:
        return match.group(1).decode()
    cbi_xml = CBI_XML.search(head)
    if cbi_xml:
        return "pain.008" if b"SDD" in cbi_xml.group(1) else "pain.001"
    text = head.decode("latin-1", errors="replace")
    stripped = text.lstrip("﻿\r\n\t ")
    if suffix in (".ofx", ".qfx") or re.search(r"OFXHEADER\s*:|<\?OFX\b|<OFX>", text[:4000], re.IGNORECASE):
        return "ofx" if re.search(r"<OFX>|OFXHEADER|<\?OFX", text, re.IGNORECASE) else ""
    if suffix == ".qif" or re.match(r"!(Type|Account|Option)\b", stripped, re.IGNORECASE):
        return "qif" if re.match(r"!(Type|Account|Option)\b", stripped, re.IGNORECASE) else ""
    if re.search(r"(^|\n|\{4:\s*\n?):20:", text) and re.search(r":6[02][FM]:", text):
        return "mt940"
    lines = [line for line in re.split(r"\r?\n", text) if line.strip()]
    if lines and re.match(r"^ ?RH", lines[0]) and any(re.match(r"^ ?6[1-4]", line) for line in lines[1:20]):
        return "cbi"
    return ""


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

def read_bank_bytes(raw: bytes, suffix: str = "") -> tuple[str, list[Statement] | PaymentOrder]:
    """(kind, statements or the payment order) of a bank file."""
    kind = bank_kind(raw[:65536], suffix.lower())
    if not kind:
        raise FinanceError("not a recognised bank file (camt, pain, MT940, OFX, QIF, CBI)")
    if kind.startswith(("camt", "pain")):
        from engine.formats.common.safety import UnsafeDocument, safe_xml

        try:
            root = safe_xml(raw)
        except (ElementTree.ParseError, UnsafeDocument) as exc:
            raise FinanceError(f"{kind}: XML not read: {exc}") from exc
        version = CAMT_PAIN.search(raw[:65536])
        full = version.group(0).decode().rsplit(":", 1)[-1] if version else kind + " (CBI)"
        if kind.startswith("camt"):
            return full, read_camt(root, full)
        return full, read_pain(root, full)
    text = _decode(raw)
    readers = {"mt940": read_mt940, "ofx": read_ofx, "qif": read_qif, "cbi": read_cbi}
    return kind, readers[kind](text)


def read_bank_file(path: Path):
    path = Path(path)
    return read_bank_bytes(path.read_bytes(), path.suffix)
