"""The launch plan's measurement infrastructure (TODO.md LAUNCH PLAN L0: plans, ledger, statistics, claims, off)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from engine.maintenance.evaluation import claims, ledger, off_features, plans, stats

ROOT = Path(__file__).resolve().parents[3]
PLAN = {"id": "demo", "item": "L0", "fixed_at": "2026-10-26T00:00:00+00:00", "hypothesis": "A beats B",
        "metrics": [{"name": "score", "direction": "higher"}], "conditions": ["a", "b"], "baseline": "b",
        "sample": {"n": 30, "rationale": "power analysis on the pilot (sd 1, delta 0.5)"},
        "analysis": {"test": "paired", "confidence": 0.95, "correction": "holm"},
        "thresholds": {"min_gain": 0.3}, "sets": {"test": "held-out v1", "tuning": "tuning v1"}}


def _write(folder: Path, plan: dict) -> None:
    import yaml

    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{plan['id']}.yaml").write_text(yaml.safe_dump(plan), encoding="utf-8")


# Statistics: known values ------------------------------------------------------------------------------------------

def test_the_statistics_give_their_textbook_values():
    test = stats.mcnemar([1, 1, 1, 0, 1, 1, 0, 1], [1, 0, 0, 0, 1, 0, 0, 0])
    assert (test["only_a"], test["only_b"], test["p_value"]) == (4, 0, 0.125)          # 2 x 0.5^4
    assert test["ci_difference"][0] <= test["difference"] <= test["ci_difference"][1]
    assert stats.mcnemar_needed(0.5, 0.4, 0.3) == 234                                   # Connor 1987
    assert abs(stats.spearman([1, 2, 3, 4], [1, 3, 2, 4]) - 0.8) < 1e-9
    assert stats.spearman([7, 7, 7, 7], [1, 2, 3, 4]) == 0.0                            # a ceiling ranks nothing
    assert stats.weighted_kappa([1, 2, 3, 7], [1, 2, 3, 7]) == 1.0
    assert stats.weighted_kappa([1, 2, 3, 4], [4, 3, 2, 1], 1, 4) == -1.0
    assert stats.ceiling_share([7, 7, 6, 5], 7) == 0.5
    assert stats.ordered_share([1, 2], [3, 2], [5, 6]) == 0.5
    assert stats.holm({"x": 0.01, "y": 0.04})["y"] == 0.04 and stats.holm({"x": 0.01, "y": 0.04})["x"] == 0.02


# Plans --------------------------------------------------------------------------------------------------------------

def test_a_plan_is_checked_and_an_experiment_without_one_is_refused(tmp_path):
    assert plans.problems(PLAN, "demo") == []
    assert "baseline: one of the conditions" in plans.problems({**PLAN, "baseline": "c"}, "demo")
    assert any("tuning set is the test set" in item
               for item in plans.problems({**PLAN, "sets": {"test": "v1", "tuning": "v1"}}, "demo"))
    assert any("sample" in item for item in plans.problems({**PLAN, "sample": {"n": 30}}, "demo"))
    with pytest.raises(plans.PlanError, match="no pre-registered plan"):
        plans.load("demo", tmp_path)
    _write(tmp_path, PLAN)
    assert plans.load("demo", tmp_path)["id"] == "demo"
    assert plans.digest(PLAN) != plans.digest({**PLAN, "thresholds": {"min_gain": 0.2}})


def test_every_committed_plan_is_valid():
    assert plans.all_problems() == {}


# Ledger and claims -------------------------------------------------------------------------------------------------

def test_a_result_carries_its_plan_commit_environment_models_and_settings_digest(tmp_path):
    _write(tmp_path / "plans", PLAN)
    with pytest.raises(plans.PlanError, match="model digests"):
        ledger.record("demo", "r1", {}, {}, {}, tmp_path / "private", tmp_path / "public", tmp_path / "plans")
    origin = ledger.record("demo", "r1", {"texts": ["private"]}, {"gain": 0.4}, {"qwen3.5:4b": "sha256:abc"},
                           tmp_path / "private", tmp_path / "public", tmp_path / "plans")
    assert origin["plan_digest"] == plans.digest(PLAN) and origin["models"] == {"qwen3.5:4b": "sha256:abc"}
    assert origin["commit"] and origin["environment"]["python"] and origin["settings_digest"]
    public = json.loads((tmp_path / "public" / "demo" / "r1.json").read_text())
    assert public["data"] == {"gain": 0.4} and "private" not in json.dumps(public)
    assert ledger.current(ledger.runs("demo", tmp_path / "public")[0], PLAN)
    assert not ledger.current(ledger.runs("demo", tmp_path / "public")[0], {**PLAN, "thresholds": {"min_gain": 0.1}})


def test_a_claim_needs_a_current_recorded_result(tmp_path):
    folder = tmp_path / "plans"
    _write(folder, PLAN)
    ledger.record("demo", "r1", {}, {"gain": 0.4}, {"m": "d"}, tmp_path / "private", tmp_path / "eval" / "results",
                  folder)
    docs = tmp_path / "docs"
    docs.mkdir()
    page = docs / "CLAIMS.md"
    page.write_text("# Claims\n\n- A beats B by 0.4 [0.1, 0.7] ([result](../eval/results/demo/r1.json))\n")
    assert claims.problems(page, folder) == []
    page.write_text("# Claims\n\n- CarlEgid is the fastest assistant\n")
    assert claims.problems(page, folder) == ["line 3: a claim without a result link"]
    page.write_text("- x ([result](../eval/results/demo/r9.json))\n")
    assert "does not exist" in claims.problems(page, folder)[0]
    _write(folder, {**PLAN, "thresholds": {"min_gain": 0.1}})                          # the plan edited afterwards
    page.write_text("- x ([result](../eval/results/demo/r1.json))\n")
    assert "earlier version of its plan" in claims.problems(page, folder)[0]
    entry = json.loads((tmp_path / "eval" / "results" / "demo" / "r1.json").read_text())
    _write(folder, PLAN)
    entry["provenance"]["pre_registered"] = False                                      # transcribed, not run under it
    (tmp_path / "eval" / "results" / "demo" / "r1.json").write_text(json.dumps(entry))
    assert "not run under its plan" in claims.problems(page, folder)[0]


def test_the_committed_claims_are_all_backed_and_no_public_page_compares_without_them(tmp_path):
    assert claims.problems() == []
    assert claims.unbacked_comparatives() == []
    page = tmp_path / "README.md"
    page.write_text("CarlEgid is faster than any other assistant.\nIt is 2x faster ([claims](docs/CLAIMS.md)).\n")
    assert claims.unbacked_comparatives((page,)) == ["README.md:1: CarlEgid is faster than any other assistant."]


def test_no_public_page_claims_experience_for_the_persons(tmp_path):
    """L4.4: functional states only (docs/CLAIMS.md "Words for the synthetic persons")."""
    assert claims.experience_claims() == []
    page = tmp_path / "README.md"
    page.write_text("MainProfile has a mood variable.\nEva truly feels joy.\nPenelope è cosciente.\nA psychologically valid mind.\n")
    assert [line.split(": ", 1)[0] for line in claims.experience_claims((page,))] == [
        "README.md:2", "README.md:3", "README.md:4"]


# The registry of what is off ----------------------------------------------------------------------------------------

def test_the_off_registry_lists_every_default_off_setting_and_is_current():
    rendered = off_features.render()
    for row in off_features.off_settings():
        assert f"`{row['setting']}`" in rendered, row["setting"]
    assert "personality.research_dark" in rendered and "measured, not adopted" in rendered
    result = subprocess.run([sys.executable, "scripts/dev/off_features.py", "--check"], cwd=ROOT,
                            capture_output=True, text=True)
    assert result.returncode == 0, "docs/OFF_FEATURES.md is stale: run python scripts/dev/off_features.py"


def test_every_off_setting_has_a_description_and_statuses_resolve_by_prefix():
    comments = off_features.yaml_comments()
    assert [row["setting"] for row in off_features.off_settings()
            if not (comments.get(row["setting"]) or row["comment"])] == []
    known = {"personality.*": {"status": "waiting"}, "personality.x": {"status": "research only"}}
    assert off_features.status_of("personality.x", known)["status"] == "research only"
    assert off_features.status_of("personality.y.z", known)["status"] == "waiting"
    assert off_features.status_of("agent.y", known) == {}
