"""
I58 health records (engine/formats/health): HL7 v2 messages (segments, fields, components, escape sequences, message types,
results) and FHIR resources / Bundles (JSON, XML, NDJSON), shown readably with the identifiers masked unless asked.
Every file is crafted in the test.
"""

from __future__ import annotations

import json

import pytest

from engine.formats.health.fhir import FHIRError, describe_fhir, is_fhir_file, read_fhir
from engine.formats.health.fhir import short_description as fhir_short
from engine.formats.health.hl7v2 import (
    HL7Error, describe_hl7, is_hl7v2_file, parse_messages, read_hl7_file, unescape,
)
from engine.formats.health.hl7v2 import short_description as hl7_short
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE

ORU = ("MSH|^~\\&|LAB|HOSP|EHR|CLINIC|20240301120000||ORU^R01^ORU_R01|MSG0001|P|2.5.1\r"
       "PID|1||123456^^^HOSP^MR||Doe^John^A||19700101|M|||1 Main St^^Springfield^IL^62701||555-1234|||||987-65-4321\r"
       "PV1|1|O|CLINIC^101^1||||1234^Welby^Marcus^^^Dr|||MED|||||||||V123\r"
       "ORC|RE|PL123|FL456||CM||||20240301110000|||1234^Welby^Marcus\r"
       "OBR|1|PL123|FL456|24331-1^Lipid panel^LN|||20240301100000|||||||||1234^Welby^Marcus||||||20240301120000|||F\r"
       "OBX|1|NM|2093-3^Cholesterol^LN||250|mg/dL|<200|H|||F|||20240301100000\r"
       "OBX|2|ST|8302-2^Comment^LN||Fasting \\T\\ rested\\.br\\second line \\F\\ pipe \\X41\\||||||F\r"
       "OBX|3|CE|882-1^ABO group^LN||A^Blood group A^LN||||||F\r"
       "OBX|4|ED|PDF^Report^LN||^application^pdf^Base64^JVBERi0xLjQ=||||||F\r"
       "NTE|1|L|Sample slightly hemolyzed\r"
       "ZPI|secret|John Doe stuff\r")
ADT = ("MSH|^~\\&|ADT|HOSP|EHR|CLINIC|20240301||ADT^A01|MSG2|P|2.3\n"
       "EVN|A01|20240301\nPID|1||777^^^HOSP^MR||Roe^Jane||19800202|F\n"
       "NK1|1|Roe^Richard|SPO^Spouse^HL70063|2 Oak^^Town|555-9999\n"
       "AL1|1|DA|PEN^Penicillin^L|SV|Hives\nDG1|1||I10^Hypertension^I10||20240301|A\n")
SECRETS = ("Doe", "John", "123456", "19700101", "1970-01-01", "Main St", "555-1234", "987-65-4321", "Roe", "777",
           "Richard", "555-9999", "secret")


# --------------------------------------------------------------------------- #
# HL7 v2
# --------------------------------------------------------------------------- #

def test_escape_sequences():
    assert unescape(r"a\F\b\S\c\T\d\R\e\E\f") == "a|b^c&d~e\\f"
    assert unescape(r"line\.br\next \H\bold\N\ \X4142\ \.sp\x \Cxxyy\ok") == "line\nnext bold AB  x ok"
    assert unescape(r"keep \Q\ unknown") == r"keep \Q\ unknown"
    assert unescape("no escapes") == "no escapes"
    assert unescape("a#F#b", "|^~#&") == "a|b"                                 # another escape character


def test_parse_messages_mllp_batch_and_separators():
    framed = "\x0b" + ORU + "\x1c\r" + "\x0b" + ADT + "\x1c\r"
    messages = parse_messages("FHS|^~\\&\rBHS|^~\\&\r" + framed + "BTS|2\rFTS|1\r")
    assert len(messages) == 2
    assert [s.name for s in messages[1].segments] == ["MSH", "EVN", "PID", "NK1", "AL1", "DG1"]
    msh = messages[0].first("MSH")
    assert msh.fields[1] == "|" and msh.fields[2] == "^~\\&" and msh.fields[9] == "ORU^R01^ORU_R01"
    other = parse_messages("MSH#$*@%#APP#FAC####ADT$A08#1#P#2.4\rPID#1##42$$$H##Smith$Ann\r")
    assert other[0].separators == "#$*@%" and other[0].first("PID").fields[5] == "Smith$Ann"
    with pytest.raises(HL7Error):
        parse_messages("PID|1||x\r")
    with pytest.raises(HL7Error):
        parse_messages("")


