"""
One step under a real deadline writes at most a share of the time left (agent.step_output_cap,
engine/agents/loop/step_output_cap.py). Night trial 2026-12-20 v2/18 (docs/research/2026-12-21-ca0-new3arm-forensics.md):
one qwen3.5:9b step wrote 7,833 tokens of a tool call Ollama does not stream, and the 300 s budget ended inside it.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import step_output_cap

NINE_B = SimpleNamespace(name="qwen3.5:9b", parameter_size="9.0B", size_bytes=6_900_000_000)
BIG = SimpleNamespace(name="qwen3.6:35b-a3b", parameter_size="35B", size_bytes=22_000_000_000)


class Budget:
    def __init__(self, left: float, source: str = "request", gen_tps: float = 0.0):
        self.left, self.budget_source, self.budget_s, self.gen_tps = left, source, 300.0, gen_tps

    def remaining(self):
        return self.left

    def speeds(self):
        return SimpleNamespace(gen_tps=self.gen_tps) if self.gen_tps else None


def loop_with(budget=None, model=NINE_B, mode="auto", share=0.6, written=743, seconds=24.06):
    events = []
    agent = SimpleNamespace(step_output_cap=mode, step_output_time_share=share)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _config=SimpleNamespace(model=model), strategy_budget=budget, output_tokens=written,
                           eval_seconds=seconds, _trace=SimpleNamespace(event=lambda *a, **k: events.append(a))), events


def test_v2_18_step_is_capped_to_its_share_of_the_time_left():
    loop, events = loop_with(Budget(265.5))
    options = step_output_cap.apply(loop, {"num_ctx": 40960})
    assert options["num_predict"] == int(265.5 * 0.6 * 743 / 24.06) and events      # ~4,900 tokens, not 7,833
    assert options["num_ctx"] == 40960


def test_a_long_legit_write_keeps_its_room():
    # v2/13 step 2: 4,622 tokens at ~290 s left, ~33 tokens/s (the stored speed: nothing measured in the turn yet)
    loop, _ = loop_with(Budget(290.0, gen_tps=33.0), written=82, seconds=2.4)
    assert step_output_cap.apply(loop, {})["num_predict"] > 4622 / 0.85


def test_nothing_changes_without_a_deadline_a_speed_or_on_a_large_model_in_auto():
    options = {"num_ctx": 32768}
    for loop, _ in (loop_with(None), loop_with(Budget(200.0, source="soft")), loop_with(Budget(200.0), model=BIG),
                    loop_with(Budget(200.0), mode="off"), loop_with(Budget(200.0), written=50, seconds=1.0)):
        assert step_output_cap.apply(loop, options) is options


def test_a_smaller_limit_already_set_stays_and_the_floor_holds():
    loop, _ = loop_with(Budget(265.5))
    small = {"num_predict": 600}
    assert step_output_cap.apply(loop, small) is small
    late, _ = loop_with(Budget(45.0))                                               # 60% would be 833 tokens
    assert step_output_cap.apply(late, {})["num_predict"] == step_output_cap.FLOOR_TOKENS


def test_the_floor_never_outlasts_the_time_left_and_a_call_that_fits_is_not_cut():
    rate = 743 / 24.06
    for left in (0.0, 2.0, 5.0, 10.0, 20.0, 34.0, 60.0, 300.0):
        cap = step_output_cap.apply(loop_with(Budget(left))[0], {})["num_predict"]
        assert cap <= max(step_output_cap.LEAST_TOKENS, left * rate)
        fits = min(step_output_cap.FLOOR_TOKENS, int((left - 3) * rate))            # what the turn can still use
        assert cap >= fits
    last, events = loop_with(Budget(10.0))
    assert step_output_cap.apply(last, {})["num_predict"] == int(7.0 * rate) and events      # was 1,024: 33 s of writing


def test_on_covers_a_large_model_too():
    loop, _ = loop_with(Budget(100.0), model=BIG, mode="on")
    assert step_output_cap.apply(loop, {})["num_predict"] == int(100.0 * 0.6 * 743 / 24.06)
