"""
bio_ephys and bio_identify_species beyond "not installed" (agent review I181: "bio_ephys / bio_identify untested").
The helper's operations (engine/sandbox/helpers/biology_engine.py) run here in-process against stand-ins of pyabf,
pynwb, birdnetlib and BioCLIP (none is installed in the test environments): the numbers they report are the ones
computed from the recording, the options reach the library, a CSV is a new file, no subject identifier leaks, a
missing model is named. The tools: which recordings they accept, which library they ask for, the arguments they pass
on and the "hypotheses" wording of an identification.
"""

from __future__ import annotations

import csv
import importlib.util
import sys
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from tests.unit.domains.science.biology.test_biology_agent import _context, _run

HELPER = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "biology_engine.py"


@pytest.fixture()
def helper():
    spec = importlib.util.spec_from_file_location("biology_engine_under_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install(monkeypatch, name: str, **attributes) -> ModuleType:
    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


# --------------------------------------------------------------------------- #
# The helper
# --------------------------------------------------------------------------- #

def test_ephys_abf_reports_each_sweep_from_the_samples(helper, monkeypatch, tmp_path):
    pytest.importorskip("numpy")
    sweeps = [[-70.0, -65.0, 20.0, -70.0], [-71.0, -69.0, -68.0, -72.0]]

    class ABF:
        abfVersionString, protocol, channelCount, dataRate, sweepLengthSec = "2.6.0.0", "IV step", 1, 20000, 0.0002
        adcUnits, adcNames, sweepLabelX, sweepLabelY = ["mV"], ["IN 0"], "time (s)", "Vm (mV)"
        sweepCount = len(sweeps)

        def __init__(self, path):
            self.path, self.sweepX, self.sweepY = path, [0.0, 5e-5, 1e-4, 1.5e-4], []

        def setSweep(self, number):
            self.sweepY = sweeps[number]

    _install(monkeypatch, "pyabf", ABF=ABF)
    monkeypatch.setitem(sys.modules, "matplotlib", None)              # no figure: the numbers still come
    answer = helper.ephys(str(tmp_path / "cell.abf"), {}, str(tmp_path / "out"))
    result = answer["result"]
    assert answer["method"] == "pyabf" and answer["files"] == []
    assert (result["format"], result["protocol"], result["sweeps"], result["sample_rate_hz"]) == \
        ("ABF 2.6.0.0", "IV step", 2, 20000)
    assert result["per_sweep"][0] == {"sweep": 0, "min": -70.0, "max": 20.0, "mean": pytest.approx(-46.25)}
    assert result["per_sweep"][1] == {"sweep": 1, "min": -72.0, "max": -68.0, "mean": pytest.approx(-70.0)}


def test_ephys_nwb_never_reports_the_subject_identity(helper, monkeypatch, tmp_path):
    class Module:
        data_interfaces = {"spikes": object(), "lfp": object()}

    nwb = SimpleNamespace(acquisition={"trace": SimpleNamespace()}, processing={"ecephys": Module()},
                          session_description="slice recording", session_start_time="2026-03-01T10:00:00+01:00",
                          devices={"amp2": 0, "amp1": 0}, electrodes=[1, 2, 3], units=None,
                          subject=SimpleNamespace(species="Mus musculus", subject_id="mouse-0042",
                                                  date_of_birth="2025-12-01"))

    class NWBHDF5IO:
        def __init__(self, path, mode, load_namespaces):
            assert mode == "r" and load_namespaces

        def __enter__(self):
            return SimpleNamespace(read=lambda: nwb)

        def __exit__(self, *exc):
            return False

    _install(monkeypatch, "pynwb", NWBHDF5IO=NWBHDF5IO)
    answer = helper.ephys(str(tmp_path / "session.NWB"), {}, str(tmp_path / "out"))
    result = answer["result"]
    assert answer["method"] == "pynwb" and result["electrodes"] == 3 and result["units"] == 0
    assert result["processing"] == {"ecephys": ["lfp", "spikes"]} and result["devices"] == ["amp1", "amp2"]
    assert result["subject_species"] == "Mus musculus" and "mouse-0042" not in str(answer)
    assert any("subject identifiers are not reported" in note for note in answer["notes"])
    with pytest.raises(ValueError, match=".abf and .nwb"):
        helper.ephys(str(tmp_path / "trace.csv"), {}, str(tmp_path / "out"))


def test_ephys_names_the_missing_library(helper, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "pyabf", None)
    monkeypatch.setitem(sys.modules, "pynwb", None)
    for name, key in (("x.abf", "pyabf"), ("x.nwb", "pynwb")):
        with pytest.raises(helper.Missing) as missing:
            helper.ephys(str(tmp_path / name), {}, str(tmp_path / "out"))
        assert missing.value.args[0] == key


def test_birdsong_passes_place_date_threshold_and_writes_a_new_csv(helper, monkeypatch, tmp_path):
    seen = {}

    class Analyzer:
        pass

    class Recording:
        def __init__(self, analyzer, path, **options):
            seen.update(options, path=path, analyzer=type(analyzer).__name__)
            self.detections = []

        def analyze(self):
            self.detections = [{"common_name": "European Robin", "scientific_name": "Erithacus rubecula",
                                "start_time": 0.0, "end_time": 3.0, "confidence": 0.91234},
                               {"common_name": "Eurasian Wren", "scientific_name": "Troglodytes troglodytes",
                                "start_time": 3.0, "end_time": 6.0, "confidence": 0.40001}]

    _install(monkeypatch, "birdnetlib", Recording=Recording)
    _install(monkeypatch, "birdnetlib.analyzer", Analyzer=Analyzer)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / "dawn_birdnet.csv").write_text("the user's own file\n", encoding="utf-8")
    answer = helper.birdsong(str(tmp_path / "dawn.wav"), {"min_confidence": 0.4, "lat": "44.49", "lon": 11.34,
                                                          "date": "2026-05-04T05:30"}, str(outputs))
    assert seen == {"min_conf": 0.4, "lat": 44.49, "lon": 11.34, "date": date(2026, 5, 4),
                    "path": str(tmp_path / "dawn.wav"), "analyzer": "Analyzer"}
    assert answer["result"]["count"] == 2 and answer["result"]["detections"][0]["confidence"] == 0.912
    table = Path(answer["files"][0])
    assert table.name == "dawn_birdnet_2.csv"                               # never over the existing file
    assert (outputs / "dawn_birdnet.csv").read_text(encoding="utf-8") == "the user's own file\n"
    rows = list(csv.DictReader(table.open(encoding="utf-8")))
    assert [row["scientific_name"] for row in rows] == ["Erithacus rubecula", "Troglodytes troglodytes"]
    seen.clear()
    helper.birdsong(str(tmp_path / "dawn.wav"), {"lat": "", "lon": None}, str(outputs))
    assert seen["min_conf"] == 0.25 and "lat" not in seen and "lon" not in seen and "date" not in seen


