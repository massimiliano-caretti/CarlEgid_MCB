"""
Health files, read locally and shown with care.

  privacy.py   the shared rule: a chat that read health data is marked (mark_health_data / health_data_marked,
               thin wrappers over engine/security/privacy/sensitive.py);
               an expert call / remote model then always asks first with an explicit health-data warning
  signals.py   the common model of a biosignal recording, per-channel statistics, the description in words
  edf.py       EDF / EDF+ (C and D) / BDF (BioSemi 24-bit): header, signals, physical scaling, TAL annotations
  wfdb.py      PhysioNet WFDB: .hea + .dat (formats 16, 61, 80, 160, 212, 24, 32, 8) and MIT annotations (.atr...)
  aecg.py      HL7 annotated ECG XML (FDA aECG)
  plot.py      PNG traces with a time axis and per-channel scaling; ECG paper (25 mm/s, 10 mm/mV) for ECGs
  hl7v2.py     HL7 v2 messages: segments, fields, components, escapes; message types and results in words
  fhir.py      FHIR resources and Bundles (JSON, XML, NDJSON; R4 / R5) described per resource type

Every result carries "CarlEgid is not a medical device and does not give diagnoses"; the identifiers of the patient
(names, ids, birth dates, addresses...) are shown to the model as "present (masked)" unless the user asks.
Used by inspect_file / summarize_document, the read_health_file tool (engine/tools/formats/health.py) and the upload
descriptions (health.describe_attachments).
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, health_data_marked, mark_health_data

__all__ = ["NOT_A_MEDICAL_DEVICE", "health_data_marked", "is_biosignal_file", "is_health_file",
           "is_health_record_file", "mark_health_data", "read_biosignal"]


def is_biosignal_file(path: Path) -> bool:
    from engine.formats.health.aecg import is_aecg_file
    from engine.formats.health.edf import is_edf_file
    from engine.formats.health.wfdb import is_wfdb_header

    path = Path(path)
    return is_edf_file(path) or is_wfdb_header(path) or is_aecg_file(path) or _is_wfdb_data(path)


def _is_wfdb_data(path: Path) -> bool:
    """A .dat (or an .atr) with its .hea next to it is a WFDB record."""
    from engine.formats.health.wfdb import ANNOTATION_SUFFIXES

    return path.suffix.lower() in (".dat",) + ANNOTATION_SUFFIXES and path.with_suffix(".hea").is_file()


def is_health_record_file(path: Path) -> bool:
    """HL7 v2 messages, FHIR JSON / XML / NDJSON resources and bundles."""
    from engine.formats.health.fhir import is_fhir_file
    from engine.formats.health.hl7v2 import is_hl7v2_file

    path = Path(path)
    return is_hl7v2_file(path) or is_fhir_file(path)


def is_health_file(path: Path) -> bool:
    return is_biosignal_file(path) or is_health_record_file(path)


def read_biosignal(path: Path, annotator: str = ""):
    """The Recording of an EDF / BDF / WFDB / aECG file (signals.SignalError when it cannot be read)."""
    from engine.formats.health.aecg import is_aecg_file, read_aecg
    from engine.formats.health.edf import is_edf_file, read_edf
    from engine.formats.health.wfdb import read_wfdb

    path = Path(path)
    if is_edf_file(path):
        return read_edf(path)
    if is_aecg_file(path):
        return read_aecg(path)
    return read_wfdb(path, annotator)
