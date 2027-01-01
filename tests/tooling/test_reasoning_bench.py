"""RSN-BENCH: the reasoning benchmark's offline harness (scripts/eval/reasoning_bench.py, eval/reasoning/)."""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))

import reasoning_bench as bench  # noqa: E402
import reasoning_checkers as checkers  # noqa: E402

METHODS = ROOT / "engine" / "agents" / "reasoning" / "methods"


@pytest.fixture(scope="module")
def problems():
    return bench.load()


def test_the_committed_files_are_the_seeded_generation():
    assert bench.main(["--check"]) == 0


def test_two_hundred_problems_twenty_per_capability_and_per_domain(problems):
    assert len(problems) == 200
    assert len({p["id"] for p in problems}) == 200 and len({p["prompt"] for p in problems}) == 200
    assert collections.Counter(p["capability"] for p in problems) == {c: 20 for c in bench.CAPABILITIES}
    assert collections.Counter(p["domain"] for p in problems) == {d: 20 for d in bench.DOMAINS}
    assert all(p["source"].startswith("original") and p["check"]["kind"] in checkers.CHECKERS for p in problems)
    assert not any("ANSWER" in json.dumps(p["reference"]) for p in problems)


def test_the_held_out_domain_is_one_whole_domain_and_the_unseen_set(problems):
    split = bench.load_split()
    held = [p["id"] for p in problems if p["domain"] == split["held_out_domain"]]
    assert split["held_out"] == held and len(held) == 20
    assert {p["set"] for p in problems if p["id"] in held} == {"unseen"}
    assert not set(held) & set(split["method_building"]) and len(split["method_building"]) == 180
    assert {p["capability"] for p in problems if p["id"] in held} == set(bench.CAPABILITIES)


def test_no_held_out_problem_reaches_method_building(problems):
    """A held-out id, or the held-out domain among a card's domains, in the method library fails the build."""
    split = bench.load_split()
    if not METHODS.is_dir():
        pytest.skip("no method library yet")
    for path in sorted(METHODS.rglob("*")):
        if path.suffix not in (".json", ".py") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        leaked = [case for case in split["held_out"] if case in text]
        assert not leaked, f"{path.name} names held-out problems {leaked}"
        if path.suffix == ".json":
            card = json.loads(text)
            assert split["held_out_domain"] not in card.get("domains", []), path.name
            assert split["held_out_domain"] not in json.dumps(card.get("example", {})).lower(), path.name


def test_reference_answers_pass_and_wrong_ones_fail(problems):
    assert bench.grade_answers(problems, "reference") == [p["id"] for p in problems]
    assert bench.grade_answers(problems, "wrong") == []
    assert all(p["wrong"] != p["reference"] for p in problems)
    # the answer example shown in the prompt, no answer at all, and broken JSON never pass
    assert not [p["id"] for p in problems if checkers.grade(p, p["prompt"])]
    assert not [p["id"] for p in problems if checkers.grade(p, "I am not sure.")]
    assert not [p["id"] for p in problems if checkers.grade(p, "ANSWER: {broken")]


def test_the_cli_grades_200_of_200_and_0_of_200(capsys):
    assert bench.main(["--grade-reference"]) == 0
    assert bench.main(["--grade-wrong"]) == 0
    out = capsys.readouterr().out
    assert "reference answers: 200/200 pass" in out and "wrong answers: 0/200 pass" in out


def test_a_correct_answer_in_another_form_passes(problems):
    """The checkers re-verify: another optimal partition / path, spaces and a code fence around the JSON."""
    first = next(p for p in problems if p["check"]["kind"] == "partition")
    groups = [list(reversed(g)) for g in reversed(first["reference"]["groups"])]
    assert checkers.grade(first, "ANSWER: ```json\n" + json.dumps({"count": len(groups), "groups": groups}) + "\n```")
    value = next(p for p in problems if p["check"]["kind"] == "value")
    assert checkers.grade(value, f"working...\nANSWER: {json.dumps(value['reference'])}  (done)")
    assert checkers.grade(value, "ANSWER: " + json.dumps(value["reference"]["value"]))


def test_the_dry_run_prints_equal_budgets_and_the_preregistrations(problems):
    lines = bench.dry_run(problems)
    arms = [line for line in lines if line.startswith("arm ")]
    assert [line.split()[1] for line in arms] == ["A", "B", "C", "D"]
    budgets = {line.split(":", 1)[1].split(";")[0] for line in arms}
    assert len(budgets) == 1                                  # the same caps in every arm
    assert sum(line.startswith("pre-registered rsn-bench-") for line in lines) == 3
    assert any("LAB-2c" in line for line in lines)
    assert all(not spec["settings"] or set(spec["settings"]) == {"reasoning.problem_structure",
                                                                 "reasoning.method_hints"}
               for spec in bench.ARMS.values())


def _rows(problems, arm, passed, seconds=10.0):
    return [{"arm": arm, "id": p["id"], "seconds": seconds, "tokens": 1000,
             "reply": checkers.reply_of(p["reference"] if i < passed else p["wrong"])} for i, p in enumerate(problems)]


def test_the_verdict_grades_a_run_and_applies_lab_2c(problems):
    rows = _rows(problems, "A", 80) + _rows(problems, "B", 90) + _rows(problems, "C", 90) + _rows(problems, "D", 60)
    lines = bench.verdicts(problems, rows)
    assert "arm B: 90/200 verified" in lines[1]
    d_vs_c = next(line for line in lines if line.startswith("D vs C"))
    assert "keep the baseline (pass_rate)" in d_vs_c
    c_vs_b = next(line for line in lines if line.startswith("C vs B"))
    assert "keep the baseline" in c_vs_b                      # same pass rate, same hours: no reason to switch


def test_an_incomplete_or_over_budget_run_is_never_a_switch(problems):
    rows = _rows(problems, "B", 50) + _rows(problems[:150], "C", 150)
    lines = bench.verdicts(problems, rows)
    assert any("planned problems did not run" in line for line in lines)
    assert "(evidence)" in next(line for line in lines if line.startswith("C vs B"))
    slow = _rows(problems, "B", 50) + _rows(problems, "C", 200, seconds=bench.BUDGET["seconds_per_problem"] + 1)
    assert "(evidence)" in next(line for line in bench.verdicts(problems, slow) if line.startswith("C vs B"))
