"""
The Health agent's interaction check matches Italian and English drug names through a deterministic INN normaliser
(suffix and spelling rules plus a small alias table): "claritromicina" meets "Clarithromycin", "tizanidina" meets
"Tizanidine", so a medicines list in either language finds the pairs of an English open dataset; different
substances never meet. The real local list (~/.local/share/carlegid/health/interactions.csv) is only read, when
present; the same rows are also checked from a fixture so the test runs everywhere.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.formats.health import medicines
from engine.formats.health.medicines import Interactions, inn_key, same_substance

REAL_LIST = Path.home() / ".local" / "share" / "carlegid" / "health" / "interactions.csv"
FIXTURE = ("drug_a,drug_b,severity,description,source\n"
           "Simvastatin,Clarithromycin,high priority,statin levels,ONC\n"
           "Tizanidine,Ciprofloxacin,high priority,tizanidine levels,ONC\n"
           "Fluoxetine,Selegiline,high priority,serotonin syndrome,ONC\n"
           "Ritonavir,St John's wort,high priority,lower ritonavir levels,ONC\n")
CASES = [(["simvastatina", "claritromicina"], ["Simvastatin", "Clarithromycin"]),
         (["tizanidina", "ciprofloxacina"], ["Tizanidine", "Ciprofloxacin"]),
         (["fluoxetina", "selegilina"], ["Fluoxetine", "Selegiline"])]


@pytest.mark.parametrize("pair", [
    (("claritromicina", "clarithromycin")), (("tizanidina", "tizanidine")),
    (("esomeprazolo", "esomeprazole")), (("propranololo", "propranolol")),
    (("ciprofloxacina", "ciprofloxacin")), (("teofillina", "theophylline")),
    (("fenitoina", "phenytoin")), (("litio", "lithium")), (("acido valproico", "valproic acid")),
    (("Amlodipina besilato", "amlodipine")), (("paracetamolo", "acetaminophen")),
    (("adrenalina", "epinephrine")), (("rifampicina", "rifampin")), (("iperico", "St John's wort")),
    (("anfetamina", "amphetamine")), (("destrometorfano", "dextromethorphan")),
    (("ibuprofène", "IBUPROFEN")),
])
def test_italian_and_english_inn_meet(pair):
    assert same_substance(*pair), (pair, inn_key(pair[0]), inn_key(pair[1]))


@pytest.mark.parametrize("pair", [("ibuprofen", "ketoprofen"), ("sertralina", "citalopram"),
                                  ("cetirizina", "loratadina"), ("simvastatina", "lovastatina"),
                                  ("fluoxetina", "paroxetina"), ("", "aspirina")])
def test_different_substances_never_meet(pair):
    assert not same_substance(*pair)


def test_normaliser_is_deterministic_and_offline():
    assert inn_key("Claritromicina") == inn_key("CLARITHROMYCIN") == inn_key("claritromicina")
    assert medicines.INN_ALIASES and all(key == key.lower() for key in medicines.INN_ALIASES)


def _check(table: Interactions, names: list[str]):
    hits, unknown = table.check(names)
    return [h["dataset_pair"] for h in hits], unknown


@pytest.mark.parametrize("names, pair", CASES)
def test_italian_lists_find_the_english_pairs(tmp_path, names, pair):
    path = tmp_path / "ddi.csv"
    path.write_text(FIXTURE, encoding="utf-8")
    assert _check(Interactions(path), names) == ([pair], [])
    english = [p.lower() for p in pair]
    assert _check(Interactions(path), [names[0], english[1]]) == ([pair], [])          # mixed languages


def test_non_match_is_reported_not_assumed(tmp_path):
    path = tmp_path / "ddi.csv"
    path.write_text(FIXTURE, encoding="utf-8")
    pairs, unknown = _check(Interactions(path), ["simvastatina", "paracetamolo"])
    assert pairs == [] and unknown == ["paracetamolo"]
    pairs, unknown = _check(Interactions(path), ["simvastatina", "tizanidina"])           # both known, no pair
    assert pairs == [] and unknown == []


@pytest.mark.skipif(not REAL_LIST.is_file(), reason="the local interactions list is not installed")
def test_real_local_list_read_only():
    before = REAL_LIST.stat()
    table = Interactions(REAL_LIST)
    for names, pair in CASES:
        pairs, unknown = _check(table, names)
        assert pair in pairs and unknown == [], (names, pairs)
    pairs, _ = _check(table, ["amlodipina", "paracetamolo"])
    assert pairs == []
    after = REAL_LIST.stat()
    assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)     # never modified
