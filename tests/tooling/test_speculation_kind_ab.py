"""
The speculation-per-turn-kind A/B (scripts/bench/speculation_kind_ab.py, speculation_kind_prompts.py) without a
model, a GPU or a server: the prompts, the interleaved schedule, the duration estimate (under the 2 h ceiling), the
server command of each arm, the summary and the decision rule, and a dry run that starts nothing.
"""

from __future__ import annotations

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import speculation_kind_ab as ab  # noqa: E402
import speculation_kind_prompts as kit  # noqa: E402


def test_nine_fixed_prompts_three_per_kind_interleaved():
    prompts = kit.prompts()
    assert [p.kind for p in prompts] == list(kit.KINDS) * 3
    assert prompts == kit.prompts()                                         # deterministic
    edit = next(p for p in prompts if p.kind == kit.EDIT)
    assert "def check_weight" in edit.text and edit.tokens() > 800         # a whole file to copy back
    typos = next(p for p in prompts if p.name == "typos")
    assert "allmost" in typos.text and "allmost" not in kit.PASSAGE


def test_the_schedule_interleaves_both_arms_in_every_repetition():
    blocks = ab.schedule(3)
    assert len(blocks) == 6
    for repetition in (1, 2, 3):
        assert sorted(b["arm"] for b in blocks if b["repetition"] == repetition) == sorted(ab.ARMS)
    assert len({tuple(b["arm"] for b in blocks if b["repetition"] == r) for r in (1, 2, 3)}) == 2   # both orders


def test_the_estimate_is_honest_and_under_the_ceiling():
    found = ab.estimate(3)
    assert found["blocks"] == 6 and found["low_min"] < found["total_min"] < found["high_min"] < 120
    one = ab.block_seconds(kit.prompts())
    assert one == pytest.approx(found["block_s"], abs=1)
    assert ab.estimate(3, gen_tps=7.5)["total_min"] > ab.estimate(3)["total_min"]       # a slower model: longer


def test_each_arm_differs_only_by_its_speculation():
    none = ab.server_command("llama-server", "/m.gguf", 8080, 16384, ["-ngl", "999"], "none")
    ngram = ab.server_command("llama-server", "/m.gguf", 8080, 16384, ["-ngl", "999"], "ngram-mod")
    assert "--spec-type" not in none and ngram == none + ["--spec-type", "ngram-mod"]


def rows(ratios: dict[str, float]) -> list[dict]:
    out = []
    for kind, ratio in ratios.items():
        for tps in (10.0, 11.0, 12.0):
            out.append({"kind": kind, "arm": "none", "tokens_per_s": tps, "draft_n": 0, "draft_n_accepted": 0})
            out.append({"kind": kind, "arm": "ngram-mod", "tokens_per_s": tps * ratio, "draft_n": 100,
                        "draft_n_accepted": 50})
    return out


def test_the_decision_needs_gains_on_edit_and_quote_and_none_on_chat():
    cells = ab.summarise(rows({"edit": 1.5, "quote": 1.2, "chat": 0.95}))
    assert cells["edit"]["ratio"] == 1.5 and cells["edit"]["ngram-mod"]["acceptance"] == 0.5
    assert cells["edit"]["none"]["acceptance"] is None and cells["edit"]["none"]["median_tps"] == 11.0
    assert ab.decision(cells)[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "quote": 1.05, "chat": 0.95})))[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "quote": 1.2, "chat": 1.1})))[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "chat": 0.9})))[0]          # quote not measured


def test_a_dry_run_prints_the_plan_and_starts_nothing(monkeypatch, capsys):
    import speculation_kind_live as live

    monkeypatch.setattr(live, "run_live", lambda *a: pytest.fail("a dry run started the A/B"))
    assert ab.main(["run", "--gguf", "/m.gguf", "--binary", "/bin/llama-server", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "Estimated duration: about" in text and "--spec-type ngram-mod" in text and "nothing started" in text
    with pytest.raises(SystemExit):
        ab.parse(["run", "--gguf", "/m.gguf", "--cap-minutes", "200"])          # above the owner's 2 h ceiling
