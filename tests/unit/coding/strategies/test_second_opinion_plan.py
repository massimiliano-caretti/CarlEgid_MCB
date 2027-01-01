"""
The pure parts of the second opinion (engine/coding/strategies/second_opinion_plan.py, TODO CODE-SECOND): the budget
arithmetic, the code shown, the prompt, the answer (a cut one too) and the notes.
"""

from __future__ import annotations

import pytest

from engine.coding.strategies import second_opinion_plan as P


def test_the_budget_arithmetic():
    # measured CPU speeds, loaded: 150 s left x 0.6 = 90 s; 2,000 tokens at 100/s = 20 s; 3 s safety -> 67 s x 10/s
    found = P.plan_budget(left_s=150, prompt_tokens=2000, gen_tps=10, prefill_tps=100, load_s=8, loaded=True)
    assert found.slice_s == pytest.approx(90) and found.load_s == 0 and found.read_s == pytest.approx(20)
    assert found.tokens == 600 and found.fits and found.measured            # capped at second_opinion_tokens
    # not loaded: its measured load time counts; the answer shrinks to what is left
    found = P.plan_budget(left_s=150, prompt_tokens=2000, gen_tps=10, prefill_tps=100, load_s=40, loaded=False)
    assert found.load_s == 40 and found.tokens == 270                       # (90 - 40 - 20 - 3) x 10
    # the ceiling, also without a deadline
    assert P.plan_budget(left_s=None, prompt_tokens=0, gen_tps=10, prefill_tps=100, loaded=True).slice_s == 180
    assert P.plan_budget(left_s=1000, prompt_tokens=0, gen_tps=10, prefill_tps=100, loaded=True,
                         max_s=120).slice_s == 120


def test_no_time_no_call_and_the_defaults_are_low():
    # 60 s left: 36 s slice; unmeasured CPU speeds (60 / 8 tokens/s) and a 17 GB load: nothing fits
    found = P.plan_budget(left_s=60, prompt_tokens=2000, size_gb=17)
    assert not found.fits and found.tokens == 0 and not found.measured
    assert "does not fit" in found.reason and "the turn as before" in found.reason
    assert found.prefill_tps == 60 and found.gen_tps == 8 and found.load_s == pytest.approx(17 * P.LOAD_S_PER_GB)
    # just under the minimum answer: nothing either
    room = P.MIN_ANSWER_TOKENS / 10 - 1
    assert not P.plan_budget(left_s=(room + P.SAFETY_S) / 0.6, prompt_tokens=0, gen_tps=10, prefill_tps=100,
                             loaded=True).fits


def test_the_gpu_placement_pays_the_chats_reload():
    cpu = P.plan_budget(left_s=200, prompt_tokens=2000, gen_tps=20, prefill_tps=400, loaded=True)
    gpu = P.plan_budget(left_s=200, prompt_tokens=2000, placement=P.PLACEMENT_GPU, gen_tps=20, prefill_tps=400,
                        loaded=True, chat_rewarm_tokens=12000, chat_prefill_tps=1200, chat_load_s=6)
    assert cpu.rewarm_s == 0 and gpu.rewarm_s == pytest.approx(6 + 10)
    assert gpu.tokens == 600 and cpu.tokens == 600
    tight = P.plan_budget(left_s=45, prompt_tokens=2000, placement=P.PLACEMENT_GPU, gen_tps=20, prefill_tps=400,
                          loaded=True, chat_rewarm_tokens=12000, chat_prefill_tps=1200, chat_load_s=6)
    assert tight.tokens == 0 and "chat reload 16 s" in tight.reason          # 27 - 5 - 16 - 3 = 3 s: 60 tokens
    assert P.plan_budget(left_s=45, prompt_tokens=2000, gen_tps=20, prefill_tps=400, loaded=True).fits   # on the CPU


CODE = "\n".join(f"line {n}" for n in range(1, 400)) + "\n"


