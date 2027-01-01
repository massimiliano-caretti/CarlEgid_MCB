"""The XBRL instance model: contexts, units, facts, the instance; the known taxonomies."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal



XBRLI = "http://www.xbrl.org/2003/instance"
IX_NAMESPACES = ("http://www.xbrl.org/2013/inlineXBRL", "http://www.xbrl.org/2008/inlineXBRL")
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
NS_DECLARATION = re.compile(r'xmlns:([\w.\-]+)\s*=\s*["\']([^"\']+)["\']')
MAX_TEXT_FACT = 300
MAX_COLUMNS = 4


@dataclass
class Context:
    id: str
    entity: str = ""
    scheme: str = ""
    start: str = ""
    end: str = ""
    instant: str = ""
    forever: bool = False
    dims: tuple[tuple[str, str], ...] = ()

    @property
    def is_instant(self) -> bool:
        return bool(self.instant)

    @property
    def period_end(self) -> str:
        return self.instant or self.end

    @property
    def period(self) -> str:
        if self.forever:
            return "forever"
        return self.instant if self.instant else f"{self.start}..{self.end}"


@dataclass
class Unit:
    id: str
    measure: str = ""

    @property
    def currency(self) -> str:
        """The ISO currency of a monetary unit (iso4217:EUR -> EUR), '' for other units."""
        match = re.fullmatch(r"(?:iso4217:)?([A-Z]{3})", self.measure)
        return match.group(1) if match else ""


@dataclass
class Fact:
    concept: str                      # prefix:LocalName
    context_ref: str
    unit_ref: str = ""
    value: Decimal | None = None
    text: str = ""
    decimals: str = ""
    scale: int = 0
    nil: bool = False
    order: int = 0

    @property
    def numeric(self) -> bool:
        return bool(self.unit_ref)

    @property
    def local_name(self) -> str:
        return self.concept.rsplit(":", 1)[-1]

    @property
    def prefix(self) -> str:
        return self.concept.rsplit(":", 1)[0] if ":" in self.concept else ""

    def tolerance(self) -> Decimal:
        """The rounding step the decimals attribute declares (decimals=-3: a thousand), at least one cent: two values
        rounded that way may differ by up to one step."""
        try:
            places = int(self.decimals)
        except ValueError:
            return Decimal("0.01")
        return max(Decimal(10) ** (-places), Decimal("0.01"))


@dataclass
class Instance:
    name: str
    format: str                       # "XBRL" | "inline XBRL"
    contexts: dict[str, Context] = field(default_factory=dict)
    units: dict[str, Unit] = field(default_factory=dict)
    facts: list[Fact] = field(default_factory=list)
    schema_refs: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def taxonomies(self) -> list[str]:
        prefixes = {fact.prefix for fact in self.facts if fact.prefix}
        named = [TAXONOMY_NAMES[p] for p in sorted(prefixes) if p in TAXONOMY_NAMES]
        return named or sorted(prefixes)

    @property
    def currency(self) -> str:
        found = [unit.currency for unit in self.units.values() if unit.currency]
        return max(set(found), key=found.count) if found else ""


TAXONOMY_NAMES = {
    "itcc-ci": "Italian balance sheet taxonomy (itcc-ci, Registro Imprese)",
    "itcc-ci-ese": "Italian balance sheet taxonomy (itcc-ci, Registro Imprese)",
    "ifrs-full": "IFRS (ifrs-full)",
    "ifrs": "IFRS",
    "esef_cor": "ESEF core",
    "us-gaap": "US GAAP",
    "uk-core": "UK FRS core",
    "core": "UK FRS core",
    "bus": "UK business",
    "dei": "SEC document and entity information",
}
