"""Agent-loop assists for small models: model profile, next-step hints, tail recap, repetition guard,
escalation to a bigger model, quantization policy (engine/coding/assist)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.coding.assist import escalation, model_profile, next_step, quant_policy, recap, repetition_guard
from engine.coding.assist.model_profile import LARGE, MEDIUM, SMALL, UNKNOWN, profile_of, wants
from engine.llm.catalogue.model_registry import ModelInfo

LM = ["completion", "tools"]


def model(name, size=None, family=None, capabilities=LM, quantization=None, source="ollama", size_bytes=None):
    return ModelInfo(name=name, parameter_size=size, family=family, capabilities=list(capabilities),
                     quantization=quantization, source=source, size_bytes=size_bytes)


QWEN3_4B = model("qwen3:4b", "4.0B", "qwen3", LM + ["thinking"], "Q4_K_M")
QWEN25_CODER_14B = model("qwen2.5-coder:14b", "14.8B", "qwen2", quantization="Q4_K_M")
QWEN3_CODER_30B = model("qwen3-coder:30b", "30.5B", "qwen3moe", quantization="Q4_K_M")
NOMIC = model("nomic-embed-text:latest", "137M", "nomic-bert", ["embedding"], "F16")
LLAMA_70B = model("llama3.3:70b", "70.6B", "llama", quantization="Q4_K_M")


# --------------------------------------------------------------------------- model_profile

class TestModelProfile:
    def test_dense_classes(self):
        assert profile_of(QWEN3_4B).size_class == SMALL
        assert profile_of(model("qwen2.5-coder:14b", "14.0B", "qwen2")).size_class == SMALL
        assert profile_of(QWEN25_CODER_14B).size_class == MEDIUM            # Ollama reports 14.8B: above the 14 threshold
        assert profile_of(QWEN25_CODER_14B, {"assist_small_max_b": 16}).size_class == SMALL
        assert profile_of(model("qwen2.5:32b", "32.8B", "qwen2")).size_class == MEDIUM
        assert profile_of(LLAMA_70B).size_class == LARGE

    def test_moe_uses_active_parameters(self):
        profile = profile_of(QWEN3_CODER_30B)
        assert profile.is_moe and profile.params_b == pytest.approx(30.5)
        assert profile.active_params_b == pytest.approx(3.3)
        # dense-equivalent ~15.7B: out of the "small" class (threshold 14), where the small assists only slowed it down
        assert 14 < profile.effective_b < 16 and profile.size_class == MEDIUM
        assert profile_of(QWEN3_CODER_30B, {"assist_small_max_b": 16}).size_class == SMALL
        assert profile.coder

    def test_moe_from_name_tag(self):
        profile = profile_of(model("qwen3:30b-a3b-instruct-2507-q4_K_M"))
        assert profile.is_moe and profile.params_b == 30 and profile.active_params_b == 3
        big = profile_of(model("qwen3:235b-a22b", "235B", "qwen3moe"))
        assert big.size_class == LARGE

    def test_unknown_and_estimated(self):
        assert profile_of(model("mystery:latest")).size_class == UNKNOWN
        estimated = profile_of(model("mystery:latest", size_bytes=int(4.8e9)))
        assert estimated.estimated and estimated.params_b == pytest.approx(8.0)

    def test_thresholds_from_settings(self):
        settings = {"assist_small_max_b": 3, "assist_large_min_b": 10}
        assert profile_of(QWEN3_4B, settings).size_class == MEDIUM
        assert profile_of(QWEN25_CODER_14B, settings).size_class == LARGE

    def test_never_raises(self):
        assert profile_of(object()).size_class == UNKNOWN
        assert profile_of(SimpleNamespace(name=None, parameter_size=42)).size_class in (UNKNOWN, LARGE, MEDIUM, SMALL)

    def test_policy(self):
        small, large, unknown = profile_of(QWEN3_4B), profile_of(LLAMA_70B), profile_of(model("x"))
        assert wants("next_step", small) and wants("recap", small) and wants("escalation", small)
        assert not wants("next_step", large) and not wants("recap", large) and not wants("escalation", large)
        assert wants("repetition_guard", large) and wants("repetition_guard", small)
        assert wants("next_step", unknown) and not wants("escalation", unknown)
        assert not wants("next_step", small, SimpleNamespace(assist_off=["next_step"]))
        assert not wants("recap", small, {"assist_off": "all"})


# --------------------------------------------------------------------------- next_step

TOOLS = {"read_file", "edit_file", "run_tests", "file_outline", "search_code", "find_related", "trace_execution",
         "run_python", "find_files"}


def facts(**kwargs):
    return next_step.LoopFacts(tools_available=set(kwargs.pop("tools", TOOLS)), **kwargs)


RUN_TESTS_FAILED = """Tests (pytest): THERE ARE FAILURES - 3 passed, 1 failed, 0 errors, 0 skipped
Command: python -m pytest -q