def test_hl7_summary_masks_identifiers_and_reads_results():
    text = describe_hl7(parse_messages(ORU + ADT), "lab.hl7")
    assert text.startswith(NOT_A_MEDICAL_DEVICE)
    for secret in SECRETS:
        assert secret not in text, secret
    assert "Message 1: ORU^R01 (unsolicited observation result), HL7 version 2.5.1" in text
    assert "Message 2: ADT^A01 (admit / visit notification)" in text
    assert "From LAB / HOSP to EHR / CLINIC, sent 2024, " in text
    assert "Patient: identifiers present (masked); name present (masked); birth date present (masked); sex male" in text
    assert "Result: Cholesterol (2093-3, LN) = 250 mg/dL (reference <200), flag H (high, as recorded), final" in text
    assert "Fasting & rested\nsecond line | pipe A" in text
    assert "= Blood group A (A, LN)" in text and "encapsulated data (pdf" in text and "JVBERi" not in text
    assert "attending Dr Marcus Welby (1234)" in text                      # professionals are not masked
    assert "Allergy: Penicillin (PEN, L), reaction Hives, severity severe (as recorded)" in text
    assert "Contact person: Spouse (SPO, HL70063); name present (masked)" in text
    assert "ZPI (site-defined segment): present (masked)" in text
    assert "Masked (identifiers; shown only if the user asks: show_identifiers)" in text
    shown = describe_hl7(parse_messages(ORU + ADT), "lab.hl7", show_identifiers=True)
    assert "name John A Doe" in shown and "birth date 1970-01-01" in shown and "secret | John Doe stuff" in shown
    assert "Identifiers shown on request." in shown


def test_hl7_segments_view_names_fields():
    text = describe_hl7(parse_messages(ORU), "lab.hl7", view="segments")
    assert "PID (patient identification)" in text and "PID-5 patient name: present (masked)" in text
    assert "OBX-3 observation identifier: 2093-3^Cholesterol^LN" in text and "MSH-9 message type: ORU^R01^ORU_R01" in text
    assert "PID-8 administrative sex: M" in text and "Doe" not in text
    assert "ZPI-1: present (masked)" in text


def test_hl7_files_detected_and_short_description(tmp_path):
    path = tmp_path / "msg.hl7"
    path.write_text(ORU, encoding="utf-8")
    assert is_hl7v2_file(path)
    framed = tmp_path / "framed.txt"
    framed.write_bytes(b"\x0b" + ADT.encode() + b"\x1c\r")
    assert is_hl7v2_file(framed) and len(read_hl7_file(framed)) == 1
    plain = tmp_path / "notes.txt"
    plain.write_text("MSHALL be fine")
    assert not is_hl7v2_file(plain)
    latin = tmp_path / "latin.hl7"
    latin.write_bytes(ADT.replace("Roe^Jane", "R\xf6e^J\xe4ne").encode("latin-1"))
    assert read_hl7_file(latin)[0].first("PID").fields[5] == "R\xf6e^J\xe4ne"
    line = hl7_short(read_hl7_file(path))
    assert line.startswith("HL7 v2: 1 message: ORU^R01 (unsolicited observation result); 4 results")
    assert "Doe" not in line and NOT_A_MEDICAL_DEVICE in line


# --------------------------------------------------------------------------- #
# FHIR
# --------------------------------------------------------------------------- #

