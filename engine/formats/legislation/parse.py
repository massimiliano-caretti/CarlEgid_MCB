"""
Readers of legislative XML into engine/formats/legislation/model.py.

Akoma Ntoso (OASIS LegalDocML, namespaces .../akn/3.0 and the 2.0 / CSD drafts; any document type: act, bill,
amendment, judgment, doc...): meta/identification (FRBRWork / FRBRExpression: IRI, date, number, country,
language), lifecycle eventRefs (the versions), temporalData (periods of the units), analysis/passiveModifications
and activeModifications (textualMod), preface (docTitle, docNumber, docDate, longTitle), body / mainBody with every
hierarchy level (book ... article, paragraph, subparagraph, list / intro / point / indent / alinea, hcontainer),
<ref> / <mref> / <rref> references, conclusions. Normattiva exports Akoma Ntoso too.

NIR (Norme in Rete, the XML of Normattiva; DTD 1.x / 2.x, with or without the namespace): meta/descrittori
(urn, pubblicazione, vigenze, entratainvigore), intestazione (tipoDoc, dataDoc, numDoc, titoloDoc), formula
iniziale / finale, articolato (libro, parte, titolo, capo, sezione, articolo, comma, el / en / ep with num, rubrica,
corpo, alinea), <rif> / <mrif> references, iniziovigore / finevigore of the units, abrogations noted in the text.

Untrusted input: parsed through format_safety.safe_xml (entity declarations refused, size capped).
"""

from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.legislation.model import ARTICLE, PARAGRAPH, POINT, LegalDocument, Reference, Unit, normalize_space
from engine.formats.common.budget import check_size

MAX_LEGISLATION_BYTES = 40 * 1024 * 1024
SNIFF_BYTES = 4096
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_ROOT = re.compile(rb"<(?:[A-Za-z_][\w.-]*:)?(akomaNtoso|NIR)[\s>/]")


class LegislationError(ValueError):
    """Not a legislative XML file, or one that cannot be read."""


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element, name: str):
    return [child for child in element if local(child.tag) == name]


def _first(element, *path: str):
    """The first descendant along the local names of `path` (None when missing)."""
    current = element
    for name in path:
        if current is None:
            return None
        current = next((child for child in current if local(child.tag) == name), None)
    return current


def _attr(element, name: str, attribute: str) -> str:
    """An attribute of the first child `name` ("" when either is missing; an empty element is not "missing")."""
    child = _first(element, name) if element is not None else None
    return child.get(attribute, "") if child is not None else ""


def _find(element, name: str):
    return next((node for node in element.iter() if local(node.tag) == name), None) if element is not None else None


def _text(element) -> str:
    return normalize_space("".join(element.itertext())) if element is not None else ""


def _date(value: str) -> str:
    """'2020-01-01' / '20200101' / '2020-01-01T00:00:00' -> '2020-01-01' ('' when it is not a date)."""
    value = str(value or "").strip()
    if re.fullmatch(r"\d{8}", value):
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    found = re.match(r"\d{4}-\d{2}-\d{2}", value)
    return found.group(0) if found else ""


def sniff(data: bytes) -> str:
    """'akn' / 'nir' from the first bytes of a file ('' = neither)."""
    found = _ROOT.search(data[:SNIFF_BYTES])
    if not found:
        return ""
    return "akn" if found.group(1) == b"akomaNtoso" else "nir"


def is_legislation_file(path: Path) -> bool:
    """An Akoma Ntoso or NIR XML file (.xml / .akn / .nir), recognised by its root element."""
    path = Path(path)
    if path.suffix.lower() not in (".xml", ".akn", ".nir") or not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            return bool(sniff(handle.read(SNIFF_BYTES)))
    except OSError:
        return False


def read_legislation(path: Path) -> LegalDocument:
    path = Path(path)
    check_size(path, MAX_LEGISLATION_BYTES, LegislationError, "file too large ({size:,} bytes)")
    return parse_legislation(path.read_bytes())


def parse_legislation(data: bytes | str) -> LegalDocument:
    from engine.formats.common.safety import safe_xml

    raw = data.encode("utf-8") if isinstance(data, str) else data
    try:
        root = safe_xml(raw)
    except ElementTree.ParseError as exc:
        raise LegislationError(f"malformed XML: {exc}") from exc
    name = local(root.tag)
    if name == "akomaNtoso":
        return _read_akn(root)
    if name == "NIR":
        return _read_nir(root)
    raise LegislationError(f"not Akoma Ntoso or NIR XML (root element <{name}>)")


# --------------------------------------------------------------------------- #
# Akoma Ntoso
# --------------------------------------------------------------------------- #

