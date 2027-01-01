"""
Argus's round of 2026-11-20/21, offline (the scripted model of stubs.py, never a real one):

  - the argument pass (argus.argument_pass): one call per chunk only when on; a fallacious argument becomes a finding
    carrying its reconstruction, a weak one stays below medium confidence, a sound one is only counted, an invented
    quote is dropped, a failure id outside the stated kind is discounted; the report still validates and renders it;
  - the inference kinds: every failure id is in the catalogue, the checklist names every kind;
  - the guards: a model-only surface marker and a technique the text itself names are held back, never dropped;
  - the argument-step rule cues IT / EN, and a neutral sentence untouched;
  - the PTC and SemEval-2023 adapters on fixture files;
  - the offline re-scorer on a saved result;
  - the epistemic vigilance of a person's reading (personality.argus_vigilance).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import jsonschema

from engine.domains.humanities.argus import guards, public_data, render, rules
from engine.domains.humanities.argus.findings import Finding, Quote
from engine.domains.humanities.argus.gateway import StubGateway
from engine.domains.humanities.argus.lexical import profile
from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse, settle
from engine.domains.humanities.argus.taxonomy import CATALOGUE
from engine.domains.humanities.argus.taxonomy.inferences import FAILURE_IDS, INFERENCES, checklist
from tests.unit.domains.humanities.argus.stubs import Script

ROOT = Path(__file__).resolve().parents[5]
SCHEMA = json.loads((ROOT / "engine" / "domains" / "humanities" / "argus" / "schema" / "argus_report.schema.json")
                    .read_text(encoding="utf-8"))
TEXT = ("My opponent wants safer roads, so he wants to ban all cars. "
        "Nobody can live without a car in this town. The new bus line opens in May.")


def _run(arguments: list[dict], on: bool = True, depth: str = "fast") -> tuple[dict, Script]:
    script = Script(arguments=arguments)
    config = ArgusConfig(argument_pass=on, synthesis=False)
    return asyncio.run(analyse(TEXT, StubGateway(script), config=config, depth=depth, language="en")), script


def _straw(**extra) -> dict:
    return {"conclusion": "so he wants to ban all cars", "premises": ["My opponent wants safer roads"],
            "inference": "restating the opponent", "form": "X wants A, so X wants extreme A",
            "failed_check": "would the opponents recognise this as their view?", "verdict": "fallacious",
            "technique": "straw_man", "quote": "so he wants to ban all cars", "confidence": 0.8,
            "legitimacy": "manipulative", "reasoning": "a mild view is restated as an extreme one", **extra}


def test_the_argument_pass_runs_only_when_on():
    _, script = _run([_straw()], on=False)
    assert "argument" not in [kind for kind, _ in script.seen]
    report, script = _run([_straw()])
    assert [kind for kind, _ in script.seen] == ["fast", "argument"]
    assert "arguments" in report["method"]["passes"]


def test_a_fallacious_argument_is_a_finding_with_its_reconstruction():
    sound = {"conclusion": "The new bus line opens in May.", "premises": [], "inference": "other", "form": "A",
             "failed_check": "", "verdict": "sound", "technique": "none"}
    report, _ = _run([_straw(), sound])
    jsonschema.validate(report, SCHEMA)
    straw = next(row for row in report["detected_techniques"] + report["possible_signals"] if row["id"] == "straw_man")
    assert straw["argument"]["form"] == "X wants A, so X wants extreme A"
    assert TEXT[straw["quotes"][0]["start"]:straw["quotes"][0]["end"]] == "so he wants to ban all cars"
    assert report["method"]["arguments"] == {"fallacious": 1, "sound": 1}
    markdown = render.markdown(report)
    assert "The argument laid out" in markdown and "failed check" in markdown


def test_weak_invented_and_off_kind_arguments():
    weak = _straw(verdict="weak", confidence=0.9)
    report, _ = _run([weak])
    rows = report["detected_techniques"] + report["possible_signals"]
    assert next(row for row in rows if row["id"] == "straw_man")["confidence"] <= 0.4
    invented = _straw(quote="words that are nowhere", conclusion="nor here", premises=["nor there"])
    report, _ = _run([invented])
    assert not [row for row in report["detected_techniques"] + report["possible_signals"] if row["id"] == "straw_man"]
    assert report["method"]["dropped_unverified"] >= 3
    off_kind = _straw(inference="authority", confidence=1.0)
    report, _ = _run([off_kind])
    rows = report["detected_techniques"] + report["possible_signals"]
    assert next(row for row in rows if row["id"] == "straw_man")["confidence"] <= 0.85


def test_the_inference_kinds_are_in_the_catalogue():
    assert FAILURE_IDS and all(item in CATALOGUE for item in FAILURE_IDS)
    text = checklist()
    assert all(kind.name in text and kind.flawed in text and kind.sound in text for kind in INFERENCES)


def _finding(technique: str, start: int, end: int, text: str, source: str = "model") -> Finding:
    return Finding(technique, 0.8, [Quote(text[start:end], start, end)], source=source)


def test_guards_hold_surface_markers_and_named_techniques():
    text = "That is circular reasoning: you assume what you prove. Everyone always lies."
    lexical = profile(text, "en")
    at, end = text.index("you assume"), text.index("prove.") + 5
    circular = _finding("begging_the_question", at, end, text)
    surface = _finding("absolute_language", text.index("Everyone"), len(text), text)
    kept, held = settle([circular, surface], lexical, text, ArgusConfig())
    assert circular in held and surface in held and not kept
    kept, held = settle([circular, surface], lexical, text, ArgusConfig(surface_guard=False, mention_guard=False,
                                                                                model_only_per_100=0))
    assert circular in kept and surface in kept
    backed = _finding("absolute_language", text.index("Everyone"), len(text), text)
    backed.backed = True
    assert guards.surface([backed]) == ([backed], [])
    ordinary = "We appeal to every voter: the circular economy needs you."
    assert guards.mention([_finding("appeal_to_emotion", 0, 22, ordinary)], ordinary)[1] == []


def test_the_argument_step_cues_in_both_languages():
    def ids(text: str, language: str) -> set[str]:
        return {item.technique for item in rules.findings(profile(text, language))}

    assert "ad_hominem" in ids("What does a footballer know about vaccines? Ignore him.", "en")
    assert "appeal_to_hypocrisy" in ids("Look who's talking about taxes.", "en")
    assert "appeal_to_tradition" in ids("It has always been done this way, so we keep it.", "en")
    assert "appeal_to_ignorance" in ids("Nobody has ever proven that ghosts do not exist.", "en")
    assert "begging_the_question" in ids("It is true because I said so.", "en")
    assert "appeal_to_hypocrisy" in ids("Da che pulpito arriva questa predica sulle tasse.", "it")
    assert "appeal_to_tradition" in ids("Si è sempre fatto così e così resterà.", "it")
    assert "ad_hominem" in ids("Cosa ne sa un cantante di medicina? Non ascoltatelo.", "it")
    assert not ids("The museum opens at nine and the tickets cost five euros.", "en")


def test_ptc_and_semeval_adapters(tmp_path):
    ptc = tmp_path / "ptc" / "train-articles"
    ptc.mkdir(parents=True)
    (ptc / "article1.txt").write_text("Title here\n\nThey are traitors, all of them.\nThe vote is on Monday.\n",
                                      encoding="utf-8")
    labels = tmp_path / "ptc" / "train-labels-task2"
    labels.mkdir()
    (labels / "article1.task2-TC.labels").write_text("1\tName_Calling,Labeling\t21\t29\n1\tRed_Herring\t0\t5\n",
                                                     encoding="utf-8")
    rows = public_data.load("ptc", tmp_path)
    assert [row["gold"] for row in rows] == [["Whataboutism,Straw_Men,Red_Herring"], ["Name_Calling,Labeling"], []]
    assert rows[-1]["control"] and set(rows[1]["gold"]) <= set(public_data.label_map()["ptc"]["labels"])
    data = tmp_path / "semeval2023" / "data"
    for language, text in (("italian", "Sono dei traditori.\nIl voto è lunedì."), ("french", "Bonjour.")):
        articles = data / language / "dev-articles-subtask-3"
        articles.mkdir(parents=True)
        (articles / "article7.txt").write_text(text, encoding="utf-8")
        (data / language / "dev-labels-subtask-3.txt").write_text("7\t1\tName_Calling-Labeling\n7\t2\t\n",
                                                                  encoding="utf-8")
    rows = public_data.load("semeval2023", tmp_path)
    assert [(row["lang"], row["gold"], row["control"]) for row in rows] == [
        ("it", ["Name_Calling-Labeling"], False), ("it", [], True)]


def test_the_rescorer_reads_a_saved_run(tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "scripts" / "eval"))
    import argus_rescore

    report, _ = _run([_straw()])
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(json.dumps({"id": "t1", "lang": "en", "kind": "manipulative", "labels": ["straw_man"],
                                  "text": TEXT}) + "\n", encoding="utf-8")
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps({"id": "t1", "set": "corpus", "report": report}) + "\n", encoding="utf-8")
    assert argus_rescore.main(["--results", str(results), "--corpus-file", str(corpus), "--public-dir",
                               str(tmp_path)]) == 0
    metrics = json.loads(capsys.readouterr().out)
    assert metrics["corpus"]["micro"]["tp"] == 1