BUNDLE = {"resourceType": "Bundle", "type": "collection", "entry": [
    {"fullUrl": "urn:uuid:p1", "resource": {
        "resourceType": "Patient", "id": "p1", "identifier": [{"system": "http://hosp/mrn", "value": "MRN-1"}],
        "name": [{"family": "Doe", "given": ["John"]}], "gender": "male", "birthDate": "1970-01-01",
        "address": [{"line": ["1 Main St"], "city": "Springfield"}], "telecom": [{"system": "phone", "value": "555-1234"}],
        "text": {"status": "generated", "div": "<div xmlns=\"http://www.w3.org/1999/xhtml\">John Doe</div>"}}},
    {"fullUrl": "urn:uuid:o1", "resource": {
        "resourceType": "Observation", "id": "o1", "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "718-7", "display": "Hemoglobin"}]},
        "subject": {"reference": "urn:uuid:p1", "display": "John Doe"}, "effectiveDateTime": "2024-03-01",
        "valueQuantity": {"value": 10.1, "unit": "g/dL"},
        "interpretation": [{"coding": [{"code": "L", "display": "Low"}]}],
        "referenceRange": [{"low": {"value": 12, "unit": "g/dL"}, "high": {"value": 16, "unit": "g/dL"}}]}},
    {"resource": {"resourceType": "Observation", "status": "final", "code": {"text": "Blood pressure"},
                  "component": [{"code": {"text": "Systolic"}, "valueQuantity": {"value": 120, "unit": "mmHg"}},
                                {"code": {"text": "Diastolic"}, "valueQuantity": {"value": 80, "unit": "mmHg"}}],
                  "subject": {"reference": "Patient/p1"}}},
    {"resource": {"resourceType": "Condition", "clinicalStatus": {"coding": [{"code": "active"}]},
                  "code": {"coding": [{"system": "http://snomed.info/sct", "code": "38341003",
                                       "display": "Hypertension"}]},
                  "onsetDateTime": "2020-05-01", "subject": {"reference": "Patient/p1"}}},
    {"resource": {"resourceType": "MedicationStatement", "status": "active",
                  "medicationCodeableConcept": {"text": "Lisinopril 10 mg"}, "dosage": [{"text": "once daily"}],
                  "subject": {"reference": "Patient/p1"}}},
    {"resource": {"resourceType": "DiagnosticReport", "status": "final", "code": {"text": "CBC"},
                  "result": [{"reference": "urn:uuid:o1"}], "conclusion": "Values within the reported ranges",
                  "subject": {"reference": "Patient/p1"}}},
    {"resource": {"resourceType": "Encounter", "status": "finished",
                  "class": {"code": "AMB", "display": "ambulatory"},
                  "period": {"start": "2024-03-01T09:00", "end": "2024-03-01T10:00"},
                  "subject": {"reference": "Patient/p1"}}},
    {"resource": {"resourceType": "Practitioner", "name": [{"family": "Welby", "given": ["Marcus"], "prefix": ["Dr"]}]}},
    {"resource": {"resourceType": "Basic", "code": {"text": "custom"}, "author": {"display": "someone"}}},
]}
FHIR_SECRETS = ("Doe", "John", "MRN-1", "1970-01-01", "Main St", "555-1234")


def test_fhir_bundle_json_readably_and_masked(tmp_path):
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(BUNDLE))
    assert is_fhir_file(path)
    text = describe_fhir(read_fhir(path), path.name)
    assert text.startswith(NOT_A_MEDICAL_DEVICE)
    for secret in FHIR_SECRETS:
        assert secret not in text, secret
    assert "FHIR Bundle (collection) bundle.json: 9 resources: Patient 1, Observation 2, Condition 1" in text
    assert "1. Patient: name present (masked); gender male; birth date present (masked)" in text
    assert ("Observation (final): Hemoglobin [718-7, LOINC]; = 10.1 g/dL; reference 12 g/dL-16 g/dL; "
            "interpretation Low [L] (as recorded); effective 2024; subject the patient (reference masked)") in text
    assert "Blood pressure; Systolic = 120 mmHg; Diastolic = 80 mmHg" in text
    assert "Condition: Hypertension [38341003, SNOMED CT]; clinical status active; onset 2020" in text
    assert "MedicationStatement (active): Lisinopril 10 mg; dosage once daily" in text
    assert "1 results: Observation: Hemoglobin [718-7, LOINC]" in text                # resolved inside the Bundle
    assert "Encounter (finished): class ambulatory [AMB]; period 2024 to 2024" in text
    assert "Practitioner: name Dr Marcus Welby" in text and "Basic: code custom" in text
    assert "Masked (shown only if the user asks: show_identifiers)" in text and "narrative text" in text
    shown = describe_fhir(read_fhir(path), path.name, show_identifiers=True)
    assert "name John Doe" in shown and "identifier mrn MRN-1" in shown and "narrative: John Doe" in shown
    assert "subject Patient John Doe" in shown
    line = fhir_short(read_fhir(path))
    assert line.startswith("FHIR Bundle (collection) of 9 resources: Patient 1") and "Doe" not in line