AKN_LEVELS = {
    "book": "book", "part": "part", "title": "title", "chapter": "chapter", "section": "section",
    "subsection": "subsection", "division": "division", "subdivision": "division", "subpart": "part",
    "subtitle": "title", "subchapter": "chapter", "tome": "book", "article": ARTICLE, "rule": ARTICLE,
    "subrule": PARAGRAPH, "paragraph": PARAGRAPH, "subparagraph": PARAGRAPH, "clause": PARAGRAPH,
    "subclause": PARAGRAPH, "point": POINT, "indent": POINT, "item": POINT, "alinea": POINT, "sublist": POINT,
    "list": "list", "hcontainer": "hcontainer", "level": "hcontainer", "proviso": PARAGRAPH, "transitional": "hcontainer",
}
AKN_TEXT = {"content", "intro", "wrapUp", "wrap", "chapeau", "p", "listIntroduction", "listWrapUp", "crossHeading"}
REF_TAGS = {"ref", "mref", "rref", "rif", "mrif", "dref"}


def _eid(element) -> str:
    return element.get("eId") or element.get("id") or element.get("wId") or ""


def _refs(element) -> list[Reference]:
    found = []
    for node in element.iter():
        if local(node.tag) in REF_TAGS:
            href = node.get("href") or node.get(XLINK_HREF) or ""
            if href or node.text:
                found.append(Reference(_text(node), href))
    return [ref for ref in found if ref.href]


def _akn_unit(element, kind: str, periods: dict[str, tuple[str, str]], depth: int = 0) -> Unit:
    unit = Unit(kind=kind, eid=_eid(element))
    texts: list[str] = []
    for child in element:
        name = local(child.tag)
        if name == "num":
            unit.num = _text(child)
        elif name in ("heading", "subheading"):
            unit.heading = normalize_space(f"{unit.heading} {_text(child)}")
        elif depth >= MAX_DEPTH and (name in AKN_LEVELS or name in ("list", "blockList")):
            texts.append(_text(child))                 # too deep to be real structure: kept as text
            unit.refs += _refs(child)
        elif name == "list" or name == "blockList":
            # a list is not a level of its own: its intro is the unit's text, its points the unit's children
            for item in child:
                item_name = local(item.tag)
                if item_name in AKN_LEVELS and AKN_LEVELS[item_name] != "list":
                    unit.children.append(_akn_unit(item, AKN_LEVELS[item_name], periods, depth + 1))
                elif item_name in ("item",):
                    unit.children.append(_akn_unit(item, POINT, periods, depth + 1))
                else:
                    texts.append(_text(item))
                    unit.refs += _refs(item)
        elif name in AKN_LEVELS:
            unit.children.append(_akn_unit(child, AKN_LEVELS[name], periods, depth + 1))
        elif name in AKN_TEXT or name in ("blockContainer", "tblock", "foreign", "table", "quotedStructure"):
            texts.append(_text(child))
            unit.refs += _refs(child)
    unit.text = normalize_space(" ".join(t for t in texts if t))
    period = element.get("period", "").lstrip("#")
    if period in periods:
        unit.valid_from, unit.valid_to = periods[period]
    status = element.get("status", "")
    if status in ("removed", "omitted", "repealed", "ignored"):
        unit.status = "repealed" if status in ("removed", "repealed") else status
    return unit


def _akn_periods(meta, events: dict[str, str]) -> dict[str, tuple[str, str]]:
    periods: dict[str, tuple[str, str]] = {}
    for group in (meta.iter() if meta is not None else ()):
        if local(group.tag) != "temporalGroup":
            continue
        interval = next((node for node in group if local(node.tag) == "timeInterval"), None)
        if interval is None:
            continue
        start = events.get(interval.get("start", "").lstrip("#"), "")
        end = events.get(interval.get("end", "").lstrip("#"), "")
        periods[_eid(group)] = (start, end)
    return periods


def _textual_mods(meta) -> list[dict]:
    mods = []
    for node in (meta.iter() if meta is not None else ()):
        if local(node.tag) != "textualMod":
            continue
        source = _first(node, "source")
        destination = _first(node, "destination")
        mods.append({"type": node.get("type", ""),
                     "source": (source.get("href", "") if source is not None else ""),
                     "destination": (destination.get("href", "") if destination is not None else "")})
    return mods


def _akn_version(root) -> str:
    namespace = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
    if namespace.endswith("/3.0") or "/akn/3.0" in namespace:
        return "Akoma Ntoso 3.0"
    if "2.0" in namespace:
        return "Akoma Ntoso 2.0"
    return "Akoma Ntoso"


