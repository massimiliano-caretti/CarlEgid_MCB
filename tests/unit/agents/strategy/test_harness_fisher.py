"""
harness auto needs a statistical margin (engine/agents/strategy/harness_choice.py decide; audit 2026-10-29, I220 P0 e):

  - the audit probe: full 7/8 against lean 8/8 at the minimum sample is no evidence (one-sided Fisher p = 0.50): full;
  - the needed difference shrinks with the turns: 8/8 against 4/8 (p = 0.038) is evidence, at 30 turns each a
    smaller lead is too;
  - the Fisher tail matches the hypergeometric values computed by hand; a faster lean with a lower measured pass
    rate never wins on time.
"""

from __future__ import annotations

import math

from engine.agents.strategy import harness_choice as C


def bucket(ok, failed, times=()):
    return {"ok": ok, "failed": failed, "times": list(times)}


def test_the_audit_probe_keeps_full():
    choice = C.decide({"bug": {"full": bucket(7, 1), "lean": bucket(8, 0)}}, "bug", 8)
    assert choice.profile == C.FULL and "no evidence yet" in choice.text
    assert choice.evidence["p_lean_better"] == 0.5 and choice.evidence["rate_alpha"] == C.RATE_ALPHA


def test_the_margin_scales_with_the_turns():
    assert C.decide({"bug": {"full": bucket(5, 3), "lean": bucket(8, 0)}}, "bug", 8).profile == C.FULL
    clear = C.decide({"bug": {"full": bucket(4, 4), "lean": bucket(8, 0)}}, "bug", 8)
    assert clear.profile == C.LEAN and "Fisher p = 0.038" in clear.text
    # a lead of 6 turns in 30 (77% against 97%, p = 0.026): smaller in rate than 8/8 against 5/8, yet evidence
    assert C.decide({"bug": {"full": bucket(23, 7), "lean": bucket(29, 1)}}, "bug", 8).profile == C.LEAN
    assert C.decide({"bug": {"full": bucket(29, 1), "lean": bucket(23, 7)}}, "bug", 8).text.count("of full") == 1


def test_fisher_tail_by_hand():
    # lean 8/8, full 7/8: 15 passes in 16 turns; P(lean holds all 8) = C(15, 8) / C(16, 8) = 0.5
    assert math.isclose(C.fisher_one_sided(8, 8, 7, 8), math.comb(15, 8) / math.comb(16, 8))
    # lean 8/8, full 4/8: P(X >= 8) = C(8, 8) C(8, 4) / C(16, 12)
    assert math.isclose(C.fisher_one_sided(8, 8, 4, 8), math.comb(8, 4) / math.comb(16, 12))
    assert C.fisher_one_sided(0, 0, 3, 4) == 1.0 and C.fisher_one_sided(3, 8, 8, 8) == 1.0


def test_a_faster_lean_that_passes_less_does_not_win_on_time():
    slower_full = bucket(8, 0, [300, 302, 298])
    choice = C.decide({"bug": {"full": slower_full, "lean": bucket(6, 2, [100, 101, 99])}}, "bug", 8)
    assert choice.profile == C.FULL                                       # p = 0.23: tie, but lean's rate is lower
    same = C.decide({"bug": {"full": slower_full, "lean": bucket(8, 0, [100, 101, 99])}}, "bug", 8)
    assert same.profile == C.LEAN and "faster to a verified change" in same.text
