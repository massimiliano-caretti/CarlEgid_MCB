"""
RSN-M3, the learned chooser offline (engine/agents/reasoning/ranker/, scripts/eval/reasoning_ranker.py) on synthetic
RSN-DATA rows (tests/support/ranker_rows.py, a planted rule): the feature contract, the pipeline end to end, the split
by repository and family before any variant, RSN-DATA's leak guard, the fixed rule kept without a signal or without
data, the challengers' order (the MLP only when it beats every other on the validation families), the sealed weights
and the cost of one choice. Real training waits for RSN-M2's pilot: nothing here is a measured gain.
"""

from __future__ import annotations

import json
import math
import statistics
import time

import pytest

from engine.agents.reasoning import learning_data
from engine.agents.reasoning.ranker import challengers as ch
from engine.agents.reasoning.ranker import training, weights
from engine.agents.reasoning.ranker.contract import (CONTRACT_VERSION, SILENT, Candidate, candidates, encode,
                                                     structure_values)
from tests.support import ranker_rows as rr
from tests.support.script_folders import add_script_folders

UNSEEN = "task-pairs-p02_money_cents_1"
D, ALT = Candidate("method", rr.D), Candidate("method", rr.ALT)


def trained(rows: list[dict] | None = None):
    used, counts = training.usable_rows(rr.rows() if rows is None else rows)
    groups = training.groups_of(used)
    fitted, report = training.train(groups)
    return groups, fitted, report, counts


# --------------------------------------------------------------------------- #
# The contract
# --------------------------------------------------------------------------- #

def test_the_contract_has_no_text_and_interacts_every_structure_feature_with_the_candidate():
    values = structure_values({"feature_version": 1, "property=repeated_inputs": 1, "entities": 3, "objective=min": 1,
                               "relations": 0, "note": "free text"})
    assert values == {"entities": math.log1p(3), "objective=min": 1.0, "property=repeated_inputs": 1.0}
    found = encode(values, ALT, D)
    assert found["kind=method"] == 1.0 and found["id=reuse_by_key@1"] == 1.0 and "is_default" not in found
    assert found["id=reuse_by_key@1*property=repeated_inputs"] == 1.0 and "property=repeated_inputs" not in found
    assert encode(values, D, D)["default*property=repeated_inputs"] == 1.0
    assert set(encode(values, SILENT, D)) == {"kind=silence", *(f"kind=silence*{k}" for k in values)}
    assert candidates([rr.ALT, rr.D, rr.D], ["exp-1@2"]) == (Candidate("experience", "exp-1@2"), D, ALT, SILENT)
    assert CONTRACT_VERSION == 1


# --------------------------------------------------------------------------- #
# The pipeline on a planted rule
# --------------------------------------------------------------------------- #

def test_the_pipeline_recovers_the_planted_rule_and_the_logistic_wins():
    groups, fitted, report, counts = trained()
    assert counts == {"rows": 360, "not_development": 0, "older_features": 0, "used": 360, "feature_version": 1}
    assert report["comparisons"] >= training.MIN_COMPARISONS and report["winner"] == "logistic"
    found = report["validation"]
    assert found["fixed"]["net"] == 0.0 and found["fixed"]["changed"] == 0
    assert found["logistic"]["net"] > max(found["fixed"]["net"], found["constant"]["net"], found["knn"]["net"])
    assert found["logistic"]["losses"] <= 2 and found["logistic"]["withheld_harm"] <= 1
    assert found["logistic"]["families"] >= training.MIN_FAMILIES
    _train, validation = training.split(groups)
    planted = {r["case_id"]: rr.planted(r["features"]) for r in rr.rows()}
    right = sum(fitted["logistic"].choose(g.structure, g.candidates, g.default).name == planted[g.case_id]
                for g in validation)
    assert right >= 0.9 * len(validation)


def test_the_split_puts_whole_repositories_and_families_on_one_side():
    groups, _fitted, report, _counts = trained()
    train, validation = training.split(groups)
    assert train and validation and len(train) + len(validation) == len(groups)
    assert not set(report["families"]["training"]) & set(report["families"]["validation"])
    for side in ("repository", "family", "case_id"):
        assert not {getattr(g, side) for g in train} & {getattr(g, side) for g in validation}
    with pytest.raises(training.SplitError):
        training.check_split(train[:1], [train[0]])
    linked = rr.rows(families=4, cases=2, seeds=1)          # two families sharing one repository stay together
    for row in linked:
        row["repository"] = "shared" if row["family"] in ("family-0", "family-3") else row["case_id"]
    left, right = training.split(training.groups_of(linked))
    assert len({g.family for g in (left if any(g.repository == "shared" for g in left) else right)
                if g.repository == "shared"}) == 2
    assert training.repository_of({"case_id": "task-pairs-p03_test_layout_2"}) == "task-pairs-p03_test_layout"


def test_the_leak_guard_refuses_unseen_or_held_out_ids_and_only_development_rows_train():
    rows = rr.rows(families=3, cases=1, seeds=1)
    with pytest.raises(learning_data.LeakError):
        training.usable_rows([*rows, rr.row(UNSEEN, "family-x", 1, {"feature_version": 1}, "silence", "", True)])
    with pytest.raises(learning_data.LeakError):
        training.usable_rows([{**rows[0], "arm": f"pinned={UNSEEN}"}, *rows[1:]])
    other = [rr.row("syn-reg", "family-r", 1, {"feature_version": 1}, "silence", "", True, set_name="regression"),
             rr.row("syn-old", "family-o", 1, {"feature_version": 0}, "silence", "", True)]
    used, counts = training.usable_rows(rows + other)
    assert counts["not_development"] == 1 and counts["older_features"] == 1 and len(used) == len(rows)


