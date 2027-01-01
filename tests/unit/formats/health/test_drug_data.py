"""
The local medicine datasets of the Health agent (engine/formats/health/drug_data.py), on small SYNTHETIC fixtures
written by the test (the real AIFA / DDInter downloads are never read nor committed):

  - AIFA: ATC codes of an Italian ingredient name (strict key first, salt-stripped next), the pack's strengths from
    PA_confezioni by AIC, "N.D." rows skipped, a search row enriched with the ATC description and "Fonte: AIFA";
  - DDInter: the files per ATC group are merged (a pair repeated in two files counted once, the worst level kept),
    Italian names meet the English INNs, rows sorted by severity with source and licence, the groups downloaded /
    missing read from the file names;
  - crosswalk: strict before salt-stripped ("potassio cloruro" -> Potassium chloride, never Sodium chloride), an
    ambiguous salt-stripped key reported and not used, the salts of a substance DDInter also lists bare accepted;
  - coverage: a pair of two ingredients whose ATC groups were not downloaded is listed as NOT covered;
  - the INN normaliser still lets Italian and English names meet, and keeps sodium and potassium chloride apart.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.formats.health import drug_data, medicines
from engine.formats.health.drug_data import AifaTables, DDInter

ATC = ("CODICE_ATC;DESCRIZIONE\nC10AA01;SIMVASTATINA\nJ01FA09;CLARITROMICINA\nB01AA03;WARFARIN\n"
       "N06AB06;SERTRALINA\nN02AX02;TRAMADOLO\nA12BA01;POTASSIO CLORURO\nB05XA03;SODIO CLORURO\nC10A;IPOLIPEMIZZANTI\n")
PACKS = ("CODICE_AIC;PRINCIPIO_ATTIVO;QUANTITA;UNITA_MISURA\n012345011;SIMVASTATINA;20;mg\n012345023;N.D.; 0.0;N.D.\n"
         "099999017;SODIO CLORURO;;\n")
MEDICINES = ('"CODICE_AIC";"DENOMINAZIONE";"DESCRIZIONE";"CODICE_ATC";"PA_ASSOCIATI";"FORMA"\n'
             '"012345011";"ZOCORIX";"20 MG 28 COMPRESSE";"C10AA01";"SIMVASTATINA";"Compressa"\n')
ONC = ("drug_a,drug_b,severity,description,source\n"
       "Simvastatin,Clarithromycin,high priority (ONC: always alert),statin levels,ONC High-Priority DDI list\n")
DDINTER_A = ("DDInterID_A,Drug_A,DDInterID_B,Drug_B,Level\n"
             "DDInter1,Simvastatin,DDInter2,Clarithromycin,Major\n"
             "DDInter3,Warfarin,DDInter2,Clarithromycin,Moderate\n"
             "DDInter4,Potassium chloride,DDInter5,Sertraline,Unknown\n"
             "DDInter6,Sodium chloride,DDInter7,Tramadol,Unknown\n")
DDINTER_B = ("DDInterID_A,Drug_A,DDInterID_B,Drug_B,Level\n"
             "DDInter3,Warfarin,DDInter2,Clarithromycin,Major\n"           # same pair, worse level: Major kept
             "DDInter3,Warfarin,DDInter1,Simvastatin,Minor\n"
             "DDInter8,Benzylpenicillin,DDInter3,Warfarin,Moderate\n"
             "DDInter9,Benzylpenicillin (sodium),DDInter3,Warfarin,Moderate\n"
             "DDInter10,Calcium gluconate,DDInter3,Warfarin,Minor\n"
             "DDInter11,Magnesium gluconate,DDInter3,Warfarin,Minor\n")


def write_fixtures(root: Path) -> dict[str, Path]:
    """The synthetic AIFA / ONC / DDInter files (also used by the Health agent's tool test)."""
    aifa, ddinter = root / "aifa", root / "ddinter"
    aifa.mkdir(parents=True)
    ddinter.mkdir(parents=True)
    (aifa / "atc.csv").write_text(ATC, encoding="utf-8")
    (aifa / "PA_confezioni.csv").write_text(PACKS, encoding="utf-8")
    (ddinter / "ddinter_downloads_code_A.csv").write_text(DDINTER_A, encoding="utf-8")
    (ddinter / "ddinter_downloads_code_B.csv").write_text(DDINTER_B, encoding="utf-8")
    (ddinter / "notes.txt").write_text("not a DDInter file", encoding="utf-8")
    (root / "medicines.csv").write_text(MEDICINES, encoding="utf-8")
    (root / "interactions.csv").write_text(ONC, encoding="utf-8")
    return {"aifa": aifa, "ddinter": ddinter, "medicines": root / "medicines.csv", "onc": root / "interactions.csv"}


@pytest.fixture
def data(tmp_path):
    return write_fixtures(tmp_path)


def test_aifa_atc_and_pack_strengths(data):
    aifa = AifaTables(data["aifa"])
    assert aifa.available() == {"PA_confezioni.csv": True, "atc.csv": True}
    assert aifa.atc_of("simvastatina") == aifa.atc_of("Simvastatin") == ["C10AA01"]
    assert aifa.atc_of("Simvastatina sale di calcio") == ["C10AA01"]           # salt-stripped fallback
    assert aifa.atc_of("ipolipemizzanti") == []                                  # only level-5 names are ingredients
    assert aifa.pack_ingredients(["12345011", "012345023"]) == {
        "012345011": [{"ingredient": "SIMVASTATINA", "quantity": "20", "unit": "mg"}]}       # N.D. skipped
    found = medicines.MedicineList(data["medicines"]).search("zocorix")
    row = aifa.enrich(found)[0]
    assert row["atc_description"] == "SIMVASTATINA" and row["ingredients"][0]["unit"] == "mg"
    assert row["source"].startswith("Fonte: AIFA") and "CC BY 4.0" in row["source"]
    assert AifaTables(data["aifa"].parent / "missing").enrich(found)[0]["source"].startswith("Fonte: AIFA")


def test_brand_to_ingredients(data):
    brands = medicines.MedicineList(data["medicines"]).brand_ingredients(["Zocorix", "simvastatina"])
    assert brands == {"Zocorix": ["SIMVASTATINA"]}


def test_ddinter_merges_files_and_sorts_by_severity(data):
    ddinter = DDInter(data["ddinter"])
    assert ddinter.groups() == "AB" and ddinter.missing_groups() == "CDGHJLMNPRSV"
    rows, resolved = ddinter.check(["simvastatina", "claritromicina", "warfarin", "paracetamolo"])
    assert [(r["dataset_pair"], r["severity"]) for r in rows] == [
        (["Simvastatin", "Clarithromycin"], "Major"), (["Clarithromycin", "Warfarin"], "Major"),
        (["Simvastatin", "Warfarin"], "Minor")]
    assert all(r["source"] == drug_data.DDINTER_SOURCE and "non-commercial" in r["licence"] for r in rows)
    assert resolved["paracetamolo"] == {"ddinter": [], "match": "not in DDInter"}
    assert not DDInter(data["ddinter"].parent / "missing").available()
    with pytest.raises(medicines.MedicineDataError):
        DDInter(data["ddinter"].parent / "missing").index()


def test_crosswalk_strict_first_and_ambiguity(data):
    ddinter, aifa = DDInter(data["ddinter"]), AifaTables(data["aifa"])
    assert ddinter.resolve("potassio cloruro") == (["Potassium chloride"], "strict")
    assert ddinter.resolve("sodio cloruro") == (["Sodium chloride"], "strict")
    assert ddinter.resolve("benzilpenicillina potassica") == (["Benzylpenicillin", "Benzylpenicillin (sodium)"],
                                                              "salt-stripped")
    names, how = ddinter.resolve("gluconato")
    assert names == [] and how.startswith("ambiguous: ") and "Calcium gluconate" in how
    entry = drug_data.crosswalk("POTASSIO CLORURO", aifa, ddinter)
    assert entry["atc"] == [{"code": "A12BA01", "description": "POTASSIO CLORURO"}]
    assert entry["ddinter"] == ["Potassium chloride"] and entry["ddinter_match"] == "strict"


def test_coverage_gap_when_no_group_was_downloaded(data):
    ddinter, aifa = DDInter(data["ddinter"]), AifaTables(data["aifa"])
    entries = [drug_data.crosswalk(n, aifa, ddinter) for n in ("sertralina", "tramadolo", "warfarin")]
    rows, _ = ddinter.check(["sertralina", "tramadolo", "warfarin"])
    gaps = drug_data.coverage_gaps(entries, ddinter, {frozenset(r["pair"]) for r in rows})
    assert [g["pair"] for g in gaps] == [["sertralina", "tramadolo"]] and "NOT covered" in gaps[0]["coverage"]


def test_components_never_split_a_single_name():
    assert drug_data.components("AMLODIPINA/ATORVASTATINA") == ["AMLODIPINA", "ATORVASTATINA"]
    assert drug_data.components("vitamina e") == ["vitamina e"]
    assert drug_data.components("x + y; z") == ["x", "y", "z"]


def test_inn_keys():
    assert medicines.inn_key("ATORVASTATINA CALCIO TRIIDRATO") == medicines.inn_key("Atorvastatin")
    assert medicines.inn_key("olmesartan medoxomil") == medicines.inn_key("Olmesartan")
    assert medicines.strict_inn_key("potassio cloruro") == medicines.strict_inn_key("Potassium chloride")
    assert medicines.strict_inn_key("potassio cloruro") != medicines.strict_inn_key("Sodium chloride")
    assert medicines.same_substance("erba di san giovanni", "St John's wort")
    assert medicines.known_licence("ONC High-Priority DDI list").startswith("no licence declared")
    assert medicines.known_licence("some list").startswith("not stated")


def test_onc_rows_carry_a_licence(data):
    rows, unknown = medicines.Interactions(data["onc"]).check(["simvastatina", "claritromicina", "warfarin"])
    assert rows[0]["licence"].startswith("no licence declared") and unknown == ["warfarin"]
    table = data["onc"].parent / "with_licence.csv"
    table.write_text("drug_a,drug_b,severity,description,source,licence\na,b,high,x,mine,CC0\n", encoding="utf-8")
    assert medicines.Interactions(table).check(["a", "b"])[0][0]["licence"] == "CC0"