[1] test_dates::test_week_53
E   AssertionError: assert None == datetime.date(2020, 12, 28)
tests/test_dates.py:42: AssertionError"""


class TestNextStep:
    def test_failing_test_named_with_location(self):
        hint = next_step.advise(facts(), "run_tests", {}, False, RUN_TESTS_FAILED)
        assert hint.startswith("Next step: ") and "\n" not in hint
        assert "test_week_53" in hint and "tests/test_dates.py:42" in hint
        assert "start_line=32" in hint and "trace_execution" in hint

    def test_raw_pytest_output(self):
        output = "FAILED tests/test_x.py::test_y - assert 1 == 2\nsrc/app.py:7: in f\n"
        name, path, line = next_step.first_failing_test(output)
        assert name == "tests/test_x.py::test_y" and path == "src/app.py" and line == 7

    def test_run_tests_after_edits(self):
        state = facts(tests_known=True)
        assert next_step.advise(state, "edit_file", {"path": "a.py"}, True, "Edited a.py") == ""
        hint = next_step.advise(state, "edit_file", {"path": "a.py"}, True, "Edited a.py")
        assert "run_tests" in hint and "2 edits" in hint
        next_step.advise(state, "run_tests", {}, True, "ALL PASSED")
        assert state.edits_since_test == 0 and state.last_test_ok is True

    def test_no_run_tests_hint_without_tool_or_tests(self):
        state = facts(tests_known=False, edits_since_test=5)
        assert next_step.next_step_hint("edit_file", {}, True, "ok", state) == ""
        state = facts(tests_known=True, edits_since_test=5, tools=TOOLS - {"run_tests"})
        assert next_step.next_step_hint("edit_file", {}, True, "ok", state) == ""

    def test_edit_not_found(self):
        output = ("ERROR: text to replace not found in the file (it must match exactly, read the file again).\n"
                  "Nearest lines:\n   57      return sum(values) / len(values)")
        hint = next_step.advise(facts(), "edit_file", {"path": "stats.py"}, False, output)
        assert "read_file stats.py from start_line=47" in hint and "replace_symbol" not in hint
        hint = next_step.advise(facts(tools=TOOLS | {"replace_symbol"}), "edit_file", {"path": "s.py"}, False, output)
        assert "replace_symbol" in hint

    def test_edit_ambiguous(self):
        hint = next_step.advise(facts(), "edit_file", {"path": "a.py"}, False, "the text to replace appears 3 times")
        assert "3 times" in hint and "unique" in hint

    def test_large_file_outline_once(self):
        state = facts()
        output = "    1  import os\n...\n[lines 1-200 of 1500]\n[Continue with start_line=201]"
        hint = next_step.advise(state, "read_file", {"path": "big.py"}, True, output)
        assert "file_outline big.py" in hint and "1500 lines" in hint
        next_step.advise(state, "file_outline", {"path": "big.py"}, True, "def a: 1")
        assert next_step.advise(state, "read_file", {"path": "big.py", "start_line": 201}, True, output) == ""
        assert next_step.advise(facts(), "read_file", {"path": "s.py"}, True, "x\n[lines 1-90 of 90]") == ""

    def test_search_no_results(self):
        hint = next_step.advise(facts(), "search_code", {"pattern": "def parse_isoweek\\("}, True,
                                "No results for 'def parse_isoweek\\(' in project.")
        assert "find_related" in hint and "broader pattern" in hint
        hint = next_step.advise(facts(tools={"search_code"}), "search_code", {"pattern": "x"}, True, "No results for 'x'")
        assert "find_related" not in hint and "find_files" not in hint

    def test_run_python_traceback(self):
        output = ('Traceback (most recent call last):\n  File "/usr/lib/python3.12/json/__init__.py", line 3, in x\n'
                  '  File "/proj/src/parse.py", line 88, in load\n    data = json.loads(text)\nValueError: bad')
        hint = next_step.advise(facts(), "run_python", {"code": "..."}, False, output)
        assert "ValueError at /proj/src/parse.py:88" in hint and "start_line=78" in hint
        inline = 'Traceback (most recent call last):\n  File "<string>", line 4, in <module>\nKeyError: \'a\''
        assert "line 4 of your script" in next_step.advise(facts(), "run_python", {}, False, inline)

    def test_repeated_failure_suggests_available_alternative(self):
        state = facts()
        next_step.advise(state, "run_python", {}, False, "SyntaxError: invalid syntax")
        hint = next_step.advise(state, "run_python", {}, False, "SyntaxError: invalid syntax")
        assert "2 times in a row" in hint and "trace_execution" in hint and "run_shell" not in hint

    def test_never_the_same_hint_twice_in_a_row(self):
        state = facts()
        first = next_step.advise(state, "run_tests", {}, False, RUN_TESTS_FAILED)
        second = next_step.advise(state, "run_tests", {}, False, RUN_TESTS_FAILED)
        assert first and second and first != second           # the second falls to the "different approach" rule
        state = facts()
        output = "No results for 'x'"
        assert next_step.advise(state, "search_code", {"pattern": "x"}, True, output)
        assert next_step.advise(state, "search_code", {"pattern": "x"}, True, output) == ""

    def test_length_and_never_raises(self):
        hint = next_step.advise(facts(), "search_code", {"pattern": "y" * 500}, True, "No results")
        assert len(hint) <= next_step.MAX_HINT_CHARS
        assert next_step.next_step_hint("run_tests", None, False, None, facts()) == ""


# --------------------------------------------------------------------------- recap

REQUEST = ("Make parse_date accept ISO week dates like 2020-W53-1. Do not change the signature of parse_date. "
           "It must keep working on Python 3.8.\n```python\ndef parse_date(text): ...\n```")


class TestRecap:
    def test_due_adapts_to_num_ctx(self):
        policy = recap.RecapPolicy()
        assert not policy.due(10_000, 32768, 3)                    # too few steps
        assert not policy.due(10_000, 32768, 5)                    # 35% of 32k = 11468
        assert policy.due(12_000, 32768, 5)
        assert policy.due(1_500, 4096, 4)                          # small window: floor of 1500 tokens
        assert not policy.due(1_400, 4096, 4)
        assert policy.due(24_000, 131072, 4)                       # huge window: capped at 24000
        assert not policy.due(10_000, 0, 10)

    def test_tracker(self):
        tracker = recap.RecapTracker(recap.RecapPolicy())
        assert not tracker.check(5000, 16384, 0)                   # starting point
        assert not tracker.check(9000, 16384, 5)
        assert tracker.check(11000, 16384, 5)
        tracker.done(11000, 5)
        assert not tracker.check(13000, 16384, 12)
        assert not tracker.check(6000, 16384, 13)                  # mid-turn trim: measured from the smaller size
        assert tracker.check(11800, 16384, 14)

    def test_build(self):
        text = recap.build_recap(REQUEST, "1. Make parse_date accept ISO week dates\n"
                                          "2. Do not change the signature of parse_date\n"
                                          "3. It must keep working on Python 3.8",
                                 ["src/dates.py", "tests/test_dates.py"], ["test_week_53"], ["update the docstring"])
        assert text.startswith("[Recap — keep in mind] Goal: Make parse_date accept ISO week dates")
        assert "Constraints: 2. Do not change the signature of parse_date; 3. It must keep" in text
        assert "Done so far: edited src/dates.py, tests/test_dates.py" in text
        assert "Still failing: test_week_53" in text and "To do: update the docstring" in text
        assert "```" not in text and len(text) <= 700

    def test_constraints_from_request_without_requirements(self):
        text = recap.build_recap(REQUEST)
        assert "Do not change the signature" in text and "Python 3.8" in text

    def test_budget_keeps_goal_and_failing_first(self):
        text = recap.build_recap("Fix the crash in the exporter when the list is empty. " + "Keep it fast. " * 40,
                                 "", [f"f{i}.py" for i in range(20)], [f"test_{i}" for i in range(9)], budget_chars=260)
        assert len(text) <= 260
        assert "Goal: Fix the crash" in text and "Still failing: test_0" in text and "+5 more" in text

    def test_empty(self):
        assert recap.build_recap("") == ""


# --------------------------------------------------------------------------- repetition_guard

def stream(text, size=37):
    """Realistic streaming: small chunks, cut anywhere (also mid-line)."""
    return [text[i:i + size] for i in range(0, len(text), size)]


def feed_all(text, detector=None):
    detector = detector or repetition_guard.RepetitionDetector()
    for chunk in stream(text):
        if detector.feed(chunk):
            break
    return detector


LEGIT_CODE = """def build_matrix(size):
    grid = [
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
        [0, 0, 0, 0, 0, 0, 0, 0],
    ]
    x1 = 0
    x2 = 0
    x3 = 0
    x4 = 0
    x5 = 0
    x6 = 0
    x7 = 0
    return grid