def test_without_a_signal_or_without_data_the_fixed_rule_stays():
    _g, _f, report, _c = trained(rr.rows(outcome=lambda features, action: action == f"method:{rr.D}"))
    assert report["winner"] == "fixed" and "no challenger beat" in report["reason"]
    _g, fitted, report, _c = trained(rr.rows(families=2, cases=1, seeds=1))
    assert report["winner"] == "fixed" and report["reason"].startswith("waits for data") and set(fitted) == {"fixed"}


def test_the_mlp_must_beat_every_other_and_win_more_families_than_it_loses():
    best = {"net": 0.2, "families": 3, "by_family": {"a": 0.2, "b": 0.2, "c": 0.2}}
    lucky = {"net": 0.3, "families": 3, "by_family": {"a": 0.9, "b": 0.0, "c": 0.0}}
    steady = {"net": 0.3, "families": 3, "by_family": {"a": 0.3, "b": 0.3, "c": 0.3}}
    assert training._beats(lucky, best, mlp=False) and not training._beats(lucky, best, mlp=True)
    assert training._beats(steady, best, mlp=True)
    assert not training._beats({**steady, "families": 1}, best, mlp=False)
    assert not training._beats({**best}, best, mlp=False)            # a tie never displaces the earlier challenger


# --------------------------------------------------------------------------- #
# The saved weights and the cost
# --------------------------------------------------------------------------- #

def test_the_weights_are_sealed_and_refused_when_tampered(tmp_path):
    groups, fitted, report, counts = trained()
    payload = weights.build(fitted, report, feature_version=1, library_versions=[rr.LIBRARY],
                            primary_models=["qwen3.5:9b"])
    path = weights.save(tmp_path / "w.json", payload)
    chooser, loaded, reason = weights.load(path)
    assert reason == "" and loaded["winner"] == "logistic" and loaded["digest"] == weights.digest_of(loaded)
    for g in groups[:12]:
        assert chooser.choose(g.structure, g.candidates, g.default) == \
            fitted["logistic"].choose(g.structure, g.candidates, g.default)
    def nan(p):
        p["models"]["logistic"]["weights"][0] = float("nan")

    for change, reseal, why in ((lambda p: p.update(margin=0.5), False, "digest does not match"),
                                (lambda p: p.update(contract_version=2), True, "another format or feature contract"),
                                (nan, True, "not finite"), (lambda p: p.update(winner="oracle"), True, "unknown winner")):
        broken = json.loads(json.dumps(payload))
        change(broken)
        path = weights.save(tmp_path / f"{why}.json", weights.sealed(broken) if reseal else broken)
        chooser, loaded, reason = weights.load(path)
        assert chooser is None and loaded is None and why in reason, (why, reason)
    assert weights.load(tmp_path / "missing.json")[2] == "no weights"
    (tmp_path / "bad.json").write_text("{not json")
    assert "not readable" in weights.load(tmp_path / "bad.json")[2]


def test_one_logistic_choice_costs_microseconds():
    groups, fitted, _report, _counts = trained()
    logistic, group = fitted["logistic"], groups[0]
    timings = []
    for _ in range(2000):
        started = time.perf_counter()
        logistic.choose(group.structure, group.candidates, group.default)
        timings.append((time.perf_counter() - started) * 1e6)
    median, p99 = statistics.median(timings), sorted(timings)[int(0.99 * len(timings))]
    print(f"\nRSN-M3 logistic choice: median {median:.1f} us, p99 {p99:.1f} us, {len(logistic.weights)} features, "
          f"{len(group.candidates)} candidates")
    assert median < 500                                                  # far below 1 ms (measured ~20-40 us)


# --------------------------------------------------------------------------- #
# The training CLI
# --------------------------------------------------------------------------- #

def test_the_cli_trains_writes_sealed_weights_and_waits_for_data(tmp_path, capsys):
    add_script_folders("eval")
    import reasoning_ranker

    rows_file, out = tmp_path / "rows.v1.jsonl", tmp_path / "weights.v1.json"
    rows_file.write_text("".join(json.dumps(r) + "\n" for r in rr.rows()))
    assert reasoning_ranker.main(["--rows", str(rows_file), "--out", str(out)]) == 0
    payload = json.loads(out.read_text())
    assert payload["winner"] == "logistic" and payload["library_versions"] == [rr.LIBRARY]
    assert payload["primary_models"] == ["qwen3.5:9b"] and len(payload["data_digest"]) == 64
    assert weights.load(out)[2] == "" and "winner: logistic" in capsys.readouterr().out
    small = tmp_path / "small.jsonl"
    small.write_text("".join(json.dumps(r) + "\n" for r in rr.rows(families=2, cases=1, seeds=1)))
    assert reasoning_ranker.main(["--rows", str(small), "--out", str(tmp_path / "none.json")]) == 2
    assert not (tmp_path / "none.json").exists() and "waits for data" in capsys.readouterr().out
    leaked = tmp_path / "leak.jsonl"
    leaked.write_text(json.dumps({**rr.rows(families=1, cases=1, seeds=1)[0], "case_id": UNSEEN}) + "\n")
    assert reasoning_ranker.main(["--rows", str(leaked), "--out", str(tmp_path / "leak.json")]) == 1
    assert "refused" in capsys.readouterr().out