def _read_akn(root) -> LegalDocument:
    document = next((child for child in root if isinstance(child.tag, str)), None)
    if document is None:
        raise LegislationError("empty Akoma Ntoso document")
    if local(document.tag) in ("documentCollection", "amendmentList", "officialGazette") and \
            _first(document, "collectionBody") is not None:
        inner = _find(_first(document, "collectionBody"), "act")
        document = inner if inner is not None else document
    doc = LegalDocument(fmt="akn", fmt_label=_akn_version(root), kind=document.get("name") or local(document.tag))
    meta = _first(document, "meta")
    identification = _first(meta, "identification") if meta is not None else None
    work = _first(identification, "FRBRWork") if identification is not None else None
    expression = _first(identification, "FRBRExpression") if identification is not None else None
    if work is not None:
        doc.work = _attr(work, "FRBRthis", "value") or _attr(work, "FRBRuri", "value")
        doc.date = _date(_attr(work, "FRBRdate", "date"))
        doc.number = _attr(work, "FRBRnumber", "value")
        doc.country = _attr(work, "FRBRcountry", "value")
        doc.kind = _attr(work, "FRBRname", "value") or doc.kind
    if expression is not None:
        doc.expression = _attr(expression, "FRBRthis", "value")
        doc.version_date = _date(_attr(expression, "FRBRdate", "date"))
        doc.language = _attr(expression, "FRBRlanguage", "language")
    events: dict[str, str] = {}
    for event in (meta.iter() if meta is not None else ()):
        if local(event.tag) == "eventRef":
            date = _date(event.get("date", ""))
            events[_eid(event)] = date
            doc.versions.append({"date": date, "type": event.get("type", ""), "source": event.get("source", "").lstrip("#"),
                                 "id": _eid(event)})
    doc.versions.sort(key=lambda v: v["date"] or "")
    doc.modifications = _textual_mods(meta)
    periods = _akn_periods(meta, events)
    preface = _first(document, "preface")
    if preface is not None:
        title = _find(preface, "docTitle")
        doc.title = _text(title) or _text(_find(preface, "longTitle"))
        doc.number = doc.number or _text(_find(preface, "docNumber"))
        date = _find(preface, "docDate")
        if date is not None:
            doc.date = doc.date or _date(date.get("date", ""))
        doc.preface = _text(preface)
    preamble = _first(document, "preamble")
    if preamble is not None:
        doc.preface = normalize_space(f"{doc.preface} {_text(preamble)}")
    body = next((found for name in ("body", "mainBody", "judgmentBody", "debateBody", "amendmentBody")
                 if (found := _first(document, name)) is not None), None)
    if body is not None:
        loose = []
        for child in body:
            name = local(child.tag)
            if name in AKN_LEVELS:
                doc.body.append(_akn_unit(child, AKN_LEVELS[name], periods))
            elif isinstance(child.tag, str):
                loose.append(_text(child))
        if loose and not doc.body:
            doc.body.append(Unit(kind="hcontainer", text=normalize_space(" ".join(loose))))
    conclusions = _first(document, "conclusions")
    doc.conclusions = _text(conclusions)
    if not doc.title:
        doc.title = doc.work or doc.kind
    if not doc.version_date and doc.versions:
        doc.version_date = doc.versions[-1]["date"]
    return doc


# --------------------------------------------------------------------------- #
# NIR (Normattiva)
# --------------------------------------------------------------------------- #

NIR_LEVELS = {"libro": "book", "parte": "part", "titolo": "title", "capo": "chapter", "sezione": "section",
              "paragrafo": "subsection", "articolo": ARTICLE, "comma": PARAGRAPH, "el": POINT, "en": POINT,
              "ep": POINT, "lettera": POINT, "numero": POINT}
NIR_TEXT = {"corpo", "alinea", "coda", "testo", "h:p", "p", "virgolette", "decorazione"}
# A unit whose own text IS a repeal note ("((ABROGATO))", "((ARTICOLO ABROGATO DALLA L. ...))", "Abrogato.",
# "[comma soppresso]"), not a unit that repeals ANOTHER provision ("L'articolo 3 della legge n. 10 e' abrogato.")
ABROGATED = re.compile(r"^\W*(?:(?:comma|articolo|art\.|lettera|numero|capo|periodo|allegato)\s+)?"
                       r"(?:abrogat|soppress)\w*\b", re.IGNORECASE)
MAX_DEPTH = 40              # nesting of units read as structure; deeper content is kept as text (hostile files)


