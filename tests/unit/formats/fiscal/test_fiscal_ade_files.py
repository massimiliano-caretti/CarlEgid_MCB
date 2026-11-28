"""
Agenzia delle Entrate telematic files - engine/formats/fiscal/ade.py: LIPE XML (VP6 / VP14 arithmetic, identifiers), daily
receipts XML (VAT per rate, totals, payments), fixed-width supplies (record structure, control character, record A
header, fiscal codes, field-code elements, record Z counters), F24 rows (totals, balance, formats), the detection
used by inspect_file and the check_f24 action of the fiscal_files tool.
"""

from __future__ import annotations

import asyncio

from engine.formats.fiscal import NOTICE, describe_path, is_fiscal_file
from engine.formats.fiscal.ade import check_f24, lipe_report, receipts_report, records_report
from engine.formats.fiscal.fatturapa import root_of

CF_PERSON = "RSSMRA85T10A562S"
VAT = "01234567897"


def lipe(vp4="1000,00", vp5="400,00", vp6_due="600,00", vp14_pay="550,00", acconto="50,00") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<iv:Fornitura xmlns:iv="urn:www.agenziaentrate.gov.it:specificheTecniche:sco:ivp">
 <iv:Intestazione><iv:CodiceFornitura>IVP18</iv:CodiceFornitura></iv:Intestazione>
 <iv:Comunicazione identificativo="00001">
  <iv:Frontespizio><iv:CodiceFiscale>{VAT}</iv:CodiceFiscale><iv:AnnoImposta>2026</iv:AnnoImposta>
   <iv:PartitaIVA>{VAT}</iv:PartitaIVA></iv:Frontespizio>
  <iv:DatiContabili><iv:Modulo><iv:NumeroModulo>1</iv:NumeroModulo><iv:Trimestre>2</iv:Trimestre>
   <iv:TotaleOperazioniAttive>5000,00</iv:TotaleOperazioniAttive><iv:TotaleOperazioniPassive>2000,00</iv:TotaleOperazioniPassive>
   <iv:IvaEsigibile>{vp4}</iv:IvaEsigibile><iv:IvaDetratta>{vp5}</iv:IvaDetratta><iv:IvaDovuta>{vp6_due}</iv:IvaDovuta>
   <iv:Acconto>{acconto}</iv:Acconto><iv:ImportoDaVersare>{vp14_pay}</iv:ImportoDaVersare></iv:Modulo></iv:DatiContabili>
 </iv:Comunicazione>
</iv:Fornitura>""".encode()


RECEIPTS = b"""<?xml version="1.0" encoding="UTF-8"?>
<n1:DatiCorrispettivi versione="COR10" xmlns:n1="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/corrispettivi/dati/v1.0">
 <Trasmissione><Progressivo>42</Progressivo><Formato>COR10</Formato>
  <Dispositivo><Tipo>RT</Tipo><IdDispositivo>99MEX012345</IdDispositivo></Dispositivo></Trasmissione>
 <DataOraRilevazione>2026-10-08T21:00:00</DataOraRilevazione>
 <DatiRT>
  <Riepilogo><IVA><AliquotaIVA>22.00</AliquotaIVA><Imposta>22.00</Imposta></IVA><Ammontare>100.00</Ammontare>
   <TotaleAmmontareResi>0.00</TotaleAmmontareResi><TotaleAmmontareAnnulli>0.00</TotaleAmmontareAnnulli></Riepilogo>
  <Riepilogo><IVA><AliquotaIVA>10.00</AliquotaIVA><Imposta>9.00</Imposta></IVA><Ammontare>50.00</Ammontare></Riepilogo>
  <Riepilogo><Natura>N4</Natura><Ammontare>20.00</Ammontare></Riepilogo>
  <Totali><NumeroDocCommerciali>12</NumeroDocCommerciali><PagatoContanti>80.00</PagatoContanti>
   <PagatoElettronico>101.00</PagatoElettronico></Totali>
 </DatiRT>