def test_fhir_xml_resource_and_bundle(tmp_path):
    xml = ('<Bundle xmlns="http://hl7.org/fhir"><type value="collection"/>'
           '<entry><fullUrl value="urn:uuid:p1"/><resource><Patient><id value="p1"/>'
           '<text><status value="generated"/><div xmlns="http://www.w3.org/1999/xhtml">Jane Roe</div></text>'
           '<identifier><value value="MRN-9"/></identifier><name><family value="Roe"/><given value="Jane"/>'
           '<given value="Q"/></name><gender value="female"/><birthDate value="1980-02-02"/></Patient></resource></entry>'
           '<entry><resource><Observation><status value="final"/><code><coding><system value="http://loinc.org"/>'
           '<code value="8867-4"/><display value="Heart rate"/></coding></code>'
           '<subject><reference value="urn:uuid:p1"/></subject><valueQuantity><value value="72"/>'
           '<unit value="beats/min"/></valueQuantity></Observation></resource></entry></Bundle>')
    path = tmp_path / "bundle.xml"
    path.write_text(xml)
    assert is_fhir_file(path)
    [bundle] = read_fhir(path)
    patient = bundle["entry"][0]["resource"]
    assert patient["resourceType"] == "Patient" and patient["name"]["given"] == ["Jane", "Q"]
    text = describe_fhir([bundle], "bundle.xml")
    assert "Roe" not in text and "MRN-9" not in text and "gender female" in text
    assert "Heart rate [8867-4, LOINC]; = 72 beats/min" in text and "the patient (reference masked)" in text
    assert "name Jane Q Roe" in describe_fhir([bundle], "bundle.xml", show_identifiers=True)


def test_fhir_ndjson_and_r5_shapes(tmp_path):
    lines = [{"resourceType": "MedicationStatement", "status": "recorded",
              "medication": {"concept": {"coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm",
                                                     "code": "314076", "display": "lisinopril 10 MG"}]}},
              "subject": {"reference": "Patient/x"}},
             {"resourceType": "Encounter", "status": "completed",
              "class": [{"coding": [{"code": "IMP", "display": "inpatient encounter"}]}],
              "actualPeriod": {"start": "2024-01-01"}}]
    path = tmp_path / "export.ndjson"
    path.write_text("\n".join(json.dumps(r) for r in lines))
    text = describe_fhir(read_fhir(path), path.name)
    assert "FHIR file export.ndjson: 2 resources: MedicationStatement 1, Encounter 1" in text
    assert "lisinopril 10 MG [314076, RxNorm]" in text and "class inpatient encounter [IMP]" in text
    assert "period from 2024" in text


def test_fhir_hostile_and_foreign_files_refused(tmp_path):
    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "x">]><Patient xmlns="http://hl7.org/fhir">'
                    '<gender value="&a;"/></Patient>')
    assert is_fhir_file(bomb)
    with pytest.raises(FHIRError, match="entity"):
        read_fhir(bomb)
    plain = tmp_path / "data.json"
    plain.write_text('{"name": "not fhir"}')
    assert not is_fhir_file(plain)
    deep = tmp_path / "deep.json"
    deep.write_text('{"resourceType": "Basic", "x": ' + "[" * 100 + "]" * 100 + "}")
    with pytest.raises(FHIRError, match="nested"):
        read_fhir(deep)
    broken = tmp_path / "broken.json"
    broken.write_text('{"resourceType": "Patient", ')
    with pytest.raises(FHIRError, match="malformed"):
        read_fhir(broken)
    other_xml = tmp_path / "other.xml"
    other_xml.write_text('<root xmlns="http://example.org">"http://hl7.org/fhir"</root>')
    with pytest.raises(FHIRError, match="namespace"):
        read_fhir(other_xml)
