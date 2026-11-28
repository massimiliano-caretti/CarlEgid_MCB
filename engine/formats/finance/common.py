"""
Shared pieces of the accounting readers: the notice every result carries, amounts as Decimal, IBAN / BIC checks,
namespace-free XML helpers and the "financial data" mark of the privacy rule.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree import ElementTree

NOTICE = "Technical check, not tax/financial advice."
CENT = Decimal("0.01")
MAX_HEAD_BYTES = 65536


class FinanceError(ValueError):
    """A financial file that cannot be read or a request that cannot be honoured (readable message)."""


# --------------------------------------------------------------------------- #
# Amounts
# --------------------------------------------------------------------------- #

def to_decimal(value) -> Decimal | None:
    """A Decimal from a plain machine number ("1234.56", 12, "-0.5"); None when empty or not a number."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    text = str(value).strip().replace(" ", "").replace(" ", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def parse_amount(text: str) -> Decimal | None:
    """
    A human amount in either convention: "1.234,56", "1,234.56", "1234,56", "-1 234.5", "(12.00)". The last
    separator followed by 1-2 digits (or exactly 3 digits when it is the only one and a comma) is the decimal mark.
    """
    if text is None:
        return None
    raw = str(text).strip().replace(" ", "").replace(" ", "").replace("'", "")
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()")
    if raw.endswith("-"):
        negative, raw = not negative, raw[:-1]
    if raw.startswith("-"):
        negative, raw = not negative, raw[1:]
    raw = raw.lstrip("+")
    if not raw or not re.fullmatch(r"[\d.,]+", raw):
        return None
    last_dot, last_comma = raw.rfind("."), raw.rfind(",")
    decimal_mark = ""
    if last_dot >= 0 and last_comma >= 0:
        decimal_mark = "." if last_dot > last_comma else ","
    elif last_comma >= 0:
        decimals = len(raw) - last_comma - 1
        decimal_mark = "," if raw.count(",") == 1 and decimals != 3 else ""
        if raw.count(",") == 1 and decimals == 3 and raw.startswith("0"):
            decimal_mark = ","
    elif last_dot >= 0:
        decimals = len(raw) - last_dot - 1
        decimal_mark = "." if raw.count(".") == 1 and (decimals != 3 or raw.startswith("0")) else ""
    if decimal_mark:
        whole, _, fraction = raw.rpartition(decimal_mark)
        whole = whole.replace(".", "").replace(",", "")
        raw = f"{whole or '0'}.{fraction}"
    else:
        raw = raw.replace(".", "").replace(",", "")
    number = to_decimal(raw)
    if number is None:
        return None
    return -number if negative else number


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_amount(value: Decimal | None, currency: str = "") -> str:
    """1234567.5 -> "1,234,567.50 EUR" (two decimals unless the value has more)."""
    if value is None:
        return "n/a"
    exponent = value.as_tuple().exponent
    places = max(2, -exponent) if isinstance(exponent, int) else 2
    text = f"{value:,.{min(places, 6)}f}"
    return f"{text} {currency}".strip()


def same_amount(a: Decimal | None, b: Decimal | None, tolerance: Decimal = CENT / 2) -> bool:
    return a is not None and b is not None and abs(a - b) <= tolerance


# --------------------------------------------------------------------------- #
# IBAN / BIC
# --------------------------------------------------------------------------- #

