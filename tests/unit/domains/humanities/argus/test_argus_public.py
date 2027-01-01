"""
Argus's public-benchmark adapters and the night run, offline (small fixture files written by the test, the scripted
model of stubs.py; never the downloaded data, never a real model):

  - the label map: every mapped id exists in the catalogue, every unmapped label has its reason;
  - the loaders of LOGIC, LogicClimate and MAFALDA (no-fallacy texts as controls), the stratified seeded sample;
  - the scorer: hits, false alarms on controls (a rule signal alone is judged by the score);
  - the night run: resumable, honours its cap, unloads the model, writes its metrics and its short summary.
"""

from __future__ import annotations

import asyncio
import csv
import json
import sys
from pathlib import Path

import pytest

from engine.domains.humanities.argus import public_data
from engine.domains.humanities.argus.taxonomy import CATALOGUE
from tests.unit.domains.humanities.argus.stubs import FakeOllama, Script

ROOT = Path(__file__).resolve().parents[5]


def _fixture(folder: Path) -> Path:
    (folder / "logic").mkdir(parents=True)
    (folder / "mafalda").mkdir()
    with (folder / "logic" / "edu_test.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["", "source_article", "updated_label"])
        writer.writeheader()
        for i, (text, label) in enumerate([("Everyone buys it, so it must be good.", "ad populum"),
                                           ("He is a liar, so his plan is wrong.", "ad hominem"),
                                           ("It rained after the vote, so the vote caused it.", "false causality"),
                                           ("Some deliberately misleading claim here.", "intentional")]):
            writer.writerow({"": i, "source_article": text, "updated_label": label})
    with (folder / "logic" / "climate_test.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["", "original_url", "source_article", "logical_fallacies"])
        writer.writeheader()
        writer.writerow({"": 0, "original_url": "u", "source_article": "Scientists said the Earth was cooling.",
                         "logical_fallacies": "fallacy of credibility"})
    rows = [{"text": "Experts say it, so it is true and you must accept it now.", "labels": [[0, 10, "appeal to (false) authority"]]},
            {"text": "The library opens at nine and closes at six on weekdays.", "labels": []},
            {"text": "If we allow this, soon everything will collapse.", "labels": [[0, 20, "slippery slope"]]}]
    (folder / "mafalda" / "gold_standard_dataset.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return folder


def test_label_map_is_valid():
    data = public_data.label_map()
    for name in ("logic", "logic_climate", "mafalda", "semeval2023", "ptc"):
        entry = data[name]
        for label, ids in entry["labels"].items():
            assert all(technique in CATALOGUE for technique in ids), (name, label)
            if not ids:
                assert label in entry["unmapped"], (name, label)
    assert data["mafalda"]["controls"] == ["nothing"]


def test_loaders_and_sample(tmp_path):
    folder = _fixture(tmp_path / "public")
    logic = public_data.load("logic", folder)
    assert [row["gold"] for row in logic][:2] == [["ad populum"], ["ad hominem"]]
    assert public_data.load("logic_climate", folder)[0]["gold"] == ["fallacy of credibility"]
    mafalda = public_data.load("mafalda", folder)
    assert [row["control"] for row in mafalda] == [False, True, False]
    coverage = public_data.coverage("logic", logic)
    assert coverage["unmapped"] == ["intentional"] and coverage["mapped_labels"] == 3
    first, again = public_data.sample(logic, 2, 3), public_data.sample(logic, 2, 3)
    assert [r["id"] for r in first] == [r["id"] for r in again]
    with pytest.raises(ValueError):
        public_data.load("nope", folder)


def test_score_hits_and_false_alarms():
    def report(ids, score=0, source="model"):
        return {"overall_manipulation_score": score,
                "detected_techniques": [{"id": i, "confidence": 0.7, "source": source} for i in ids]}

    results = [({"gold": ["ad populum"], "control": False}, report(["appeal_to_popularity"])),
               ({"gold": ["ad hominem"], "control": False}, report(["straw_man"])),
               ({"gold": [], "control": True}, report(["loaded_language"], 10, "lexical")),
               ({"gold": [], "control": True}, report(["ad_hominem"], 5))]
    scored = public_data.score(results, "logic")
    assert scored["per_label"]["ad populum"]["tp"] == 1 and scored["per_label"]["ad hominem"]["fn"] == 1
    assert scored["controls"] == {"texts": 2, "false_alarms": 1, "false_alarm_rate": 0.5}
    assert scored["hit_rate"] == 0.5


def test_night_run_is_resumable_capped_and_unloads(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts" / "eval"))
    import argus_night
    from engine.llm.backends import ollama_client

    unloaded = []

    class Client(FakeOllama):
        def __init__(self, url):
            super().__init__(Script())

        async def unload_model(self, model):
            unloaded.append(model)

        async def aclose(self):
            return None

    monkeypatch.setattr(ollama_client, "OllamaClient", Client)
    monkeypatch.setattr(argus_night, "carlegid_idle", lambda: True)
    rows = [json.loads(line) for line in argus_night.CORPUS.read_text(encoding="utf-8").splitlines()[:3]]
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    monkeypatch.setattr(argus_night, "CORPUS", corpus)
    folder = _fixture(tmp_path / "public")
    out, summary = tmp_path / "out", tmp_path / "summary"
    argv = ["--model", "m", "--public", "mafalda,logic", "--public-dir", str(folder), "--sample", "0",
            "--out-dir", str(out), "--summary-dir", str(summary), "--hours", "0.5"]
    assert argus_night.main(argv) == 0
    done = [json.loads(line) for line in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(done) == 3 + 3 + 4 and unloaded == ["m"]
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    assert {"corpus", "mafalda", "logic"} <= set(metrics["metrics"]) and metrics["stopped"] == "queue finished"
    assert next(summary.glob("argus-night-*.json"))
    assert argus_night.main(argv) == 0                                 # resumed: nothing left to run
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["texts_this_run"] == 0
    tight = argv[:-2] + ["--hours", "0.05"]
    (out / "results.jsonl").unlink()
    monkeypatch.setattr(argus_night, "estimate_s", lambda words, synthesis, chunk_words=450, arguments=False: 200.0)
    assert argus_night.main(tight) == 0
    assert json.loads((out / "metrics.json").read_text(encoding="utf-8"))["stopped"] == "hard cap reached"
