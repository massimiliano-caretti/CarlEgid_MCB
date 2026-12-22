"""
RSN-DATA, the learning data set (engine/agents/reasoning/learning_data.py, scripts/eval/reasoning_data.py): rows only
from lab and pilot runs of the real model, the signed effect of each hint against its silent pair, the privacy
scrubber on every string, a versioned manifest, and THE GUARD: the build fails when an unseen lab task or a held-out
reasoning problem enters the rows, whatever field carries it.
"""

from __future__ import annotations

import json

import pytest

from engine.agents.lab.lab_files import LabFiles
from engine.agents.reasoning import learning_data as data
from engine.agents.reasoning.experience import sources
from tests.support.script_folders import add_script_folders

DEV = "task-micro-m01_clamp_order"
UNSEEN = "task-pairs-p02_money_cents_1"
HELD_OUT = "rb-sa-10"
FEATURES = {"feature_version": 1, "objective=min": 1, "constraint=capacity": 1, "property=batchable": 1}


def run(case_id: str = DEV, seed: int = 42, hint: str = "", verified: bool = True, **changes) -> dict:
    exposure = {"structure_status": "valid", "features": FEATURES, "admissible": ["bin_packing@1"],
                "experience_scores": {"exp-abc@1": 0.8}, "library_version": "18 cards x", "slot_rule": "method>experience",
                "hint_sent": bool(hint), "hint_source": hint, "hint_tokens": 64 if hint else 0,
                "chosen": {"method": "bin_packing@1", "experience": "exp-abc@1"}.get(hint, "")}
    record = {"format": 1, "source": "lab", "case_id": case_id, "set": "development", "seed": seed,
              "arm": f"reasoning.method_hints={'true' if hint else 'false'}", "model": "qwen3.5:9b", "live": True,
              "verified": verified, "workflow": "", "seconds": 50.0, "tokens": 8000, "exposure": exposure,
              "steps": ["edit records.py (replace_symbol fetch)"]}
    record.update(changes)
    return record


def test_rows_carry_features_hint_outcome_cost_and_the_signed_effect():
    records = [run(seed=42, verified=False), run(seed=42, hint="method", verified=True),       # better: +1
               run(seed=43, verified=True), run(seed=43, hint="experience", verified=False),   # worse: -1
               run(seed=44), run(seed=44, hint="method"),                                     # the same: 0
               run(seed=45, hint="method")]                                                   # no silent pair
    rows, manifest = data.build(records)
    effects = {(r["seed"], r["hint"]["kind"]): r["effect"] for r in rows}
    assert effects == {(42, "silence"): None, (42, "method"): 1, (43, "silence"): None, (43, "experience"): -1,
                       (44, "silence"): None, (44, "method"): 0, (45, "method"): None}
    row = next(r for r in rows if r["seed"] == 42 and r["hint"]["kind"] == "method")
    assert row["hint"] == {"kind": "method", "id": "bin_packing@1", "library_version": "18 cards x",
                           "memory_version": "", "slot_rule": "method>experience"}
    assert row["features"] == FEATURES and row["feature_version"] == 1 and "steps" not in row
    assert row["alternatives"] == {"methods": ["bin_packing@1"], "experiences": ["exp-abc@1"]}
    assert row["cost"] == {"seconds": 50.0, "tokens": 8000, "hint_tokens": 64} and row["data_version"] == 1
    assert manifest["rows"] == 7 and manifest["informative"] == 2 and manifest["data_version"] == 1
    assert manifest["hint_kinds"] == {"method": 3, "experience": 1, "assistant": 0, "silence": 3}


def test_a_pilot_record_keeps_its_family_and_repository_for_the_rankers_split():
    """RSN-M2: the pilot's records carry the problem's family and repository; a lab record has neither (unchanged)."""
    rows, _ = data.build([run(source="pilot", family="search", repository="task-rsn-x", arm="D", hint="method"),
                          run(seed=43)])
    pilot = next(r for r in rows if r["source"] == "pilot")
    assert pilot["family"] == "search" and pilot["repository"] == "task-rsn-x"
    assert "family" not in next(r for r in rows if r["source"] == "lab")


def test_only_lab_and_pilot_runs_of_the_real_model_on_seen_tasks():
    records = [run(), run(source="chat", seed=1), run(live=False, seed=2), run(model="lab-scripted", seed=3),
               run(case_id=UNSEEN, set="unseen"), run(case_id=HELD_OUT), run(source="pilot", seed=4)]
    rows, _ = data.build(records)
    assert sorted((r["source"], r["seed"]) for r in rows) == [("lab", 42), ("pilot", 4)]


@pytest.mark.parametrize("where", ["arm", "exposure", "case"])
def test_the_build_fails_when_an_unseen_or_held_out_id_enters_it(where):
    for leaked in (UNSEEN, HELD_OUT):
        assert leaked in sources.excluded_ids()
        record = {"arm": run(arm=f"pinned={leaked}"),
                  "exposure": run(exposure={**run()["exposure"], "admissible": [leaked]}),
                  "case": run(case_id=leaked)}[where]
        if where == "case":                      # a case id is filtered before the rows; the guard still holds
            assert data.build([record])[0] == []
            with pytest.raises(data.LeakError):
                data.check([data.row_of(record)], sources.excluded_ids())
            continue
        with pytest.raises(data.LeakError):
            data.build([run(seed=7), record])


def test_every_string_goes_through_the_privacy_scrubber(tmp_path, monkeypatch):
    home = str(tmp_path / "home" / "someone")
    monkeypatch.setenv("HOME", home)
    record = run(model=f"{home}/models/q.gguf", arm="contact mario.rossi@example.com key sk-ant-api03-"
                 + "A" * 40)
    row = data.build([record])[0][0]
    text = json.dumps(row)
    assert home not in text and "mario.rossi@example.com" not in text and "A" * 40 not in text
    assert row["model"].startswith("~/models") and "[e-mail masked]" in row["arm"]


def test_the_set_is_versioned_and_deterministic():
    records = [run(seed=s, hint=h) for s in (42, 43) for h in ("", "method")]
    first, second = data.build(records), data.build(list(reversed(records)))
    assert first == second and len(first[1]["digest"]) == 64 and first[1]["feature_versions"] == [1]


def test_the_builder_script_writes_the_versioned_files_and_refuses_a_leak(tmp_path, capsys):
    add_script_folders("eval")
    import reasoning_data

    files = LabFiles(tmp_path, None)
    for record in (run(), run(hint="method")):
        files.add_run(record)
    assert reasoning_data.main(["--data-dir", str(tmp_path)]) == 0
    out = tmp_path / "reasoning" / "learning"
    rows = [json.loads(line) for line in (out / "rows.v1.jsonl").read_text().splitlines()]
    manifest = json.loads((out / "manifest.v1.json").read_text())
    assert len(rows) == manifest["rows"] == 2 and manifest["informative"] == 0
    files.add_run(run(arm=f"pinned={UNSEEN}", seed=9))
    (out / "rows.v1.jsonl").unlink()
    assert reasoning_data.main(["--data-dir", str(tmp_path)]) == 1 and not (out / "rows.v1.jsonl").exists()
    assert "refused" in capsys.readouterr().out