def test_photo_identification_rank_top_and_missing_model(helper, monkeypatch, tmp_path):
    asked = []

    class Rank:
        SPECIES, GENUS, FAMILY = "species", "genus", "family"

    class TreeOfLifeClassifier:
        def predict(self, path, rank, k):
            asked.append((Path(path).name, rank, k))
            return [{"species": "Bombus terrestris", "score": 0.83}]

    _install(monkeypatch, "bioclip", Rank=Rank, TreeOfLifeClassifier=TreeOfLifeClassifier)
    answer = helper.identify_photo(str(tmp_path / "bee.jpg"), {"rank": "genus", "top": 3}, str(tmp_path))
    assert asked == [("bee.jpg", "genus", 3)] and answer["result"]["predictions"][0]["score"] == 0.83
    helper.identify_photo(str(tmp_path / "bee.jpg"), {"rank": "kingdom-ish"}, str(tmp_path))
    assert asked[-1] == ("bee.jpg", "species", 5)                            # an unknown rank: species, top 5

    class NoModel:
        def __init__(self):
            raise OSError("model weights not found in the cache")

    _install(monkeypatch, "bioclip", Rank=Rank, TreeOfLifeClassifier=NoModel)
    with pytest.raises(helper.Missing) as missing:
        helper.identify_photo(str(tmp_path / "bee.jpg"), {}, str(tmp_path))
    assert missing.value.args[0] == "bioclip_model" and "not on this computer" in missing.value.args[1]


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def _fake_helper(monkeypatch, answer):
    from engine.domains.science.biology import tools

    calls = []

    async def fake(context, operation, path, args):
        calls.append((operation, Path(path).name, args))
        return answer

    monkeypatch.setattr(tools.common, "run_helper", fake)
    return calls


def test_ephys_tool_accepts_abf_and_nwb_and_asks_for_the_right_library(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    context, _ = _context(services)
    calls = _fake_helper(monkeypatch, {"ok": True, "result": {"sweeps": 3}, "method": "pynwb", "files": []})
    trace = tmp_path / "trace.csv"
    trace.write_text("t,v\n", encoding="utf-8")
    refused = _run("bio_ephys", {"path": str(trace)}, context)
    assert not refused.ok and "reads .abf and .nwb" in refused.output and calls == []
    session = tmp_path / "session.nwb"
    session.write_bytes(b"\x89HDF")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(n for n in names
                                                                                       if n != "pynwb"))
    missing = _run("bio_ephys", {"path": str(session)}, context)
    assert not missing.ok and "pynwb" in missing.output and calls == []
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(names))
    dependencies.clear_cache()
    done = _run("bio_ephys", {"path": str(session)}, context)
    assert done.ok and calls == [("ephys", "session.nwb", {})]
    assert "Recording of session.nwb (pynwb):" in done.output and "- sweeps: 3" in done.output


def test_identify_tool_passes_its_options_and_calls_results_hypotheses(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(names))
    context, _ = _context(services)
    calls = _fake_helper(monkeypatch, {"ok": True, "result": {"count": 1}, "method": "BirdNET (birdnetlib, local model)",
                                       "files": []})
    song = tmp_path / "dawn.wav"
    song.write_bytes(b"RIFF")
    heard = _run("bio_identify_species", {"path": str(song), "kind": "birdsong", "lat": 44.5, "lon": 11.3,
                                          "min_confidence": 0.5}, context)
    assert heard.ok and calls[-1] == ("birdsong", "dawn.wav", {"lat": 44.5, "lon": 11.3, "min_confidence": 0.5})
    assert "Bird-song detections of dawn.wav" in heard.output and "HYPOTHESES" in heard.output
    photo = tmp_path / "bee.jpg"
    photo.write_bytes(b"\xff\xd8")
    seen = _run("bio_identify_species", {"path": str(photo), "kind": "photo", "rank": "genus"}, context)
    assert seen.ok and calls[-1] == ("identify_photo", "bee.jpg", {"rank": "genus"})
    assert "Photo identification of bee.jpg" in seen.output and "an expert" in seen.output
    _fake_helper(monkeypatch, {"ok": False, "missing": "bioclip_model", "error": "the BioCLIP model is not here"})
    failed = _run("bio_identify_species", {"path": str(photo), "kind": "photo"}, context)
    assert not failed.ok and "BioCLIP model is not here" in failed.output and "HYPOTHESES" not in failed.output
