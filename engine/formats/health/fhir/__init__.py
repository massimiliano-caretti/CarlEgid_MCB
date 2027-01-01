"""
HL7 FHIR resources and Bundles (JSON, XML, NDJSON bulk exports; R4 and R5), shown readably, pure Python.

JSON is read as it is; XML (namespace http://hl7.org/fhir) is turned into the same shape: an element with a `value`
attribute is a primitive, repeated elements a list, `resource` / `contained` hold a resource whose element name is
its resourceType, the XHTML narrative is kept apart. Untrusted XML: entity declarations refused
(engine/knowledge/format_safety), element count and nesting bounded; JSON size and nesting bounded.

Each resource type has a describer in words: Patient, Observation (value[x], components, reference ranges,
interpretation as recorded), Condition, MedicationStatement / Request / Administration / Dispense, Medication,
DiagnosticReport (its results resolved inside the Bundle), Encounter, AllergyIntolerance, Procedure, Immunization,
Practitioner / PractitionerRole, Organization, Composition, CarePlan, ServiceRequest, Specimen, DocumentReference,
OperationOutcome; any other type is listed by its plain fields. A Bundle gives its type, the count per resource type,
then each entry.

Privacy: the identifying data of a person (Patient / RelatedPerson / Person: identifier, name, telecom, address,
birth date, photo, contacts), every `identifier`, the narrative text and the references to the patient (subject,
patient, beneficiary) are shown as "present (masked)" unless the user asks (show_identifiers).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: read, values, describer, describe. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import json
import re
from pathlib import Path
from typing import Any

from engine.formats.health.privacy import DATES_MASKED, MASKED, NOT_A_MEDICAL_DEVICE, year_only_dates
from engine.formats.common.budget import check_size

from engine.formats.health.fhir.read import (
    FHIRError,
    FHIR_NS,
    FHIR_SUFFIXES,
    MAX_BYTES,
    MAX_DEPTH,
    MAX_ELEMENTS,
    PATIENT_REFERENCES,
    PERSON_FIELDS,
    PERSON_TYPES,
    SYSTEMS,
    _depth_ok,
    _local,
    _xml_children,
    _xml_resource,
    is_fhir_file,
    read_fhir,
)
from engine.formats.health.fhir.values import (
    _first,
    _range,
    _system,
    as_list,
    choice,
    coding,
    concept,
    period,
    quantity,
)
from engine.formats.health.fhir.describer import Describer
from engine.formats.health.fhir.describe import _bundle_index, describe_fhir, short_description
