"""
The adversarial-review bench (scripts/bench/review_adversarial.py; RG-7, plan eval/plans/rg7-adversarial-review.yaml),
offline with scripted reviewers and verifiers (no model):
  - the two arms share the reviewer's first pass: the single arm is review_seeded's review as it is;
  - an oracle verifier refutes exactly the decoys: precision 1, recall unchanged, the verdict met;
  - verifiers that agree change nothing (not met); contrarian ones lose the recall (not met);
  - with noisy verifiers the majority of more verifiers keeps more recall and precision than one verifier;
  - the model verifiers carry the verifier's role and a seed each (independent samples);
  - the scorer's precision: findings shown on a seed / findings shown.
"""

from __future__ import annotations

import asyncio
import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")
bench = importlib.import_module("review_adversarial")
seeded = importlib.import_module("review_seeded")
TASKS = ["01", "07", "19", "24"]


@pytest.fixture(scope="module")
def cases():
    return importlib.import_module("review_seeded_cases").build_cases(TASKS)


def summary(cases, *argv):
    args = bench.parser().parse_args(list(argv))
    pairs = asyncio.run(bench.run_pairs(cases, bench.REVIEWERS[args.reviewer], args.reviewer, args))
    return pairs, bench.compare(pairs)


def test_an_oracle_verifier_refutes_the_decoys_only(cases):
    pairs, result = summary(cases, "--reviewer", "noisy", "--verifier", "oracle")
    single, voted = result["single"], result["adversarial"]
    assert single["recall"] == 1.0 and single["precision"] < 1.0 and single["fp_per_10_clean"] > 0
    assert voted["precision"] == 1.0 and voted["recall"] == 1.0 and voted["fp_per_10_clean"] == 0
    assert result["verdict"] == {"precision_up": True, "recall_kept": True, "met": True}
    assert result["votes"]["findings"] == single["shown"] and result["votes"]["skipped"] > 0
    kept = [f for pair in pairs for f in pair["adversarial"]["findings"] if f["shown"]]
    assert kept and all(f["votes"]["upheld"] >= 2 and f["failure_scenario"] for f in kept)


def test_agreeing_or_contrarian_verifiers_do_not_meet_it(cases):
    _, agree = summary(cases, "--reviewer", "noisy", "--verifier", "agree")
    assert agree["adversarial"]["precision"] == agree["single"]["precision"] and not agree["verdict"]["met"]
    _, contrarian = summary(cases, "--reviewer", "noisy", "--verifier", "contrarian")
    assert contrarian["adversarial"]["recall"] == 0 and contrarian["verdict"]["recall_kept"] is False


def test_more_verifiers_beat_one_when_each_errs(cases):
    _, one = summary(cases, "--verifier-error", "0.25", "--verifiers", "1")
    _, seven = summary(cases, "--verifier-error", "0.25", "--verifiers", "7")
    assert seven["adversarial"]["recall"] >= one["adversarial"]["recall"]
    assert seven["adversarial"]["precision"] >= one["adversarial"]["precision"]
    assert seven["votes"]["calls"] > one["votes"]["calls"]


def test_model_verifiers_have_the_role_and_a_seed_each(monkeypatch):
    from engine.agents.review.adversarial import VERIFIER_ROLE

    factory = bench.model_factory("m", "http://127.0.0.1:1")
    sessions = [asyncio.run(factory(None, index)) for index in range(3)]
    assert len({session.options["seed"] for session in sessions}) == 3
    sent = []

    async def fake_ask(self):
        sent.append(self.messages[0]["content"])
        return "refuted"

    monkeypatch.setattr(type(sessions[0]), "_ask", fake_ask)
    assert asyncio.run(sessions[0].start("task")) == "refuted" and sent[0].startswith(VERIFIER_ROLE)


def test_precision_of_the_scorer():
    seed = {"kind": "regression", "file": "a.py", "start": 10, "end": 10}
    rows = [{"kind": "regression", "seeds": [seed], "findings": [
        {"file": "a.py", "line": 11, "shown": True}, {"file": "a.py", "line": 40, "shown": True},
        {"file": "a.py", "line": 90, "shown": False}]},
        {"kind": "clean", "seeds": [], "findings": [{"file": "b.py", "line": 1, "shown": True}]}]
    result = seeded.score(rows)
    assert result["precision"] == round(1 / 3, 3) and result["shown"] == 3
    assert seeded.score([{"kind": "clean", "seeds": [], "findings": []}])["precision"] is None
