"""
The lab's one decision rule (LAB-2c, engine/agents/lab/decision_rule.py), pure parts:

  - Wilson and Newcombe's hybrid score bounds against the published values (Newcombe 1998), the exact Poisson test;
  - the fixed looks and the alpha split over looks x comparisons;
  - the steps in order (evidence, samples, pass rate, non-inferiority, per hour) and the verdict line with its numbers;
  - optional stopping: a null simulation with a test on EVERY turn up to 200 switches at most 5% of the time (the
    previous rule, a per-hour test at 0.05 on every turn, switched far more often on the same data);
  - the CUSUM watch: an alarm on a fall of the pass rate, none on a steady arm.
"""

from __future__ import annotations

import random
import time

from engine.agents.lab import decision_rule as R


def counts(verified, turns, minutes):
    outcomes = tuple(((i + 1) * verified // turns > i * verified // turns, minutes * 60.0) for i in range(turns))
    return R.Counts(turns, verified, turns * minutes * 60.0, outcomes)


def test_wilson_and_newcombe_match_the_published_values():
    low, high = R.wilson(81, 263, 1.959964)                     # Newcombe 1998, example (a)
    assert abs(low - 0.2553) < 1e-4 and abs(high - 0.3662) < 1e-4
    assert abs(R.newcombe_upper(56, 70, 48, 80, alpha=0.025) - 0.3339) < 1e-4      # 56/70 - 48/80: (0.0524, 0.3339)
    assert abs(-R.newcombe_upper(48, 80, 56, 70, alpha=0.025) - 0.0524) < 1e-4
    assert R.newcombe_upper(0, 0, 5, 5) == 1.0 and R.wilson(0, 0, 1.64) == (0.0, 1.0)
    assert abs(R.z_of(0.05) - 1.644854) < 1e-5


def test_poisson_test_is_exact_and_safe():
    assert abs(R.poisson_one_sided(10, 1.0, 2, 1.0) - 79 / 4096) < 1e-12     # binomial(12, 1/2): P(X >= 10)
    assert R.poisson_one_sided(0, 1.0, 0, 1.0) == 1.0 and R.poisson_one_sided(3, 0.0, 1, 1.0) == 1.0
    assert 0.0 <= R.poisson_one_sided(900, 10.0, 700, 10.0) <= 1.0


def test_looks_and_the_alpha_split():
    assert R.looks(8) == (8, 16, 32, 64, 128, 256, 512)
    assert R.look_of(7, 100, 8) is None and R.look_of(31, 100, 8) == 16 and R.look_of(600, 600, 8) == 512
    assert abs(R.alpha_per_test(7) - 0.05 / 49) < 1e-12 and R.alpha_per_test(1, sequential=False) == 0.05
    assert R.DELTA == 0.05                                       # pre-registered: a change here is a new rule


def test_the_steps_in_order_and_the_verdict_line_cites_the_numbers():
    fast, slow = counts(64, 64, 3), counts(64, 64, 15)
    assert R.decide(fast, slow, needed=8, evidence=False).step == R.EVIDENCE
    assert R.decide(counts(7, 7, 3), slow, needed=8, evidence=True).step == R.SAMPLES
    assert R.decide(counts(60, 64, 3), slow, needed=8, evidence=True).step == R.PASS_RATE
    assert R.decide(counts(16, 16, 3), counts(16, 16, 15), needed=8, evidence=True).step == R.NON_INFERIORITY
    assert R.decide(counts(64, 64, 14), slow, needed=8, evidence=True).step == R.PER_HOUR
    verdict = R.decide(fast, slow, needed=8, evidence=True, comparisons=7)
    assert verdict.allowed and verdict.step == R.OK and verdict.numbers["look"] == 64
    line = verdict.line()
    assert line.startswith("LAB-2c rule: switch (ok)") and "pass 64/64 vs 64/64" in line and "NI upper" in line
    assert "per hour p" in line and "look 64" in line
    # a fixed design (a trial wrapper): one look at the planned n, the whole alpha
    fixed = R.decide(R.Counts(20, 20, 20 * 180), R.Counts(20, 20, 20 * 900), needed=20, evidence=True,
                     sequential=False)
    assert fixed.numbers["look"] == 20 and fixed.numbers["alpha_test"] == 0.05 and fixed.step == R.NON_INFERIORITY


def test_a_test_on_every_turn_switches_at_most_five_percent_under_the_null():
    """Both arms the same (every turn verified, exponential durations of the same mean): the rule run after every
    turn up to 200 per arm, one comparison (the least protected case). The previous rule's per-hour test at 0.05 on
    every turn is counted on the same data: the simulation does catch optional stopping."""
    started, rng, sims = time.perf_counter(), random.Random(20261219), 200
    switched = naive = 0
    for run in range(sims):
        outcomes, seconds = {"c": [], "b": []}, {"c": 0.0, "b": 0.0}
        hit = naive_hit = False
        for _turn in range(200):
            for name, kept in outcomes.items():
                kept.append((True, rng.expovariate(1 / 600)))
                seconds[name] += kept[-1][1]
            cand, base = (R.Counts(len(o), len(o), seconds[n], tuple(o)) for n, o in outcomes.items())
            hit = hit or R.decide(cand, base, needed=8, evidence=True, comparisons=1).allowed
            naive_hit = naive_hit or (run < 60 and cand.turns >= 8 and R.poisson_one_sided(
                cand.verified, cand.seconds / 3600, base.verified, base.seconds / 3600) < 0.05)
        switched += hit
        naive += naive_hit
    assert switched / sims <= 0.05
    assert naive / 60 > 0.05                                    # what the previous rule did (the first 60 runs)
    assert time.perf_counter() - started < 10                   # about 1 s on an idle machine


def test_the_cusum_watch_alarms_on_a_fall_only():
    assert R.cusum([True] * 300, 0.9, 0.8) == (None, 0.0)
    alarm, peak = R.cusum([True, False] * 40, 0.9, 0.8)
    assert alarm is not None and peak > R.CUSUM_H
    assert R.cusum([False] * 5, 0.5, 0.6) == (None, 0.0)        # not a fall: nothing watched
    steady = R.Counts(104, 104, 104 * 60.0, tuple((True, 60.0) for _ in range(104)))
    assert R.watch(steady, 64) == (False, "")
    falling = R.Counts(104, 84, 104 * 60.0, tuple([(True, 60.0)] * 64 + [(i % 2 == 0, 60.0) for i in range(40)]))
    reverted, why = R.watch(falling, 64)
    assert reverted and why.startswith("reverted: its pass rate fell after the switch")
    assert R.watch(falling, None) == (False, "") and R.watch(R.Counts(5, 5, 300.0), 64) == (False, "")