class A:
    pass


class B:
    pass


| name | value |
|------|-------|
| alpha | 1 |
| beta | 2 |
| gamma | 3 |
| delta | 4 |
| epsilon | 5 |
| zeta | 6 |

if a:
    if b:
        if c:
            if d:
                print(d)
            }
        }
    }
}
""" + "\n" * 50 + "#" * 300 + "\n" + "-" * 300 + "\n"


class TestRepetitionGuard:
    def test_legit_repetitive_code_is_not_flagged(self):
        detector = feed_all(LEGIT_CODE * 3)
        assert not detector.detected, detector.reason
        assert repetition_guard.trim_degenerate(LEGIT_CODE) == LEGIT_CODE

    def test_repeated_line_detected(self):
        loop = "Let me check the file again.\n" * 24           # a short line: many repeats are needed
        text = "I will read the code.\n" + loop
        detector = feed_all(text)
        assert detector.detected and "same line" in detector.reason
        assert repetition_guard.trim_degenerate(text) == "I will read the code.\nLet me check the file again."

    def test_repeated_line_with_braces_between(self):
        text = "".join("    self.assertEqual(result, expected)\n}\n" for _ in range(24))
        assert feed_all(text).detected

    def test_period_without_newlines(self):
        text = "The answer is: " + "the value of x depends on y and " * 20
        detector = feed_all(text)
        assert detector.detected and "block repeats" in detector.reason
        trimmed = repetition_guard.trim_degenerate(text)
        assert trimmed.startswith("The answer is:") and trimmed.count("depends on y") == 1

    def test_multiline_block_loop(self):
        block = "def helper():\n    return compute(value)\n\n"
        text = "Here is the fix:\n" + block * 12
        assert feed_all(text).detected
        assert repetition_guard.trim_degenerate(text) == "Here is the fix:\n" + block.rstrip()

    def test_whitespace_run(self):
        detector = feed_all("Answer:" + "\n" * 900)
        assert detector.detected
        assert repetition_guard.trim_degenerate("Answer:" + "\n" * 900) == "Answer:"

    def test_sticky_and_bounded(self):
        detector = repetition_guard.RepetitionDetector()
        for index in range(2000):
            detector.feed(f"line number {index} is different\n")
        assert not detector.detected and len(detector._tail) <= repetition_guard.WINDOW
        detector.feed("same same same line\n" * 24)
        assert detector.detected and detector.feed("anything") is True

    def test_resample_options(self):
        options = repetition_guard.resample_options({"num_ctx": 16384, "temperature": 0.2, "seed": 5}, 1)
        assert options["num_ctx"] == 16384 and options["repeat_penalty"] == pytest.approx(1.15)
        assert options["repeat_last_n"] == 256 and options["temperature"] == pytest.approx(0.35)
        assert options["seed"] != 5
        second = repetition_guard.resample_options({"temperature": 0.95}, 2)
        assert second["temperature"] == pytest.approx(1.0) and second["repeat_penalty"] == pytest.approx(1.2)
        assert repetition_guard.resample_options(None)["temperature"] == pytest.approx(0.95)
        assert repetition_guard.resample_options({"repeat_penalty": 1.5})["repeat_penalty"] == 1.5


# --------------------------------------------------------------------------- escalation

INSTALLED = [QWEN3_4B, QWEN25_CODER_14B, QWEN3_CODER_30B, NOMIC]


class TestEscalation:
    def test_pick_prefers_bigger_coder(self):
        assert escalation.pick_escalation_model(QWEN3_4B, INSTALLED, lambda m: True) is QWEN3_CODER_30B

    def test_pick_respects_can_run(self):
        pick = escalation.pick_escalation_model(QWEN3_4B, INSTALLED, lambda m: m.name != "qwen3-coder:30b")
        assert pick is QWEN25_CODER_14B
        assert escalation.pick_escalation_model(QWEN3_4B, INSTALLED, lambda m: False) is None

    def test_can_run_errors_are_a_no(self):
        def broken(m):
            raise RuntimeError("nvidia-smi missing")
        assert escalation.pick_escalation_model(QWEN3_4B, INSTALLED, broken) is None

    def test_never_embedding_or_not_bigger(self):
        assert NOMIC not in escalation.auto_candidates(QWEN3_4B, INSTALLED)
        # the 30B MoE (3B active) is not clearly more capable than a dense 14B
        assert escalation.pick_escalation_model(QWEN25_CODER_14B, INSTALLED, lambda m: True) is None
        with_70b = INSTALLED + [LLAMA_70B]
        assert escalation.pick_escalation_model(QWEN25_CODER_14B, with_70b, lambda m: True) is LLAMA_70B

    def test_requires_tools_and_ollama_source(self):
        no_tools = model("gemma2:27b", "27B", "gemma2", ["completion"])
        importable = model("big-coder-32b:local", "32B", source="importable")
        assert escalation.pick_escalation_model(QWEN3_4B, [no_tools, importable], lambda m: True) is None

    def test_settings(self):
        off = {"escalation": "off"}
        assert escalation.pick_escalation_model(QWEN3_4B, INSTALLED, lambda m: True, off) is None
        explicit = {"escalation_models": ["missing:1b", "qwen2.5-coder:14b"]}
        assert escalation.pick_escalation_model(QWEN3_4B, INSTALLED, lambda m: True, explicit) is QWEN25_CODER_14B

    def test_should_escalate_once(self):
        state = escalation.EscalationState.for_model(QWEN3_4B)
        assert not state.should_escalate(0, 1, 2)
        assert state.should_escalate(1, 0, 0) and "strategy reset" in state.reason
        state.mark_escalated("qwen3-coder:30b")
        assert not state.should_escalate(2, 3, 9)
        verification = escalation.EscalationState.for_model(QWEN3_4B)
        assert verification.should_escalate(0, 2, 0)
        verification.mark_unavailable()
        assert not verification.should_escalate(1, 2, 0)

    def test_never_for_large_or_disabled(self):
        assert not escalation.EscalationState.for_model(LLAMA_70B).should_escalate(3, 3, 9)
        assert not escalation.EscalationState.for_model(QWEN3_4B, {"escalation": "off"}).should_escalate(3, 3, 9)
        assert not escalation.EscalationState.for_model(QWEN3_4B, {"assist_off": ["escalation"]}).should_escalate(3, 0, 0)

    def test_handoff_note(self):
        note = escalation.handoff_note("qwen3:4b", "- edit_file a.py\n- run_tests -> FAILED: AssertionError",
                                       "1. Fix the crash")
        assert note.startswith("[Handoff: you are taking over this task from qwen3:4b")
        assert "1. Fix the crash" in note and "run_tests -> FAILED" in note
        long_note = escalation.handoff_note("", "\n".join(f"- attempt {i}" for i in range(500)))
        assert "attempt 499" in long_note and "attempt 0\n" not in long_note and len(long_note) < 2200


# --------------------------------------------------------------------------- quant_policy

class TestQuantPolicy:
    def test_bits_and_base_name(self):
        assert quant_policy.bits_per_weight(QWEN3_4B) == pytest.approx(4.85)
        assert quant_policy.bits_per_weight(model("qwen3:4b-q8_0")) == pytest.approx(8.5)
        assert quant_policy.bits_per_weight(model("qwen3:4b")) is None
        assert quant_policy.base_name(model("qwen3:4b-q8_0")) == "qwen3:4b"
        assert quant_policy.base_name(model("qwen2.5-coder:14b-instruct-q4_K_M")) == "qwen2.5-coder:14b-instruct"
        assert quant_policy.base_name(model("qwen3:q4_K_M")) == "qwen3:latest"

    def test_advice_for_small_q4_when_q8_fits(self):
        advice = quant_policy.quantization_advice(QWEN3_4B, 8 * 10**9)
        assert advice and "Q8_0" in advice and "qwen3:4b-q8_0" in advice
        q6 = quant_policy.quantization_advice(QWEN3_4B, int(4.0e9))
        assert q6 and "Q6_K" in q6
        assert quant_policy.quantization_advice(QWEN3_4B, int(2.5e9)) is None        # nothing better fits
        assert quant_policy.quantization_advice(model("qwen3:4b-q8_0", "4.0B", quantization="Q8_0"), 10**11) is None
        assert quant_policy.quantization_advice(LLAMA_70B, 10**12) is None           # large: Q4 is fine
        assert quant_policy.quantization_advice(QWEN3_4B, None) is None

    def test_preferred_variant(self):
        q4 = model("qwen3:4b-q4_K_M", quantization="Q4_K_M")
        q8 = model("qwen3:4b-q8_0", quantization="Q8_0")
        f16 = model("qwen3:4b-fp16", quantization="F16")
        other = model("llama3.2:3b-fp16", quantization="F16")
        assert quant_policy.preferred_variant([q4, q8, f16, other], lambda m: True) is f16
        assert quant_policy.preferred_variant([q4, q8, f16, other], lambda m: m is not f16) is q8
        assert quant_policy.preferred_variant([q4, q8, f16], lambda m: False) is q4
        assert quant_policy.preferred_variant([], lambda m: True) is None

    def test_kv_cache_floor(self):
        small, large = profile_of(QWEN3_4B), profile_of(LLAMA_70B)
        assert quant_policy.kv_cache_floor(small) == "q8_0" and quant_policy.kv_cache_floor(large) == ""
        assert quant_policy.apply_kv_floor("q4_0", small) == "q8_0"
        assert quant_policy.apply_kv_floor("f16", small) == "f16"
        assert quant_policy.apply_kv_floor("q4_0", large) == "q4_0"
        assert quant_policy.kv_cache_floor(small, {"assist_off": ["kv_cache_floor"]}) == ""


def test_policy_names_are_known():
    assert set(model_profile.POLICY) == {"repetition_guard", "next_step", "recap", "escalation", "quant_advice",
                                         "kv_cache_floor", "api_card", "signature_watch", "constraints",
                                         "deprecations", "auto_format", "probes", "dependency_card",
                                         "workflow_example", "self_review", "unrelated_hunks"}


def test_async_pick_escalation_model():
    import asyncio

    async def fits(m):
        if m.name == "qwen3-coder:30b":
            raise RuntimeError("probe failed")
        return True
    assert asyncio.run(escalation.pick_escalation_model_async(QWEN3_4B, INSTALLED, fits)) is QWEN25_CODER_14B
