"""
Health records for search and the knowledge index (engine/formats/health): HL7 v2 messages (.hl7 / .hl7v2 / .er7, one
section per message) and FHIR resources (a .json / .xml / .ndjson whose content is FHIR, one section per resource of
a Bundle). The sections are the readable descriptions with the patient's identifiers MASKED (names, ids, birth
dates, addresses, phone numbers, references to the patient), so a search never brings them back to the model;
inspect_file / read_health_file show them only when the user asks.
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import Extractor, LoadedDocument, Section


def is_fhir_document(path: Path) -> bool:
    from engine.formats.health.fhir import is_fhir_file

    return is_fhir_file(path)


def load_hl7_document(path: Path) -> LoadedDocument:
    from engine.formats.health.hl7v2 import describe_message, read_hl7_file

    sections = []
    for number, message in enumerate(read_hl7_file(path), 1):
        text, _ = describe_message(message, number)
        sections.append(Section(text, f"message {number}"))
    return LoadedDocument(sections, title=Path(path).stem, extractor="hl7")


def load_fhir_document(path: Path) -> LoadedDocument:
    from engine.formats.health.fhir import Describer, _bundle_index, as_list, read_fhir

    sections = []
    for resource in read_fhir(path):
        if resource.get("resourceType") == "Bundle":
            index = _bundle_index(resource)
            entries = [e.get("resource") for e in as_list(resource.get("entry"))
                       if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
        else:
            index, entries = {}, [resource]
        for entry in entries:
            sections.append(Section(Describer(False, index).describe(entry),
                                    f"{entry.get('resourceType', 'resource')} {len(sections) + 1}"))
    return LoadedDocument(sections, title=Path(path).stem, extractor="fhir")


FHIR_EXTRACTOR = Extractor("fhir", (".json", ".xml", ".ndjson"), load_fhir_document)