# IBAN length per country (ISO 13616 registry, the SEPA countries and the most common others)
IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BR": 29, "BY": 28,
    "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20, "EG": 29, "ES": 24, "FI": 18,
    "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22,
    "IL": 23, "IQ": 23, "IS": 26, "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20,
    "LU": 20, "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15,
    "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SC": 31, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "ST": 25, "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20,
}
BIC_PATTERN = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
# ISO 3166-1 alpha-2 (every country can have banks with a BIC), plus XK (Kosovo, used by SWIFT)
COUNTRY_CODES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC
CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD
GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH
KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW
MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC
SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY
UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW XK
""".split())


def normalize_iban(iban: str) -> str:
    return re.sub(r"[\s-]+", "", str(iban or "")).upper()


def iban_problem(iban: str) -> str:
    """'' when the IBAN is valid (country length + ISO 7064 mod 97 check digits), else what is wrong."""
    value = normalize_iban(iban)
    if not value:
        return "IBAN missing"
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{1,30}", value):
        return f"IBAN {value!r}: not in the form CCkk + up to 30 letters/digits"
    expected = IBAN_LENGTHS.get(value[:2])
    if expected and len(value) != expected:
        return f"IBAN {value}: {len(value)} characters, {value[:2]} IBANs have {expected}"
    digits = "".join(str(int(ch, 36)) for ch in value[4:] + value[:4])
    if int(digits) % 97 != 1:
        return f"IBAN {value}: wrong check digits (mod 97)"
    return ""


def bic_problem(bic: str) -> str:
    """'' when the BIC has the ISO 9362 form (8 or 11 characters), else what is wrong (existence is not checked)."""
    value = str(bic or "").strip().upper()
    if not BIC_PATTERN.match(value):
        return f"BIC {value!r}: not 8 or 11 characters of the form BANK CC LL (BBB)"
    if value[4:6] not in COUNTRY_CODES:
        return f"BIC {value}: unknown country code {value[4:6]}"
    return ""


def mask_iban(iban: str) -> str:
    value = normalize_iban(iban)
    return value if len(value) < 10 else f"{value[:4]}...{value[-4:]}"


def mask_id(value: str) -> str:
    """A tax / registration / account identifier with only its first 2 and last 3 characters shown."""
    text = str(value or "").strip()
    if len(text) < 6:
        return "*" * len(text)
    return f"{text[:2]}{'*' * (len(text) - 5)}{text[-3:]}"


# SEPA character set (EPC: Latin letters, digits and / - ? : ( ) . , ' + space)
SEPA_ALLOWED = re.compile(r"[^A-Za-z0-9/\-?:().,'+ ]")


def sepa_text(text: str, limit: int) -> tuple[str, bool]:
    """(text in the SEPA character set, truncated to limit, changed?): accents dropped, other characters -> space."""
    original = str(text or "")
    plain = unicodedata.normalize("NFKD", original).encode("ascii", "ignore").decode("ascii")
    plain = SEPA_ALLOWED.sub(" ", plain.replace("&", "+"))
    plain = re.sub(r"\s+", " ", plain).strip()[:limit]
    return plain, plain != original.strip()


# --------------------------------------------------------------------------- #
# XML without namespaces in the way
# --------------------------------------------------------------------------- #

def local(tag) -> str:
    """The local name of an ElementTree tag ({ns}Name -> Name); '' for comments / processing instructions."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def namespace(tag) -> str:
    return tag[1:].split("}", 1)[0] if isinstance(tag, str) and tag.startswith("{") else ""


def child(element: ElementTree.Element | None, *path: str) -> ElementTree.Element | None:
    """The first descendant along the local names of path (direct children at each step)."""
    node = element
    for name in path:
        if node is None:
            return None
        node = next((c for c in node if local(c.tag) == name), None)
    return node


def children(element: ElementTree.Element | None, name: str) -> list[ElementTree.Element]:
    return [] if element is None else [c for c in element if local(c.tag) == name]


def text_of(element: ElementTree.Element | None, *path: str) -> str:
    node = child(element, *path) if path else element
    return (node.text or "").strip() if node is not None else ""


def first_text(element: ElementTree.Element | None, *paths: tuple[str, ...]) -> str:
    """The text of the first path that has one."""
    for path in paths:
        value = text_of(element, *path)
        if value:
            return value
    return ""


def descendants(element: ElementTree.Element | None, name: str):
    if element is None:
        return
    for node in element.iter():
        if local(node.tag) == name:
            yield node


def read_head(path, size: int = MAX_HEAD_BYTES) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


# --------------------------------------------------------------------------- #
# Privacy: financial files are sensitive data
# --------------------------------------------------------------------------- #

def mark_financial(context, what: str) -> None:
    """
    Marks the turn as holding financial data (engine/security/privacy/sensitive.mark_sensitive, the confidentiality rule):
    identifiers masked in what the model is shown unless asked, remote models / expert calls ask first. A no-op
    while that module is not installed or the context cannot be marked.
    """
    if context is None:
        return
    try:
        from engine.security.privacy.sensitive import mark_sensitive
    except ImportError:
        return
    try:
        mark_sensitive(context, "financial", what)
    except Exception:                                   # the privacy rule must never break the reading of a file
        import logging

        logging.getLogger(__name__).debug("financial mark not applied", exc_info=True)
