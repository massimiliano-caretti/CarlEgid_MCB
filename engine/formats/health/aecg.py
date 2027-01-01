"""
HL7 annotated ECG (aECG, FDA XML, namespace urn:hl7-org:v3), pure Python + NumPy.

<AnnotatedECG> -> component/series (the rhythm series; a derivedSeries holds representative beats) ->
component/sequenceSet -> component/sequence, each with a code and a value:
  code TIME_ABSOLUTE / TIME_RELATIVE, value GLIST_TS / GLIST_PQ: head + increment (the sampling interval)
  code MDC_ECG_LEAD_<lead>, value SLIST_PQ: origin + scale (with units) + <digits> (space-separated integers)
Physical value = origin + scale * digit. Annotations of the device (annotationSet / annotation: code + value) are
listed as recorded in the file. The subject (componentOf/timepointEvent/componentOf/subjectAssignment/subject/
trialSubject: id, subjectDemographicPerson name, birthTime) is kept apart as identifiers (masked unless asked).

Untrusted XML: entity declarations refused (engine/knowledge/format_safety.check_xml), the element count bounded.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from engine.formats.health.signals import Annotation, Channel, Recording, SignalError
from engine.formats.common.budget import check_size

NS = "{urn:hl7-org:v3}"
MAX_ELEMENTS = 2_000_000
MAX_DIGITS = 50_000_000
MAX_FILE_BYTES = 256 * 1024 * 1024


def is_aecg_file(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() != ".xml":
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return False
    return b"AnnotatedECG" in head and b"urn:hl7-org:v3" in head


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(element, *names):
    for name in names:
        if element is None:
            return None
        element = next((c for c in element if _local(c.tag) == name), None)
    return element


def _children(element, name):
    return [c for c in element if _local(c.tag) == name] if element is not None else []


def _quantity(element) -> tuple[float, str]:
    if element is None:
        return 0.0, ""
    try:
        return float(element.get("value", "0")), element.get("unit", "")
    except ValueError:
        return 0.0, element.get("unit", "")


def _seconds(value: float, unit: str) -> float:
    return value * {"s": 1.0, "ms": 0.001, "us": 1e-6, "min": 60.0}.get(unit, 1.0)


def _lead_name(code: str) -> str:
    name = code.replace("MDC_ECG_LEAD_", "")
    return {"AVR": "aVR", "AVL": "aVL", "AVF": "aVF"}.get(name.upper(), name)


def read_aecg(path: Path) -> Recording:
    from xml.etree.ElementTree import ParseError

    from engine.formats.common.safety import UnsafeDocument, safe_xml

    path = Path(path)
    check_size(path, MAX_FILE_BYTES, SignalError, "aECG file too large")
    try:
        root = safe_xml(path.read_bytes())
    except UnsafeDocument as exc:
        raise SignalError(str(exc)) from exc
    except ParseError as exc:
        raise SignalError(f"aECG XML malformed: {exc}") from exc
    if _local(root.tag) != "AnnotatedECG":
        raise SignalError("not an HL7 aECG file (root is not AnnotatedECG)")
    if sum(1 for _ in root.iter()) > MAX_ELEMENTS:
        raise SignalError("aECG file with too many elements")
    series_list = [c for comp in _children(root, "component") for c in _children(comp, "series")]
    if not series_list:
        raise SignalError("aECG file without a series")
    series = series_list[0]
    leads: list[tuple[str, str, np.ndarray]] = []
    interval = 0.0
    digits_total = 0
    for set_holder in _children(series, "component"):
        sequence_set = _child(set_holder, "sequenceSet")
        if sequence_set is None:
            continue
        for holder in _children(sequence_set, "component"):
            sequence = _child(holder, "sequence")
            code = (_child(sequence, "code").get("code", "") if _child(sequence, "code") is not None else "")
            value = _child(sequence, "value")
            if value is None:
                continue
            if code.startswith("TIME_"):
                step, unit = _quantity(_child(value, "increment"))
                interval = _seconds(step, unit) if step else interval
                continue
            digits = _child(value, "digits")
            if digits is None or not digits.text:
                continue
            origin, _ = _quantity(_child(value, "origin"))
            scale, unit = _quantity(_child(value, "scale"))
            numbers = np.array([int(t) for t in re.findall(r"-?\d+", digits.text)], dtype=np.float64)
            digits_total += numbers.size
            if digits_total > MAX_DIGITS:
                raise SignalError("aECG file with too many samples")
            leads.append((_lead_name(code), unit, origin + (scale or 1.0) * numbers))
        if leads:
            break                                     # the first sequence set of the rhythm series
    if not leads or interval <= 0:
        raise SignalError("aECG file without leads or without the sampling interval")
    fs = 1.0 / interval
    channels = [Channel(name=name, unit=unit, fs=fs, samples=values.size) for name, unit, values in leads]

    def read(index: int, start: int, length: int) -> np.ndarray:
        return leads[index][2][start:start + max(0, length)]

    annotations = []
    for annotation in series.iter(f"{NS}annotation"):
        code = _child(annotation, "code")
        value = _child(annotation, "value")
        label = (code.get("displayName") or code.get("code", "")) if code is not None else ""
        if not label:
            continue
        shown = ""
        if value is not None:
            if value.get("value") is not None:
                shown = f"{value.get('value')} {value.get('unit', '')}".strip()
            else:
                shown = value.get("displayName") or value.get("code", "") or (value.text or "").strip()
        annotations.append(Annotation(math.nan, None, f"{label.replace('MDC_ECG_', '')}" + (f" = {shown}" if shown else "")))
    patient = []
    subject = None
    for element in root.iter(f"{NS}trialSubject"):
        subject = element
        break
    if subject is not None:
        ident = _child(subject, "id")
        if ident is not None:
            patient.append(("subject id", ident.get("extension") or ident.get("root", "")))
        person = _child(subject, "subjectDemographicPerson")
        if person is not None:
            name = _child(person, "name")
            if name is not None:
                patient.append(("name", " ".join(t.strip() for t in name.itertext() if t.strip())))
            birth = _child(person, "birthTime")
            if birth is not None:
                patient.append(("birth date", birth.get("value", "")))
    info = []
    effective = _child(root, "effectiveTime", "low")
    if effective is not None and effective.get("value", "")[:4].isdigit():
        info.append(("Recorded", f"{effective.get('value')[:4]} (day and month masked)"))
    gender = next((e for e in root.iter(f"{NS}administrativeGenderCode")), None)
    if gender is not None:
        info.append(("Sex", {"M": "male", "F": "female"}.get(gender.get("code", ""), gender.get("code", ""))))
    device = next((e for e in root.iter(f"{NS}manufacturerModelName")), None)
    if device is not None and (device.text or "").strip():
        info.append(("Device", device.text.strip()))
    notes = []
    if len(series_list) > 1:
        notes.append(f"{len(series_list) - 1} more series in the file (derived beats or other recordings) not shown.")
    duration = max(c.samples for c in channels) / fs
    recording = Recording(format="HL7 aECG", channels=channels, duration_s=duration, read=read,
                          annotations=annotations, info=info, patient=patient, notes=notes, ecg=True)
    return recording


def write_aecg(path: Path, leads: list[tuple[str, np.ndarray]], fs: float, subject_id: str = "",
               name: str = "", birth: str = "", annotations=()) -> Path:
    """A minimal aECG file (the tests build files with it): leads in mV written as digits of 1 uV."""
    seq = [f'<component><sequence><code code="TIME_ABSOLUTE" codeSystem="2.16.840.1.113883.6.24"/>'
           f'<value xsi:type="GLIST_TS"><head value="20240301120000.000"/>'
           f'<increment value="{1.0 / fs:g}" unit="s"/></value></sequence></component>']
    for lead, values in leads:
        digits = " ".join(str(int(round(v * 1000))) for v in values)
        seq.append(f'<component><sequence><code code="MDC_ECG_LEAD_{lead}" codeSystem="2.16.840.1.113883.6.24"/>'
                   f'<value xsi:type="SLIST_PQ"><origin value="0" unit="uV"/><scale value="1" unit="uV"/>'
                   f'<digits>{digits}</digits></value></sequence></component>')
    notes = "".join(f'<component><annotation><code code="{code}"/><value xsi:type="PQ" value="{value}" unit="{unit}"/>'
                    f'</annotation></component>' for code, value, unit in annotations)
    subject = (f'<componentOf><timepointEvent><componentOf><subjectAssignment><subject><trialSubject>'
               f'<id root="2.16.840.1.113883.3.1" extension="{subject_id}"/>'
               f'<subjectDemographicPerson><name>{name}</name><administrativeGenderCode code="F"/>'
               f'<birthTime value="{birth}"/></subjectDemographicPerson></trialSubject></subject>'
               f'</subjectAssignment></componentOf></timepointEvent></componentOf>') if subject_id or name else ""
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<AnnotatedECG xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
           '<id root="1.2.3"/><code code="93000" codeSystem="2.16.840.1.113883.6.12"/>'
           '<effectiveTime><low value="20240301120000"/><high value="20240301120010"/></effectiveTime>'
           f'{subject}<component><series><code code="RHYTHM"/><component><sequenceSet>{"".join(seq)}</sequenceSet>'
           f'</component><subjectOf><annotationSet>{notes}</annotationSet></subjectOf></series></component>'
           '</AnnotatedECG>')
    Path(path).write_text(xml, encoding="utf-8")
    return Path(path)
