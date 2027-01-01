"""
The common model of a legislative text read from Akoma Ntoso or Normattiva (NIR) XML, and its readable view.

  LegalDocument   the act: format, kind, title, number, date, the FRBR identifiers (work / expression), the
                  versions (lifecycle events, vigenze), the modifications it records, and the body as a tree of Units
  Unit            one structural unit: book, part, title, chapter, section, article, paragraph, point...; its number,
                  heading, own text, references, validity period and the units it contains
  Reference       a cross reference (<ref> / <rif>): the words of the text and the target (an AKN IRI or a NIR URN)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

ARTICLE, PARAGRAPH, POINT = "article", "paragraph", "point"
CONTAINERS = ("book", "part", "title", "chapter", "section", "subsection", "division")
MAX_VIEW_CHARS = 60000
MAX_REFS_SHOWN = 40

_LATIN = ("bis", "ter", "quater", "quinquies", "sexies", "septies", "octies", "novies", "nonies", "decies",
          "undecies", "duodecies", "terdecies", "quaterdecies", "quinquiesdecies", "sexiesdecies", "septiesdecies",
          "duodevicies", "undevicies", "vicies")
_ARTICLE_NUMBER = re.compile(r"(\d+)\s*(?:[-‑.\s]\s*)?(" + "|".join(sorted(_LATIN, key=len, reverse=True)) + r")?\b",
                             re.IGNORECASE)
_LABEL_NUMBER = re.compile(r"[\w]+", re.UNICODE)


@dataclass
class Reference:
    text: str
    href: str

    def line(self) -> str:
        return f"{self.text} -> {self.href}" if self.text else self.href


@dataclass
class Unit:
    kind: str                                   # article, paragraph, point, chapter... (CONTAINERS)
    eid: str = ""
    num: str = ""
    heading: str = ""
    text: str = ""                              # the unit's own words (intro, content, wrap-up), not its children
    refs: list[Reference] = field(default_factory=list)
    children: list["Unit"] = field(default_factory=list)
    valid_from: str = ""                        # validity of this unit (NIR vigenza / AKN period), YYYY-MM-DD
    valid_to: str = ""
    status: str = ""                            # "repealed" / "omitted" when the source says so

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def label(self) -> str:
        """'Art. 2-bis - Heading' / 'Capo I - Heading' / '1.' / 'a)'."""
        num = self.num or (self.eid and f"[{self.eid}]") or self.kind
        return f"{num} - {self.heading}" if self.heading else num

    def full_text(self) -> str:
        """Heading, own text and every child's text: what decides whether two versions of a unit are equal."""
        parts = [self.heading, self.text] + [child_text for child in self.children
                                            for child_text in [f"{child.num} {child.full_text()}".strip()]]
        return normalize_space(" ".join(p for p in parts if p))


