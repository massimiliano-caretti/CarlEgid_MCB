"""Reading XBRL and inline XBRL (iXBRL) instances: contexts, units, facts, references."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.finance.common import FinanceError, local, parse_amount, to_decimal

from engine.formats.finance.xbrl.model import (
    Context,
    Fact,
    IX_NAMESPACES,
    Instance,
    MAX_TEXT_FACT,
    NS_DECLARATION,
    Unit,
    XLINK_HREF,
    XSI_NIL,
)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _prefixes(raw: bytes) -> dict[str, str]:
    """namespace URI -> prefix, from the declarations of the document (ElementTree drops the prefixes)."""
    text = raw[:2_000_000].decode("utf-8", errors="replace")
    mapping: dict[str, str] = {}
    for prefix, uri in NS_DECLARATION.findall(text):
        mapping.setdefault(uri, prefix)
    return mapping


def _qname(tag: str, prefixes: dict[str, str]) -> str:
    if tag.startswith("{"):
        uri, name = tag[1:].split("}", 1)
        prefix = prefixes.get(uri) or _guess_prefix(uri)
        return f"{prefix}:{name}" if prefix else name
    return tag


def _guess_prefix(uri: str) -> str:
    lowered = uri.lower()
    if "itcc" in lowered or "xbrl.it" in lowered or "infocamere" in lowered:
        return "itcc-ci"
    if "ifrs" in lowered:
        return "ifrs-full"
    if "us-gaap" in lowered or "fasb.org" in lowered:
        return "us-gaap"
    return uri.rstrip("/").rsplit("/", 1)[-1]


def _contexts_and_units(root: ElementTree.Element, instance: Instance) -> None:
    for node in root.iter():
        name = local(node.tag)
        if name == "context":
            context = Context(node.get("id", ""))
            for part in node.iter():
                part_name = local(part.tag)
                if part_name == "identifier":
                    context.entity, context.scheme = (part.text or "").strip(), part.get("scheme", "")
                elif part_name == "startDate":
                    context.start = (part.text or "").strip()[:10]
                elif part_name == "endDate":
                    context.end = (part.text or "").strip()[:10]
                elif part_name == "instant":
                    context.instant = (part.text or "").strip()[:10]
                elif part_name == "forever":
                    context.forever = True
                elif part_name == "explicitMember":
                    context.dims += ((part.get("dimension", ""), (part.text or "").strip()),)
                elif part_name == "typedMember":
                    context.dims += ((part.get("dimension", ""), " ".join(part.itertext()).strip()),)
            instance.contexts[context.id] = context
        elif name == "unit":
            divide = next((d for d in node if local(d.tag) == "divide"), None)
            if divide is not None:
                top = [(m.text or "").strip() for part in divide if local(part.tag) == "unitNumerator"
                       for m in part.iter() if local(m.tag) == "measure"]
                bottom = [(m.text or "").strip() for part in divide if local(part.tag) == "unitDenominator"
                          for m in part.iter() if local(m.tag) == "measure"]
                measure = f"{'*'.join(top)}/{'*'.join(bottom)}"
            else:
                measure = "*".join((m.text or "").strip() for m in node.iter() if local(m.tag) == "measure")
            instance.units[node.get("id", "")] = Unit(node.get("id", ""), measure)
        elif name == "schemaRef":
            href = node.get(XLINK_HREF, "")
            if href:
                instance.schema_refs.append(href)


def _numeric_from_xbrl(text: str) -> Decimal | None:
    return to_decimal((text or "").strip())


def read_instance(raw: bytes, name: str = "") -> Instance:
    """An XBRL instance document (root xbrl) or an inline XBRL XHTML report, parsed safely (no entities)."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(raw)
    except ElementTree.ParseError as exc:
        raise FinanceError(f"not well-formed XML: {exc}") from exc
    except UnsafeDocument as exc:
        raise FinanceError(str(exc)) from exc
    prefixes = _prefixes(raw)
    if local(root.tag) == "xbrl":
        instance = Instance(name, "XBRL")
        _contexts_and_units(root, instance)
        skip = {"context", "unit", "schemaRef", "linkbaseRef", "roleRef", "arcroleRef", "footnoteLink"}
        order = 0
        for node in root.iter():
            if node is root or local(node.tag) in skip or node.get("contextRef") is None:
                continue
            order += 1
            fact = Fact(_qname(node.tag, prefixes), node.get("contextRef", ""), node.get("unitRef", ""),
                        decimals=node.get("decimals", "") or node.get("precision", ""),
                        nil=node.get(XSI_NIL, "").lower() == "true", order=order)
            if fact.numeric and not fact.nil:
                fact.value = _numeric_from_xbrl(node.text or "")
                if fact.value is None:
                    instance.issues.append(f"{fact.concept} ({fact.context_ref}): value {node.text!r} is not a number")
            else:
                fact.text = re.sub(r"\s+", " ", " ".join(node.itertext())).strip()[:MAX_TEXT_FACT]
            instance.facts.append(fact)
    elif any(uri in raw[:2_000_000].decode("utf-8", errors="replace") for uri in IX_NAMESPACES):
        instance = Instance(name, "inline XBRL")
        _contexts_and_units(root, instance)
        order = 0
        for node in root.iter():
            kind = local(node.tag)
            if kind not in ("nonFraction", "nonNumeric") or not str(node.tag).startswith("{http://www.xbrl.org/"):
                continue
            order += 1
            fact = Fact(node.get("name", ""), node.get("contextRef", ""), node.get("unitRef", ""),
                        decimals=node.get("decimals", "") or node.get("precision", ""),
                        nil=node.get(XSI_NIL, "").lower() == "true", order=order)
            if kind == "nonFraction" and not fact.nil:
                try:
                    fact.scale = int(node.get("scale", "0") or 0)
                except ValueError:
                    fact.scale = 0
                fact.value = inline_number("".join(node.itertext()), node.get("format", ""), fact.scale,
                                           node.get("sign", "") == "-")
                if fact.value is None:
                    instance.issues.append(f"{fact.concept} ({fact.context_ref}): "
                                           f"{''.join(node.itertext())!r} not read as a number")
                if not fact.unit_ref:
                    fact.unit_ref = "?"
            else:
                fact.text = re.sub(r"\s+", " ", " ".join(node.itertext())).strip()[:MAX_TEXT_FACT]
            instance.facts.append(fact)
    else:
        raise FinanceError("neither an XBRL instance (root xbrl) nor an inline XBRL document (ix: facts)")
    _check_references(instance)
    return instance