def test_the_code_shown_is_the_localized_lines_the_failure_and_the_changes():
    failure = 'Traceback (most recent call last):\n  File "/p/pkg/models.py", line 200, in make\nAssertionError'
    diff = "--- a/pkg/models.py\n+++ b/pkg/models.py\n@@ -300,2 +300,3 @@\n line 300\n+new\n"
    spans = P.spans_of("pkg/models.py", [(50, 52)], failure, diff)
    assert spans == [(38, 64), (188, 212), (296, 307)]
    text = P.code_view({"pkg/models.py": CODE, "small.py": "def f():\n    return 1\n"}, {"pkg/models.py": [(50, 52)]},
                       failure, diff, 5000)
    assert "line 50\n" in text and "line 200\n" in text and "line 303" in text and "line 120\n" not in text
    assert text.count("...") >= 3 and "small.py\n```\ndef f():\n    return 1\n```" in text
    assert len(P.code_view({"pkg/models.py": CODE}, {}, failure, diff, 600)) <= 700


def facts(**extra):
    data = dict(request="Fix the duplicated order ids.", reason="a strategy reset is due (the same error came back)",
                target="tests/test_orders.py", failure="E   AssertionError: ORD-1 == ORD-1",
                diff="--- a/models.py\n+++ b/models.py\n@@ -1 +1 @@\n-x\n+y\n",
                thoughts=["hypothesis: the rollback reuses the id", "failed: run_tests tests/test_orders.py: assert"],
                contents={"models.py": "from dataclasses import field\nid: int = field(default=_next_id())\n"})
    data.update(extra)
    return P.Facts(**data)


def test_the_prompt_holds_one_localized_step():
    prompt = P.build_prompt(facts())
    for part in ("stuck: a strategy reset is due", "Fix the duplicated order ids.", "FAILING NOW (tests/test_orders.py)",
                 "ORD-1 == ORD-1", "- hypothesis: the rollback reuses the id", "+y", "field(default=_next_id())",
                 "DIAGNOSIS:", "CONFIDENCE:", "<<<<<<< SEARCH"):
        assert part in prompt, part
    long = facts(failure="x" * 5000, diff="d" * 5000, request="r" * 5000)
    assert len(P.build_prompt(long, slim=True)) < len(P.build_prompt(long)) < 9000


def test_the_answer_and_a_cut_answer():
    text = ("DIAGNOSIS: field(default=_next_id()) is evaluated once, so every Order shares one id.\nCONFIDENCE: High\n"
            "models.py\n<<<<<<< SEARCH\n")
    answer = P.parse_answer(text)
    assert answer.diagnosis.startswith("field(default=_next_id()) is evaluated once") and answer.confidence == "high"
    cut = P.parse_answer("DIAGNOSIS: the default is evaluated onc", complete=False)
    assert cut.diagnosis == "" and not cut.complete                       # an unfinished line is not a diagnosis
    assert P.parse_answer("DIAGNOSIS: shared default id\nCONFID", complete=False).diagnosis == "shared default id"
    assert P.parse_answer("I think the bug is somewhere").diagnosis == ""


def test_the_notes():
    answer = P.parse_answer("DIAGNOSIS: shared default id\nCONFIDENCE: medium\n")
    note = P.suggested_note("big:30b", "the probe cap", answer, "tests/t.py", "-a\n+b")
    assert note.startswith("[Second opinion: big:30b, a larger local model, was asked because the probe cap]")
    assert "Diagnosis: shared default id (confidence: medium)" in note and "(NOT applied)" in note and "+b" in note
    assert "(NOT applied)" not in P.suggested_note("big:30b", "x", answer, "t")
    assert "CarlEgid applied it" in P.applied_note("big:30b", "x", answer, "tests/t.py")
    rejected = P.rejected_note("big:30b", "x", answer, "tests/t.py", "the reproduction still fails", "-a\n+b")
    assert "did NOT pass (the reproduction still fails)" in rejected and "the project was not changed" in rejected
