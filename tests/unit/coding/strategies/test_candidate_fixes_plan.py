"""
The pure parts of the candidate fixes (engine/coding/strategies/candidate_fixes_plan.py, TODO CODE-NBEST): the time
budget arithmetic, the per-candidate output cut, the diverse framings, the hypothesis line, the selection (all pass,
smallest diff, then fewer files) and the edit_file arguments that apply the chosen one.
"""

from __future__ import annotations

import pytest

from engine.coding.strategies import candidate_fixes_plan as P


def test_the_budget_counts_candidates_from_the_measured_speeds_and_the_time_left():
    # the night trial's v2/03 at its first red: 239 s left, 33.5 tokens/s written, 1,146/s read, a 1.4 s test run
    budget = P.plan_budget(left_s=239, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4, baseline=True)
    one = 3500 / 1146 + P.EXPECTED_PATCH_TOKENS / 33.5 + 1.4 + P.COPY_S
    assert budget.slice_s == pytest.approx(119.5) and budget.one_s == pytest.approx(one)
    assert budget.fixed_s == pytest.approx(1.4 + P.COPY_S)
    assert budget.count == P.DEFAULT_MAX                          # 4 would fit: capped by candidate_fixes_max
    assert P.plan_budget(left_s=239, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4,
                         baseline=True, max_count=4).count == 4
    assert P.plan_budget(left_s=239, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4,
                         baseline=True, max_count=9).count == P.MAX_CANDIDATES == 4
    # 60 s left: a 30 s slice, one candidate only -> none (the turn goes on as before, no model call)
    small = P.plan_budget(left_s=60, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4, baseline=True)
    assert small.count == 1 and "normal loop" in small.reason
    # no measured writing speed: nothing can be planned
    assert P.plan_budget(left_s=239, gen_tps=None, prefill_tps=1146, prompt_tokens=3500, test_s=1.4,
                         baseline=False).count == 0
    # no deadline: the slice is candidate_fixes_max_s; a slow model fits fewer
    free = P.plan_budget(left_s=None, gen_tps=8.0, prefill_tps=None, prompt_tokens=3000, test_s=None, baseline=False)
    assert free.slice_s == P.DEFAULT_MAX_S and free.prefill_tps == P.DEFAULT_PREFILL_TPS
    assert free.count == int(P.DEFAULT_MAX_S // (3000 / 800 + 600 / 8 + P.DEFAULT_TEST_S + P.COPY_S)) == 2
    # the chat prompt re-read after standalone prompts is a fixed cost of the slice
    rewarm = P.plan_budget(left_s=100, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4,
                           baseline=False, rewarm_tokens=20_000)
    assert rewarm.fixed_s == pytest.approx(20_000 / 1146) and rewarm.count == 1
    assert P.plan_budget(left_s=239, gen_tps=33.5, prefill_tps=1146, prompt_tokens=3500, test_s=1.4,
                         baseline=True, share=0.0).count == 0


def test_each_candidate_writes_only_what_still_fits_the_slice():
    budget = P.plan_budget(left_s=300, gen_tps=25.0, prefill_tps=1000, prompt_tokens=2000, test_s=2, baseline=False)
    assert P.num_predict(120, budget, 2000, 2) == P.PATCH_TOKENS             # plenty: the ceiling
    assert P.num_predict(30, budget, 2000, 2) == int((30 - 2 - 2 - P.COPY_S) * 25)    # 600 tokens
    assert P.num_predict(15, budget, 2000, 2) == 0                           # under MIN_PATCH_TOKENS: none asked


def test_the_framings_differ_and_the_hypothesis_is_read():
    framings = [P.framing(n) for n in range(1, 5)]
    assert len({t for t, _ in framings}) == 4 and len({a for _, a in framings}) == 4
    assert P.framing(5) == P.framing(1)
    assert P.hypothesis_of("HYPOTHESIS: the default id is computed once\nfoo.py\n<<<<<<< SEARCH") == \
        "the default id is computed once"
    assert P.hypothesis_of("**Hypothesis**: off by one in the loop") == "off by one in the loop"
    assert P.hypothesis_of("no line here") == ""
    assert P.same_hypothesis("The default id is computed once", "the default ID is computed once.")
    assert not P.same_hypothesis("The default id is computed once", "the loop stops one item early")


def test_selection_all_pass_then_smallest_diff_then_fewer_files():
    def make(number, diff, files, **kwargs):
        c = P.Candidate(number, 0.2, "x", diff=diff, files={f: "" for f in files}, validated=True, **kwargs)
        return c

    big = make(1, "+a\n+b\n-c\n-d", ["a.py"], repro_ok=True)
    small_two_files = make(2, "+a\n-b", ["a.py", "b.py"], repro_ok=True)
    small_one_file = make(3, "+a\n-b", ["a.py"], repro_ok=True)
    smallest_but_breaks = make(4, "+a", ["a.py"], repro_ok=True, introduced=["tests/test_x.py::test_y"])
    red = make(5, "+z", ["a.py"], repro_ok=False)
    assert P.select([big, small_two_files, small_one_file, smallest_but_breaks, red]) is small_one_file
    assert P.select([big, small_two_files]) is small_two_files
    assert P.select([smallest_but_breaks, red]) is None
    assert P.best_partial([red, smallest_but_breaks]) is smallest_but_breaks    # the reproduction passes there
    assert not P.Candidate(6, 0.2, "x", validated=True).passed                  # nothing proved
    assert P.Candidate(7, 0.2, "x", validated=True, named_ok=True).passed
    assert "breaks tests/test_x.py::test_y" in smallest_but_breaks.summary()


def test_the_chosen_fix_becomes_unique_edit_file_arguments(tmp_path):
    before = "def a():\n    return 1\n\n\ndef b():\n    return 1\n\n\ndef c():\n    x = 2\n    return x\n"
    after = before.replace("def b():\n    return 1", "def b():\n    return 2")
    old, new = P.edit_hunks(before, after)
    assert before.count(old) == 1 and before.replace(old, new) == after
    assert sum(1 for line in old.splitlines() if line.strip()) >= P.MIN_OLD_LINES
    inserted = before.replace("    x = 2\n", "    x = 2\n    x += 1\n")
    old, new = P.edit_hunks(before, inserted)
    assert before.count(old) == 1 and before.replace(old, new) == inserted
    assert P.edit_hunks(before, before) is None
    assert P.edit_hunks("x", "y") == ("x", "y")                                # the whole file
    calls = P.edit_arguments(tmp_path, {"m.py": before, "n.py": "a\n"}, {"m.py": after})
    assert [c["path"] for c in calls] == [str(tmp_path / "m.py")] and set(calls[0]) == {"path", "old_text",
                                                                                         "new_text"}
