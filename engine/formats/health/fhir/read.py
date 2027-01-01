"""FHIR reading: the limits, file detection, JSON / NDJSON / XML resources turned into one shape."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.formats.common.budget import check_size


FHIR_NS = "http://hl7.org/fhir"
FHIR_SUFFIXES = (".json", ".xml", ".ndjson", ".fhir")
MAX_BYTES = 256 * 1024 * 1024
MAX_DEPTH = 64
MAX_ELEMENTS = 5_000_000
PERSON_TYPES = {"Patient", "RelatedPerson", "Person"}
PERSON_FIELDS = ("identifier", "name", "telecom", "address", "birthDate", "photo", "contact", "link")
PATIENT_REFERENCES = ("subject", "patient", "beneficiary", "individual")
SYSTEMS = {"http://loinc.org": "LOINC", "http://snomed.info/sct": "SNOMED CT", "http://unitsofmeasure.org": "UCUM",
           "http://www.nlm.nih.gov/research/umls/rxnorm": "RxNorm", "http://hl7.org/fhir/sid/icd-10": "ICD-10",
           "http://hl7.org/fhir/sid/icd-10-cm": "ICD-10-CM", "http://hl7.org/fhir/sid/icd-9-cm": "ICD-9-CM",
           "http://hl7.org/fhir/sid/cvx": "CVX", "http://hl7.org/fhir/sid/ndc": "NDC",
           "http://www.whocc.no/atc": "ATC", "urn:oid:2.16.840.1.113883.6.73": "ATC"}


class FHIRError(ValueError):
    """Not a FHIR resource (or damaged / refused)."""


def is_fhir_file(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() not in FHIR_SUFFIXES:
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return False
    head = head.lstrip(b"\xef\xbb\xbf \r\n\t")
    if head.startswith(b"{"):
        return b'"resourceType"' in head
    if head.startswith(b"<"):
        return b'"' + FHIR_NS.encode() + b'"' in head or b"'" + FHIR_NS.encode() + b"'" in head
    return False


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _depth_ok(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise FHIRError("FHIR content nested too deeply")
    if isinstance(value, dict):
        for item in value.values():
            _depth_ok(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _depth_ok(item, depth + 1)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_resource(element) -> dict:
    resource = {"resourceType": _local(element.tag)}
    resource.update(_xml_children(element, 0))
    return resource


def _xml_children(element, depth: int) -> dict:
    if depth > MAX_DEPTH:
        raise FHIRError("FHIR XML nested too deeply")
    out: dict[str, Any] = {}
    repeated: set[str] = set()
    for child in element:
        name = _local(child.tag)
        if name == "div":                                    # XHTML narrative
            out["div"] = " ".join(t.strip() for t in child.itertext() if t.strip())
            continue
        if len(child) == 1 and _local(child[0].tag)[:1].isupper():
            # resource, contained, outcome...: the element's only child is a resource (UpperCamel name)
            value: Any = _xml_resource(child[0])
        elif child.get("value") is not None and not [c for c in child if _local(c.tag) != "extension"]:
            raw = child.get("value")
            value = {"true": True, "false": False}.get(raw, raw)
        else:
            value = _xml_children(child, depth + 1)
            for attribute in ("id", "url"):
                if child.get(attribute) is not None:
                    value[attribute] = child.get(attribute)
        if name in repeated:
            out[name].append(value)
        elif name in out:
            out[name] = [out[name], value]
            repeated.add(name)
        else:
            out[name] = value
    return out


def read_fhir(path: Path) -> list[dict]:
    """The resources of the file (a Bundle stays one resource; an NDJSON export gives one per line)."""
    from xml.etree.ElementTree import ParseError

    from engine.formats.common.safety import UnsafeDocument, safe_xml

    path = Path(path)
    check_size(path, MAX_BYTES, FHIRError, "FHIR file too large")
    raw = path.read_bytes()
    stripped = raw.lstrip(b"\xef\xbb\xbf \r\n\t")
    if stripped.startswith(b"<"):
        try:
            root = safe_xml(raw)
        except UnsafeDocument as exc:
            raise FHIRError(str(exc)) from exc
        except ParseError as exc:
            raise FHIRError(f"FHIR XML malformed: {exc}") from exc
        if not root.tag.startswith("{" + FHIR_NS + "}"):
            raise FHIRError("not a FHIR XML resource (namespace)")
        if sum(1 for _ in root.iter()) > MAX_ELEMENTS:
            raise FHIRError("FHIR XML with too many elements")
        return [_xml_resource(root)]
    text = raw.decode("utf-8", errors="replace").lstrip("﻿")
    try:
        if path.suffix.lower() == ".ndjson":
            resources = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            resources = [json.loads(text)]
    except (json.JSONDecodeError, RecursionError) as exc:
        raise FHIRError(f"FHIR JSON malformed: {exc}") from exc
    for resource in resources:
        if not isinstance(resource, dict) or not isinstance(resource.get("resourceType"), str):
            raise FHIRError("not a FHIR resource (no resourceType)")
        _depth_ok(resource)
    return resources
