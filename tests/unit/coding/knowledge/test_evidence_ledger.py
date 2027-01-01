"""Evidence ledger and its cache (TODO I220 P1 f, engine/coding/knowledge/evidence_ledger.py)."""

from __future__ import annotations

import json

from engine.coding.knowledge.evidence_ledger import (
    CONFIRMED, CONTRADICTED, END_TITLE, NOTE_TITLE, UNCERTAIN, Check, Evidence, EvidenceLedger, FactCache, Source,
    cached_entry, claim_text)
from engine.coding.knowledge.versions import ResolvedVersion


def _entry(symbol="pandas.DataFrame.map", package="pandas", generation=1, typed=True, language="python"):
    return Evidence(claim=claim_text(symbol, package, "2.2.1"), package=package, language=language, symbol=symbol,
                    version="2.2.1", version_source="installed", used_by=["app.py"], generation=generation,
                    reasons=["not used anywhere else in the project"], typed=typed)


def test_a_source_alone_keeps_the_claim_uncertain():
    ledger = EvidenceLedger()
    entry = ledger.add(_entry())
    ledger.attach_source("pandas", Source("installed_signature", "lookup_api pandas.DataFrame.map", "2.2.1"))
    assert entry.status == UNCERTAIN and len(entry.sources) == 1
    line = ledger._line(entry)
    assert "UNCERTAIN (a source was read, no check has run it yet)" in line


def test_same_claim_from_two_files_is_one_entry():
    ledger = EvidenceLedger()
    ledger.add(_entry())
    other = _entry()
    other.used_by = ["b.py"]
    assert ledger.add(other) is ledger.entries[0]
    assert ledger.entries[0].used_by == ["app.py", "b.py"]


def test_targeted_run_naming_the_symbol_confirms_and_a_failure_contradicts():
    ledger = EvidenceLedger()
    mapped, merged = ledger.add(_entry()), ledger.add(_entry("pandas.DataFrame.merge"))
    ledger.link_check(Check("targeted_run", "python -c ...", True, 1), code="df.map(str)")
    assert (mapped.status, merged.status) == (CONFIRMED, UNCERTAIN)
    ledger.link_check(Check("targeted_run", "python t.py", False, 1),
                      output="AttributeError: 'DataFrame' object has no attribute 'merge'")
    assert merged.status == CONTRADICTED and merged.check.command == "python t.py"


def test_a_check_started_before_the_edit_proves_nothing():
    ledger = EvidenceLedger()
    entry = ledger.add(_entry(generation=3))
    ledger.link_check(Check("type_check", "mypy app.py", True, 2), code="")
    assert entry.status == UNCERTAIN


def test_type_check_confirms_only_typed_packages_of_its_language():
    ledger = EvidenceLedger()
    typed, untyped = ledger.add(_entry()), ledger.add(_entry("requests.get", "requests", typed=False))
    js = ledger.add(_entry("lodash.debounce", "lodash", language="js"))
    ledger.link_check(Check("type_check", "mypy .", True, 1, language="python"))
    assert (typed.status, untyped.status, js.status) == (CONFIRMED, UNCERTAIN, UNCERTAIN)


def test_tests_confirm_only_the_packages_they_touch():
    ledger = EvidenceLedger()
    pandas, numpy = ledger.add(_entry()), ledger.add(_entry("numpy.linalg.solve", "numpy"))
    ledger.link_check(Check("test", "pytest tests/test_a.py", True, 1), packages={"numpy"})
    assert (pandas.status, numpy.status) == (UNCERTAIN, CONFIRMED)


def test_edit_note_names_version_status_and_sources():
    ledger = EvidenceLedger()
    entry = ledger.add(_entry())
    resolved = ResolvedVersion("pandas", "python", "2.2.1", "installed", locked="2.1.0", lockfile="uv.lock")
    note = ledger.edit_note([entry], {"pandas": resolved}, {"pandas": ["docs of this version https://pypi.org/project/pandas/2.2.1/"]})
    assert note.startswith(NOTE_TITLE)
    assert "pandas 2.2.1 (installed; uv.lock pins 2.1.0)" in note
    assert "UNCERTAIN: pandas.DataFrame.map exists" in note
    assert "https://pypi.org/project/pandas/2.2.1/" in note
    assert ledger.edit_note([], {}, {}) == ""


def test_end_note_once_and_only_while_claims_are_open():
    ledger = EvidenceLedger()
    entry = ledger.add(_entry())
    note = ledger.end_note()
    assert note.startswith(END_TITLE) and "unverified" in note
    assert ledger.end_note() == ""
    closed = EvidenceLedger()
    done = closed.add(_entry())
    done.status = CONFIRMED
    assert closed.end_note() == ""
    assert entry.to_dict()["status"] == UNCERTAIN


def test_cache_keeps_checked_facts_for_the_same_version_and_environment(tmp_path):
    path = tmp_path / "facts.json"
    cache = FactCache(path)
    entry = _entry()
    entry.status, entry.check = CONFIRMED, Check("test", "pytest", True, 1)
    cache.remember(entry, "fp1")
    cache.remember(_entry("pandas.read_parquet"), "fp1")          # uncertain: never cached
    cache.save()
    again = FactCache(path)
    facts = again.lookup("python", "pandas", "2.2.1", "fp1")
    assert list(facts) == ["pandas.DataFrame.map"]
    rebuilt = cached_entry(facts["pandas.DataFrame.map"], "pandas", "python", "pandas.DataFrame.map", "2.2.1", "installed")
    assert rebuilt.cached and rebuilt.status == CONFIRMED and rebuilt.check.command == "pytest"


def test_cache_is_invalidated_by_another_version_or_environment(tmp_path):
    path = tmp_path / "facts.json"
    cache = FactCache(path)
    entry = _entry()
    entry.status, entry.check = CONFIRMED, Check("test", "pytest", True, 1)
    cache.remember(entry, "fp1")
    cache.save()
    assert FactCache(path).lookup("python", "pandas", "2.3.0", "fp1") == {}
    stale = FactCache(path)
    assert stale.lookup("python", "pandas", "2.2.1", "fp2") == {}
    stale.save()
    assert json.loads(path.read_text())["packages"] == {}


def test_cache_ignores_a_corrupt_file(tmp_path):
    path = tmp_path / "facts.json"
    path.write_text("{not json")
    assert FactCache(path).lookup("python", "pandas", "2.2.1", "fp") == {}
    assert FactCache(None).lookup("python", "pandas", "2.2.1", "fp") == {}