def _nir_unit(element, kind: str, vigenze: dict[str, tuple[str, str]], depth: int = 0) -> Unit:
    unit = Unit(kind=kind, eid=element.get("id", ""))
    texts: list[str] = []
    for child in element:
        name = local(child.tag)
        if name == "num":
            unit.num = _text(child)
        elif name in ("rubrica", "titoloart"):
            unit.heading = _text(child)
        elif name in NIR_LEVELS and depth >= MAX_DEPTH:
            texts.append(_text(child))
        elif name in NIR_LEVELS:
            unit.children.append(_nir_unit(child, NIR_LEVELS[name], vigenze, depth + 1))
        elif name in NIR_TEXT or name == "ndr" or name == "tabella":
            text = _text(child)
            texts.append(f"[note: {text}]" if name == "ndr" else text)
            unit.refs += _refs(child)
    unit.text = normalize_space(" ".join(t for t in texts if t))
    start = element.get("iniziovigore") or element.get("inizio") or ""
    end = element.get("finevigore") or element.get("fine") or ""
    if start in vigenze:
        unit.valid_from = vigenze[start][0]
    elif _date(start):
        unit.valid_from = _date(start)
    if end in vigenze:
        unit.valid_to = vigenze[end][0]
    elif _date(end):
        unit.valid_to = _date(end)
    if element.get("status") in ("abrogato", "soppresso") or (unit.text and ABROGATED.match(unit.text)
                                                              and len(unit.text) < 200):
        unit.status = "repealed"
    elif unit.children and not unit.text and all(child.status == "repealed" for child in unit.children):
        unit.status = "repealed"
    return unit


def _nir_version(root) -> str:
    namespace = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
    found = re.search(r"/nir/(\d+(?:\.\d+)?)", namespace)
    return f"NIR {found.group(1)} (Normattiva)" if found else "NIR (Normattiva)"


def _read_nir(root) -> LegalDocument:
    document = next((child for child in root if isinstance(child.tag, str)), None)
    if document is None:
        raise LegislationError("empty NIR document")
    doc = LegalDocument(fmt="nir", fmt_label=_nir_version(root), kind=document.get("tipo") or local(document.tag))
    meta = _first(document, "meta")
    descriptors = _first(meta, "descrittori") if meta is not None else None
    vigenze: dict[str, tuple[str, str]] = {}
    if descriptors is not None:
        urn = _first(descriptors, "urn")
        doc.work = _text(urn) or (urn.get("valore", "") if urn is not None else "")
        for node in descriptors.iter():
            name = local(node.tag)
            if name == "vigenza":
                start, end = _date(node.get("inizio", "")), _date(node.get("fine", ""))
                vigenze[node.get("id", "")] = (start, end)
                doc.versions.append({"date": start, "type": "in force" + (f" until {end}" if end else ""),
                                     "source": node.get("fonte", ""), "id": node.get("id", "")})
            elif name == "pubblicazione":
                doc.versions.append({"date": _date(node.get("norm", "")), "type": "publication",
                                     "source": " ".join(x for x in (node.get("tipo", ""), node.get("num", "")) if x),
                                     "id": ""})
            elif name == "entratainvigore":
                doc.versions.append({"date": _date(node.get("norm", "")), "type": "entry into force", "source": "",
                                     "id": ""})
    doc.versions.sort(key=lambda v: v["date"] or "")
    for node in (meta.iter() if meta is not None else ()):
        if local(node.tag) in ("modifichepassive", "modificheattive"):
            for mod in node:
                destination = _find(mod, "pos")
                doc.modifications.append({"type": local(mod.tag), "source": "",
                                          "destination": (destination.get(XLINK_HREF, "") if destination is not None
                                                          else "")})
    heading = _first(document, "intestazione")
    if heading is not None:
        doc.kind = _text(_first(heading, "tipoDoc")) or doc.kind
        date = _first(heading, "dataDoc")
        if date is not None:
            doc.date = _date(date.get("norm", "")) or _text(date)
        doc.number = _text(_first(heading, "numDoc"))
        doc.title = _text(_first(heading, "titoloDoc"))
    formula = _first(document, "formulainiziale")
    doc.preface = _text(formula)
    body = _first(document, "articolato")
    if body is not None:
        for child in body:
            name = local(child.tag)
            if name in NIR_LEVELS:
                doc.body.append(_nir_unit(child, NIR_LEVELS[name], vigenze))
    doc.conclusions = _text(_first(document, "formulafinale"))
    if not doc.date and doc.work:
        found = re.search(r":(\d{4}-\d{2}-\d{2})[;:]", doc.work)
        doc.date = found.group(1) if found else ""
    in_force = [v for v in doc.versions if v["type"].startswith("in force") and v["date"]]
    doc.version_date = in_force[-1]["date"] if in_force else ""
    if not doc.title:
        doc.title = " ".join(x for x in (doc.kind, doc.date, doc.number and f"n. {doc.number}") if x) or doc.work
    return doc
