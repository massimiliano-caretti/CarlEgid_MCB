"""
Privacy of tax files and clinical records:
  - a person's codice fiscale and every IBAN are masked in the readable views of tax files (the summary
    spreadsheet keeps them; fiscal.mask_personal_ids off shows them);
  - FHIR / HL7 v2 / DICOM dates keep only their year unless the user asks for the identifiers.
"""

from __future__ import annotations

import asyncio
import csv
import json

from engine.formats.fiscal import describe_path
from engine.formats.fiscal.ade import check_f24
from engine.formats.fiscal.ids import mask_personal_ids
from engine.formats.health.fhir import describe_fhir
from engine.formats.health.hl7v2 import describe_hl7, parse_messages
from engine.formats.health.privacy import DATES_MASKED, year_only_dates
from tests.unit.formats.fiscal.test_fiscal_fatturapa import GOOD_BODY, _zip, invoice_xml, make_context, spec

PERSON_CF = "RSSMRA85T10A562S"
IBAN = "IT60X0542811101000000123456"


# --------------------------------------------------------------------------- tax files

def test_masking_keeps_entity_codes_and_file_names():
    text = (f"CF {PERSON_CF}, VAT IT01234567897, company CF 01234567897, IBAN {IBAN}, "
            "spaced IT60 X054 2811 1010 0000 0123 456 TO PAY, file IT01234567897_00001.xml")
    masked = mask_personal_ids(text)
    assert PERSON_CF not in masked and "RS***********62S" in masked
    assert IBAN not in masked and "IT60*******************3456" in masked
    assert "X054 2811" not in masked and masked.endswith("3456 TO PAY, file IT01234567897_00001.xml")
    assert "VAT IT01234567897, company CF 01234567897" in masked


def test_invoice_view_masks_the_customer_code_and_the_iban(tmp_path):
    body = GOOD_BODY.replace("<ImportoPagamento>", f"<IBAN>{IBAN}</IBAN><ImportoPagamento>")
    path = tmp_path / "IT01234567897_00007.xml"
    path.write_bytes(invoice_xml(body))
    shown = describe_path(path)
    assert PERSON_CF not in shown and IBAN not in shown and "RS***********62S" in shown
    full = describe_path(path, mask=False)
    assert PERSON_CF in full and IBAN in full


def test_f24_taxpayer_code_masked_in_the_tool(services):
    from engine.tools.formats.fiscal import FiscalFilesTool

    f24 = {"taxpayer_cf": PERSON_CF, "sections": [{"section": "erario", "rows": [
        {"code": "1001", "year": "2026", "debit": "10.00"}]}]}
    assert PERSON_CF in check_f24(f24).text()                       # the engine itself is unchanged
    result = asyncio.run(FiscalFilesTool().run({"action": "check_f24", "f24": f24}, make_context(services)))
    assert result.ok and PERSON_CF not in result.output and "RS***********62S" in result.output


def test_setting_off_shows_the_codes(services):
    from engine.tools.formats.fiscal import FiscalFilesTool

    services.settings.fiscal.mask_personal_ids = False
    try:
        f24 = {"taxpayer_cf": PERSON_CF, "sections": [{"section": "erario", "rows": [
            {"code": "1001", "year": "2026", "debit": "10.00"}]}]}
        result = asyncio.run(FiscalFilesTool().run({"action": "check_f24", "f24": f24}, make_context(services)))
        assert PERSON_CF in result.output
    finally:
        services.settings.fiscal.mask_personal_ids = True


def test_summary_spreadsheet_keeps_the_codes(services, tmp_path, monkeypatch):
    from engine.tools.formats.fiscal import FiscalFilesTool

    monkeypatch.setattr("engine.security.privacy.sensitive.mark_sensitive", lambda *a, **k: None)
    tool, context = FiscalFilesTool(), make_context(services)
    created = asyncio.run(tool.run({"action": "create_invoice", "invoice": json.dumps(spec())}, context))
    assert created.ok and IBAN not in created.output                # the readable view is masked
    summary = asyncio.run(tool.run({"action": "summary", "path": str(_zip(tmp_path)), "name": "cf"}, context))
    with summary.files[0].open(encoding="utf-8-sig") as handle:
        table = list(csv.reader(handle, delimiter=";"))
    assert any(PERSON_CF in cell for row in table for cell in row)  # the user's own file keeps them


# --------------------------------------------------------------------------- clinical dates

def test_year_only_dates_forms():
    text, changed = year_only_dates("on 2024-03-15T08:30:00+01:00 and 2023-12, value 2024 mg, 12-05")
    assert changed and text == "on 2024 and 2023, value 2024 mg, 12-05"
    assert year_only_dates("20240315083000", compact=True) == ("2024", True)
    assert year_only_dates("no dates here 1234567") == ("no dates here 1234567", False)


ORU = ("MSH|^~\\&|LAB|HOSP|EHR|CLINIC|20240301120000||ORU^R01|MSG1|P|2.5.1\r"
       "PID|1||123^^^HOSP^MR||Doe^John||19700101|M\r"
       "OBX|1|NM|2093-3^Cholesterol^LN||250|mg/dL|<200|H|||F|||20240301100000\r")


def test_hl7_dates_year_only_unless_identifiers_asked():
    messages = parse_messages(ORU)
    text = describe_hl7(messages, "lab.hl7")
    assert "2024-03-01" not in text and "sent 2024" in text and DATES_MASKED in text
    segments = describe_hl7(messages, "lab.hl7", view="segments")
    assert "20240301" not in segments and DATES_MASKED in segments
    shown = describe_hl7(messages, "lab.hl7", show_identifiers=True)
    assert "2024-03-01 12:00" in shown


def test_fhir_dates_year_only_unless_identifiers_asked():
    observation = {"resourceType": "Observation", "status": "final", "code": {"text": "Glucose"},
                   "valueQuantity": {"value": 90, "unit": "mg/dL"}, "effectiveDateTime": "2024-03-15T08:30:00Z"}
    text = describe_fhir([observation], "obs.json")
    assert "2024-03-15" not in text and "effective 2024" in text and DATES_MASKED in text
    assert "2024-03-15T08:30:00Z" in describe_fhir([observation], "obs.json", show_identifiers=True)


def test_dicom_dates_year_only_unless_identifiers_asked():
    from engine.formats.medical_imaging.dicom import describe_dataset

    class Dataset(dict):
        def __getattr__(self, name):
            try:
                return self[name]
            except KeyError:
                raise AttributeError(name) from None

    try:
        from pydicom.dataset import Dataset as Real
    except ImportError:                               # pydicom optional: a stand-in with the same lookups
        ds = Dataset(Modality="CT", StudyDate="20240315", StudyDescription="Head", SeriesDate="20240315")
    else:
        ds = Real()
        ds.Modality, ds.StudyDate, ds.StudyDescription, ds.SeriesDate = "CT", "20240315", "Head", "20240315"
    hidden = "\n".join(describe_dataset(ds))
    assert "20240315" not in hidden and "date 2024 (day and month masked)" in hidden
    assert "20240315" in "\n".join(describe_dataset(ds, show_identifiers=True))


def test_settings_default_masks():
    from engine.core.settings import FiscalSettings

    assert FiscalSettings().mask_personal_ids is True
