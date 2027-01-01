"""
CA-9, scripts/training/pref_objective_bench.py, pure parts only (no torch, no GPU): the preference pairs built from
docs sections are deterministic, held out by whole file, chosen != rejected and always from another file; the pairs
are written once and reused; the held-out accuracy is the mean-log-probability measure of rewards/accuracy; the
pre-registered rule proposes SimPO only at accuracy >= DPO's and peak VRAM <= DPO's, and never on a missing, failed
or mismatched run.
"""

from __future__ import annotations

import importlib

from tests.support.script_folders import add_script_folders

add_script_folders("training")
bench = importlib.import_module("pref_objective_bench")


def sections(files: int = 12, per_file: int = 4) -> list[tuple[str, str, str]]:
    return [(f"docs/f{f}.md", f"Heading {f}.{s}", f"body {f}.{s} " + "x" * 700)
            for f in range(files) for s in range(per_file)]


def test_pairs_are_deterministic_held_out_by_file_and_never_self():
    train, held = bench.build_pairs(sections(), 100, 100, share=0.3)
    again = bench.build_pairs(list(reversed(sections())), 100, 100, share=0.3)
    assert (train, held) == again                          # the input order does not matter
    assert train and held
    assert not {p["file"] for p in train} & {p["file"] for p in held}
    by_body = {body[:bench.MAX_ANSWER_CHARS].rstrip(): name for name, _, body in sections()}
    for pair in train + held:
        assert pair["chosen"] != pair["rejected"] and len(pair["chosen"]) <= bench.MAX_ANSWER_CHARS
        assert by_body[pair["rejected"]] != pair["file"]      # a wrong answer from another file
        assert pair["prompt"].endswith(f"of {pair['file']} say?")
    held_answers = {p["chosen"] for p in held} | {p["rejected"] for p in held}
    assert not held_answers & ({p["chosen"] for p in train} | {p["rejected"] for p in train})
    assert bench.pairs_digest(train, held) == bench.pairs_digest(*again)
    assert len(bench.build_pairs(sections(), 3, 2, share=0.3)[0]) == 3


def test_duplicate_sections_and_lone_files_give_no_pair():
    one_file = [("docs/a.md", "H", "same " * 200), ("docs/a.md", "H2", "other " * 200)]
    assert bench.build_pairs(one_file, share=0.0) == ([], [])
    twice = sections(3, 1) + sections(3, 1)
    train, _ = bench.build_pairs(twice, share=0.0)
    assert len(train) == 3


def test_pairs_are_written_once_and_reused(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    for index in range(6):
        (docs / f"d{index}.md").write_text(f"## Part {index}\n\n" + f"text {index} " * 80, encoding="utf-8")
    path = tmp_path / "work" / "pairs.json"
    first = bench.load_or_build(path, tmp_path)
    (docs / "d0.md").write_text("## Changed\n\n" + "new " * 200, encoding="utf-8")
    assert bench.load_or_build(path, tmp_path) == first   # the docs changed: the same pairs all the same
    assert first["sha256"] == bench.pairs_digest(first["train"], first["held"])


def score(chosen_mean, rejected_mean, chosen_sum=0.0, rejected_sum=0.0):
    return {"chosen_mean": chosen_mean, "rejected_mean": rejected_mean, "chosen_sum": chosen_sum,
            "rejected_sum": rejected_sum}


def test_accuracies():
    scores = [score(-1, -2), score(-3, -2), score(-1, -1), score(-0.5, -4)]
    assert bench.accuracy(scores) == 0.5                   # a tie is not a win
    assert bench.accuracy([]) is None
    before = [score(0, 0, -10, -10), score(0, 0, -10, -10)]
    after = [score(0, 0, -8, -10), score(0, 0, -12, -9)]
    assert bench.reward_accuracy(before, after) == 0.5
    assert bench.reward_accuracy(before, after[:1]) is None


def row(objective, accuracy, peak, sha="s", **extra):
    held = [score(-1, -2)] * int(accuracy * 10) + [score(-2, -1)] * (10 - int(accuracy * 10))
    return {"objective": objective, "held_accuracy": accuracy, "torch_peak_mb": peak, "pairs_sha256": sha,
            "held_after": held, **extra}


def test_the_rule_proposes_simpo_only_when_as_accurate_and_lighter():
    proposed = bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.7, 2500)])
    assert proposed["verdict"] == "propose simpo" and proposed["proposed"] == "simpo"
    assert "not changed" in proposed["note"]
    assert bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.6, 2500)])["verdict"] == "keep dpo"
    heavier = bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.8, 3100)])
    assert heavier["verdict"] == "keep dpo" and "more VRAM" in heavier["reason"]
    assert bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.7, 3000)])["verdict"] == "propose simpo"


def test_the_rule_never_proposes_without_two_complete_runs_on_the_same_pairs():
    assert bench.decide([row("dpo", 0.7, 3000)])["verdict"] == "not measured"
    failed = row("simpo", 0.9, 1000, error=["CUDA out of memory"])
    assert bench.decide([row("dpo", 0.7, 3000), failed])["verdict"] == "not measured"
    other = bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.9, 1000, sha="t")])
    assert other["verdict"] == "not measured" and "different pairs" in other["reason"]
    no_peak = row("simpo", 0.9, 0)
    assert bench.decide([row("dpo", 0.7, 3000), no_peak])["proposed"] is None


def test_paired_discordance_feeds_mcnemar():
    dpo = [score(-1, -2), score(-1, -2), score(-2, -1)]
    simpo = [score(-2, -1), score(-1, -2), score(-1, -2)]
    assert bench.paired_discordance(dpo, simpo) == (1, 1)
    assert bench.paired_discordance(dpo, simpo[:2]) == (0, 0)
    stats = bench.decide([row("dpo", 0.7, 3000), row("simpo", 0.7, 2000)])["paired"]
    assert stats["dpo_only"] == 0 and stats["simpo_only"] == 0 and stats["mcnemar_p"] == 1.0