</n1:DatiCorrispettivi>"""


def record(kind: str, body: str) -> str:
    """One 1900-character record without its line end: 1897 data characters + the control character 'A'."""
    return (kind + body).ljust(1897)[:1897] + "A"


def supply(b_count=1, extra_d=False, z_counts=None) -> bytes:
    a = record("A", " " * 14 + "CUR26" + "10" + VAT.ljust(16))
    records = [a]
    for _ in range(b_count):
        records.append(record("B", CF_PERSON + "00000001"))
    elements = "DA001001" + "12345".rjust(16) + "DA001002" + "MARIO".ljust(16)
    detail = record("D", (CF_PERSON + "00000001").ljust(88) + elements)
    records += [detail] + ([detail] if extra_d else [])
    counts = z_counts or [b_count, 2 if extra_d else 1]
    records.append(record("Z", " " * 14 + "".join(f"{n:09d}" for n in counts)))
    return ("\r\n".join(records) + "\r\n").encode("latin-1")


# --------------------------------------------------------------------------- LIPE

def test_lipe_correct_settlement():
    report = lipe_report(root_of(lipe()), "lipe.xml")
    assert report.errors == [], report.errors
    text = report.text()
    assert "Module 1 (quarter 2)" in text and "VP14 col.1 amount to pay: 550.00" in text
    assert "computed VP14: to pay 550.00" in text


def test_lipe_arithmetic_errors():
    report = lipe_report(root_of(lipe(vp6_due="650,00", vp14_pay="700,00")), "lipe.xml")
    joined = "\n".join(report.errors)
    assert "VP6 is 650.00 (payable - credit) but VP4 - VP5 = 600.00" in joined
    assert "VP14 is 700.00" in joined and "= 600.00" in joined


# --------------------------------------------------------------------------- receipts

def test_daily_receipts_totals_and_vat():
    report = receipts_report(root_of(RECEIPTS), "rt.xml")
    text = report.text()
    assert "22%: amount 100.00, VAT 22.00" in text and "N4: amount 20.00" in text
    assert "Totals: amount 170.00, VAT 31.00, gross 201.00" in text
    assert "NumeroDocCommerciali 12" in text
    assert any("10%: VAT 9.00 but 50.00 x 10% = 5.00" in w for w in report.warnings)
    assert not report.errors


# --------------------------------------------------------------------------- fixed-width supplies

def test_fixed_width_supply_structure():
    report = records_report(supply(), "cu.txt")
    text = report.text()
    assert "Certificazione Unica (CU)" in text and "length 1898" in text
    assert "Record types: A x1, B x1, D x1, Z x1" in text
    assert f"supplier fiscal code {VAT}" in text
    assert "DA001001=12345" in text and "DA001002=MARIO" in text
    assert report.errors == [] and report.warnings == [], (report.errors, report.warnings)
    assert any("not interpreted" in n for n in report.notes)


def test_fixed_width_supply_errors():
    bad = supply(z_counts=[3, 1]).replace(b"A\r\nB", b"X\r\nB", 1)          # Z counts and a broken control char
    report = records_report(bad, "cu.txt")
    joined = "\n".join(report.errors)
    assert "record Z declares 3 records B, the file has 1" in joined
    assert "without the control character 'A' in position 1898" in joined
    short = supply().replace(b"A\r\nZ", b"\r\nZ")
    assert any("different length" in e for e in records_report(short, "cu.txt").errors)


def test_fixed_width_detection(tmp_path):
    path = tmp_path / "CU2026.txt"
    path.write_bytes(supply())
    assert is_fiscal_file(path)
    text = describe_path(path)
    assert "fixed-width supply" in text and text.endswith(NOTICE)
    plain = tmp_path / "notes.txt"
    plain.write_text("A short note\nnothing fiscal here\n")
    assert not is_fiscal_file(plain)
    for name, data in (("lipe.xml", lipe()), ("rt.xml", RECEIPTS)):
        (tmp_path / name).write_bytes(data)
        assert is_fiscal_file(tmp_path / name)
    assert "LIPE" in describe_path(tmp_path / "lipe.xml")


# --------------------------------------------------------------------------- F24

F24 = {"taxpayer_cf": CF_PERSON, "sections": [
    {"section": "erario", "rows": [{"code": "4001", "year": "2025", "debit": "1200.00"},
                                   {"code": "6099", "year": "2025", "credit": "200.00"}], "balance": "1000.00"},
    {"section": "inps", "rows": [{"code": "P10", "year": "2025", "installment": "0102", "debit": 300}]},
], "balance": "1300.00"}


def test_f24_totals_and_formats():
    report = check_f24(F24)
    assert report.errors == [], report.errors
    assert "Final balance: 1,300.00" in report.text()
    wrong = {**F24, "balance": "1500", "sections": [{"section": "erario", "rows": [
        {"code": "40", "year": "25", "installment": "0301", "debit": "10.005"}]}]}
    joined = "\n".join(check_f24(wrong).errors)
    assert "tax code '40'" in joined and "reference year '25'" in joined and "instalment 03 of 01" in joined
    assert "more than 2 decimals" in joined and "declared final balance 1500" in joined
    zero = check_f24({"taxpayer_cf": CF_PERSON, "sections": [{"rows": [{"code": "1001", "debit": 100},
                                                                       {"code": "6001", "credit": 100}]}]})
    assert "only through the Agenzia" in zero.text()


def test_f24_through_the_tool(services):
    from engine.tools.framework.base import ToolContext
    from engine.tools.formats.fiscal import FiscalFilesTool

    async def emit(event):
        return None

    context = ToolContext(conversation_id="f24", model_name="m", services=services, emit=emit)
    result = asyncio.run(FiscalFilesTool().run({"action": "check_f24", "f24": F24}, context))
    assert result.ok and "Final balance: 1,300.00" in result.output and NOTICE in result.output
    failed = asyncio.run(FiscalFilesTool().run({"action": "check_f24", "f24": {"sections": []}}, context))
    assert not failed.ok
