"""Helpers shared by the bank-file readers (dates, amounts, IBANs, decoding)."""

from __future__ import annotations

import re
from decimal import Decimal
from xml.etree import ElementTree

from engine.formats.finance.common import (child, first_text,
                                   to_decimal)



# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

CAMT_PAIN = re.compile(rb"urn:iso:std:iso:20022:tech:xsd:(camt\.05[234]|pain\.00[18])\.\d{3}\.\d{2}")
CBI_XML = re.compile(rb"<(?:\w+:)?(CBIPaymentRequest|CBIBdyPaymentRequest|CBISDDReqLogMsg|CBIBdySDDReq)\b")


# --------------------------------------------------------------------------- #
# ISO 20022 XML
# --------------------------------------------------------------------------- #

def _iso_date(element: ElementTree.Element | None) -> str:
    """<Dt>2024-01-02</Dt> or <DtTm>2024-01-02T10:00:00</DtTm> under element -> 2024-01-02."""
    return first_text(element, ("Dt",), ("DtTm",))[:10]


def _amount_of(element: ElementTree.Element | None, name: str = "Amt") -> tuple[Decimal | None, str]:
    node = child(element, name)
    if node is None:
        return None, ""
    return to_decimal(node.text), node.get("Ccy", "")


def _signed(amount: Decimal | None, indicator: str) -> Decimal:
    value = amount or Decimal(0)
    return -value if indicator.upper() == "DBIT" else value


def _party_iban(element: ElementTree.Element | None) -> str:
    return first_text(element, ("Id", "IBAN"), ("Id", "Othr", "Id"))


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")