@dataclass
class LegalDocument:
    fmt: str                                    # "akn" | "nir"
    fmt_label: str                              # "Akoma Ntoso 3.0", "NIR 2.2 (Normattiva)"
    kind: str = ""                              # act, bill, Legge, DecretoLegislativo...
    title: str = ""
    number: str = ""
    date: str = ""                              # date of the act (YYYY-MM-DD)
    country: str = ""
    work: str = ""                              # FRBR work IRI / NIR URN
    expression: str = ""                        # FRBR expression IRI (the version)
    version_date: str = ""                      # date of this version (expression date / latest vigenza start)
    language: str = ""
    versions: list[dict] = field(default_factory=list)          # {date, type, source, id} in order
    modifications: list[dict] = field(default_factory=list)     # {type, source, destination}
    preface: str = ""
    body: list[Unit] = field(default_factory=list)
    conclusions: str = ""

    def units(self):
        for unit in self.body:
            yield from unit.walk()

    def articles(self) -> list[Unit]:
        return [u for u in self.units() if u.kind == ARTICLE]

    def references(self) -> list[Reference]:
        return [ref for unit in self.units() for ref in unit.refs]

    def counts(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for unit in self.units():
            found[unit.kind] = found.get(unit.kind, 0) + 1
        return found

    def find_article(self, wanted: str) -> Unit | None:
        key = article_key(wanted)
        return next((a for a in self.articles() if article_key(a.num) == key or a.eid == wanted), None)


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def article_key(num: str) -> str:
    """'Art. 2-bis.' / 'articolo 2 bis' / '2bis' -> '2-bis'; anything else: the words lower-cased."""
    text = normalize_space(num)
    found = _ARTICLE_NUMBER.search(text)
    if found:
        return found.group(1) + (f"-{found.group(2).lower()}" if found.group(2) else "")
    return " ".join(_LABEL_NUMBER.findall(text.lower()))


def unit_key(num: str) -> str:
    """'1.' -> '1', 'a)' -> 'a', '1-bis.' -> '1-bis' (paragraphs and points)."""
    text = normalize_space(num).strip(".)( ").lower()
    found = _ARTICLE_NUMBER.fullmatch(text)
    if found:
        return found.group(1) + (f"-{found.group(2).lower()}" if found.group(2) else "")
    return text


# --------------------------------------------------------------------------- #
# Readable view
# --------------------------------------------------------------------------- #

def header_lines(doc: LegalDocument) -> list[str]:
    lines = [doc.title or "(untitled act)"]
    facts = [f"format {doc.fmt_label}"]
    if doc.kind:
        facts.append(f"type {doc.kind}")
    if doc.number:
        facts.append(f"number {doc.number}")
    if doc.date:
        facts.append(f"date {doc.date}")
    if doc.country:
        facts.append(f"country {doc.country}")
    lines.append("; ".join(facts))
    if doc.work:
        lines.append(f"Work: {doc.work}")
    if doc.expression or doc.version_date:
        version = doc.expression or ""
        lines.append(f"This version: {version}" + (f" ({doc.version_date})" if doc.version_date else "")
                     + (f", language {doc.language}" if doc.language else ""))
    if doc.versions:
        events = [f"{v.get('date') or '?'} {v.get('type') or ''}".strip()
                  + (f" ({v['source']})" if v.get("source") else "") for v in doc.versions]
        lines.append(f"Versions / events ({len(events)}): " + "; ".join(events[:20])
                     + (" ..." if len(events) > 20 else ""))
    if doc.modifications:
        mods = [f"{m.get('type') or 'modification'} {m.get('destination') or ''}".strip()
                + (f" by {m['source']}" if m.get("source") else "") for m in doc.modifications]
        lines.append(f"Modifications recorded ({len(mods)}): " + "; ".join(mods[:15]) + (" ..." if len(mods) > 15 else ""))
    counts = doc.counts()
    shown = [f"{counts[k]} {k}{'s' if counts[k] != 1 else ''}" for k in (*CONTAINERS, ARTICLE, PARAGRAPH, POINT)
             if counts.get(k)]
    refs = doc.references()
    lines.append("Structure: " + (", ".join(shown) or "no articles") + f"; {len(refs)} references")
    return lines


def unit_lines(unit: Unit, depth: int, lines: list[str]) -> None:
    pad = "  " * depth
    extra = []
    if unit.valid_from or unit.valid_to:
        extra.append(f"in force {unit.valid_from or '?'} - {unit.valid_to or '...'}")
    if unit.status:
        extra.append(unit.status)
    suffix = f" ({'; '.join(extra)})" if extra else ""
    if unit.kind in CONTAINERS or unit.kind == ARTICLE:
        lines.append(f"{pad}{unit.label()}{suffix}" + (f" [{unit.eid}]" if unit.eid and unit.num else ""))
        if unit.text:
            lines.append(f"{pad}  {unit.text}")
    else:
        start = f"{unit.num} " if unit.num else ""
        heading = f"{unit.heading}: " if unit.heading else ""
        lines.append(f"{pad}{start}{heading}{unit.text}{suffix}".rstrip())
    for child in unit.children:
        unit_lines(child, depth + 1, lines)
    if unit.kind == ARTICLE:
        refs = [r for u in unit.walk() for r in u.refs]
        if refs:
            lines.append(f"{pad}  References: " + "; ".join(r.line() for r in refs[:12])
                         + (" ..." if len(refs) > 12 else ""))


def render_view(doc: LegalDocument, article: str = "", max_chars: int = MAX_VIEW_CHARS) -> str:
    """The act in words: header, then the structure with every article, paragraph and point (or ONE article)."""
    lines = header_lines(doc)
    if article:
        found = doc.find_article(article)
        if found is None:
            numbers = ", ".join(a.num or a.eid for a in doc.articles()[:60])
            return "\n".join(lines + [f"Article {article} not found. Articles: {numbers}"])
        lines.append("")
        unit_lines(found, 0, lines)
    else:
        if doc.preface:
            lines += ["", doc.preface]
        lines.append("")
        for unit in doc.body:
            unit_lines(unit, 0, lines)
        if doc.conclusions:
            lines += ["", doc.conclusions]
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[... cut: ask for one article (article=N) to read the rest]"
    return text


def short_description(doc: LegalDocument) -> str:
    """One line: kind, title, date, version, counts (upload description, file lists)."""
    counts = doc.counts()
    parts = [f"{doc.fmt_label} {doc.kind}".strip(), doc.title[:160]]
    if doc.date:
        parts.append(doc.date)
    if doc.version_date:
        parts.append(f"version {doc.version_date}")
    parts.append(f"{counts.get(ARTICLE, 0)} articles, {counts.get(PARAGRAPH, 0)} paragraphs, "
                 f"{len(doc.references())} references")
    return "; ".join(p for p in parts if p)