def inline_number(text: str, fmt: str, scale: int = 0, negative: bool = False) -> Decimal | None:
    """The value of an ix:nonFraction: its transformation format (ixt / ixt-sec), then scale and sign."""
    rule = fmt.rsplit(":", 1)[-1].lower().replace("-", "")
    raw = re.sub(r"\s+", "", text or "")
    if rule in ("zerodash", "fixedzero", "numdash") or (raw in ("-", "–", "—") and rule != "nocontent"):
        value = Decimal(0)
    elif rule == "nocontent":
        return None
    elif rule in ("numcommadecimal", "numspacecomma", "numdotcomma", "numcommadecimalapos"):
        cleaned = raw.replace(".", "").replace(" ", "").replace("'", "").replace(",", ".")
        value = to_decimal(cleaned)
    elif rule in ("numdotdecimal", "numcommadot", "numspacedot", "numdotdecimalapos", "numunitdecimal"):
        value = to_decimal(raw.replace(",", "").replace("'", ""))
    elif not rule or rule == "numdotdecimalin":
        value = to_decimal(raw.replace(",", "")) if rule else to_decimal(raw)
        if value is None:
            value = parse_amount(raw)
    else:
        value = parse_amount(raw)
    if value is None:
        return None
    if scale:
        value = value.scaleb(scale)
    return -value if negative else value


def _check_references(instance: Instance) -> None:
    missing_contexts = sorted({f.context_ref for f in instance.facts if f.context_ref not in instance.contexts})
    if missing_contexts:
        instance.issues.append(f"facts refer to contexts that are not defined: {', '.join(missing_contexts[:8])}")
    missing_units = sorted({f.unit_ref for f in instance.facts
                            if f.numeric and f.unit_ref != "?" and f.unit_ref not in instance.units})
    if missing_units:
        instance.issues.append(f"numeric facts refer to units that are not defined: {', '.join(missing_units[:8])}")
    if any(f.unit_ref == "?" for f in instance.facts):
        instance.issues.append("inline numeric facts without unitRef")
    no_decimals = [f for f in instance.facts if f.numeric and not f.nil and not f.decimals]
    if no_decimals:
        instance.issues.append(f"{len(no_decimals)} numeric facts without decimals / precision "
                               f"(e.g. {no_decimals[0].concept})")
    seen: dict[tuple, Fact] = {}
    clashes = []
    for fact in instance.facts:
        if not fact.numeric or fact.value is None:
            continue
        key = (fact.concept, fact.context_ref, fact.unit_ref)
        other = seen.setdefault(key, fact)      # v stands for [v - step/2, v + step/2): one step apart = different
        if other is not fact and abs(other.value - fact.value) >= (other.tolerance() + fact.tolerance()) / 2:  # (review 2026-10-29)
            clashes.append(f"{fact.concept} ({fact.context_ref}): {other.value} and {fact.value}")
    if clashes:
        instance.issues.append("duplicate facts with different values: " + "; ".join(clashes[:5]))


def read_file(path: Path) -> Instance:
    path = Path(path)
    return read_instance(path.read_bytes(), path.name)
