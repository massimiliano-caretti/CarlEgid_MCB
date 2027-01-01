"""The trial of the built-in skills offline (scripts/bench/skill_set_trial.py: no model, no engine): its order, its
evidence, its grading and its rule."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "trials")]

import skill_set_trial as trial  # noqa: E402


def results(gains, loaded=True):
    found = {}
    for index, gain in enumerate(gains):
        name = f"skill-{index:02}"
        found[f"off/{name}"] = {"score": 0.5, "seconds": 60, "loaded": []}
        found[f"on/{name}"] = {"score": 0.5 + gain, "seconds": 70, "loaded": [name] if loaded else []}
    return found


def test_every_skill_on_trial_has_a_case_and_the_order_pairs_them():
    found = trial.cases()
    assert len(found) == 41 and trial.CODING < set(found) and len(trial.CODING) == 18
    parts = trial.segments(list(found))
    assert [arm for arm, _ in parts] == ["off", "on", "off", "on"]
    for arm in ("off", "on"):
        assert sorted(name for side, names in parts if side == arm for name in names) == sorted(found)
    assert trial.cap_of(found["3d-scene"]) == trial.LONG_CAP_S and trial.cap_of(found["daily-brief"]) == 300


def test_the_rule_proposes_only_a_real_gain():
    good = trial.decide(results([0.3] * 20 + [0.0] * 8 + [-0.2] * 2), 30)
    assert good["verdict"] == "propose" and good["better"] == 20 and good["worse"] == 2
    assert good["keep_off"] == ["skill-28", "skill-29"] and len(good["propose_on"]) == 28
    assert trial.decide(results([0.02] * 30), 30)["verdict"] == "keep_off"                      # too small
    assert trial.decide(results([0.5, -0.4] * 15), 30)["verdict"] == "keep_off"                 # not above chance
    assert trial.decide(results([0.3] * 23), 30)["verdict"] == "not_measured"                   # too few pairs
    assert trial.decide(results([0.3] * 30, loaded=False), 30)["verdict"] == "not_measured"     # it measured nothing
    assert trial.decide({}, 30)["verdict"] == "not_measured"


def test_an_unpaired_run_is_not_counted():
    found = results([0.3] * 25)
    del found["off/skill-00"]
    assert trial.decide(found, 30)["pairs"] == 24


def test_the_loaded_skill_is_read_from_the_traces_a_turn_really_writes(tmp_path):
    from engine.agents.runs.turn_trace import TurnTrace

    trace = TurnTrace(tmp_path / "data" / "traces", "c1", mode="always")
    trace.event("prepare_timings", "1 s", problem=False)
    trace.event("skill_loaded", "the procedure of a skill is in the prompt", problem=False, skill="clean-table")
    path = trace.flush()
    with path.open("a", encoding="utf-8") as handle:
        handle.write('broken "skill_loaded"\n')
    assert trial.loaded_skills(tmp_path, "c1") == ["clean-table"] and trial.loaded_skills(tmp_path, "c2") == []


def test_what_the_chat_delivered_joins_the_files_and_changed_inputs_are_work(tmp_path):
    case = trial.cases()["clean-table"]
    outputs = tmp_path / "out"
    outputs.mkdir()
    name = case["files"][0]
    (outputs / name).write_bytes((Path(case["folder"]) / "files" / name).read_bytes())
    assert trial.unchanged(case, outputs) == [name]
    (outputs / name).write_text("changed")
    assert trial.unchanged(case, outputs) == []
    made = tmp_path / "data" / "u" / "media" / "files" / "clip.mp4"
    made.parent.mkdir(parents=True)
    made.write_bytes(b"x")
    assert trial.deliver(trial.media_files(tmp_path / "data"), outputs) == ["clip.mp4"]
    assert (outputs / "delivered_in_chat" / "clip.mp4").is_file()


@pytest.mark.parametrize("verdict, scored", [({"results": [{"index": 1, "passed": True, "evidence": "ok"}]}, True),
                                             ({"results": []}, False)])
def test_the_grading_is_kept_only_with_a_verdict(tmp_path, verdict, scored):
    case = {"prompt": "do it", "folder": "", "files": [], "graders": [{"type": "llm", "statement": "Done."}]}
    found = {f"{arm}/one": {"answer": "done", "inputs": []} for arm in ("off", "on")}
    seen = []

    async def ask(model, messages, schema):
        seen.append(messages[-1]["content"])
        return verdict
    trial.grade_all(SimpleNamespace(out=tmp_path, model="m"), {"one": case}, found, lambda: None, ask,
                    log=lambda _: None)
    assert ["score" in row for row in found.values()] == [scored, scored]
    assert len(seen) == 2 and seen[0] == seen[1]                   # nothing in it says which arm it is


def test_without_run_it_only_prints_the_plan(capsys, tmp_path):
    for group, count in (("all", 41), ("coding", 18), ("other", 23)):
        assert trial.main(["--out", str(tmp_path / "none"), "--group", group]) == 0
        assert f"{count} cases x 2 arms" in capsys.readouterr().out and not (tmp_path / "none").exists()


def test_no_vector_is_missing_when_the_shipped_choice_judges_every_skill(tmp_path):
    assert trial.vectors_missing(tmp_path / "skill_vectors.npz", "bge-m3") == 0


def test_missing_vectors_are_looked_up_as_the_engine_does_not_counted(tmp_path, monkeypatch):
    import numpy as np
    from engine.memory import skill_choice
    monkeypatch.setattr(skill_choice, "for_model", lambda model: None)      # an embedding model it was not made for
    from engine.agents.tool_choice import embedding_cache
    from engine.memory import skill_examples
    from engine.memory.agent_skills import parse_skill_file
    from engine.memory.builtin_skills import FOLDER

    file = tmp_path / "skill_vectors.npz"
    total = trial.vectors_missing(file, "bge-m3")
    skills = [parse_skill_file(path.read_text(encoding="utf-8")) for path in FOLDER.glob("*/SKILL.md")]
    texts = [*skill_examples.ordinary_requests(),
             *(text for skill in skills if skill.examples for text in skill_examples.ExampleVectors._texts(skill))]
    key = skill_examples.ExampleVectors._key
    embedding_cache.save(file, {key("bge-m3:latest", text): np.zeros(2, dtype=np.float32) for text in texts})
    assert total == len(set(texts)) and trial.vectors_missing(file, "bge-m3") == 0     # one model, two names
    assert trial.vectors_missing(file, "another-model") == total                       # as many vectors, none usable


def test_the_embedding_model_is_the_one_of_the_copy(tmp_path):
    (tmp_path / "settings.yaml").write_text("memory:\n  embedding_model: other-embed\n", encoding="utf-8")
    assert trial.embedding_model_of(tmp_path) == "other-embed"
    (tmp_path / "settings.yaml").write_text("{}\n", encoding="utf-8")
    assert trial.embedding_model_of(tmp_path) == "bge-m3"


def test_a_run_whose_skills_never_load_stops_early():
    rows = {f"on/{index}": {"arm": "on", "loaded": []} for index in range(trial.NONE_LOADED_STOP - 1)}
    rows["off/x"] = {"arm": "off", "loaded": []}
    assert not trial.none_loads(rows)
    rows["on/last"] = {"arm": "on", "loaded": []}
    assert trial.none_loads(rows)
    rows["on/last"]["loaded"] = ["clean-table"]
    assert not trial.none_loads(rows)
