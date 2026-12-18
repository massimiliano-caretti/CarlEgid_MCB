"""
The total time of a turn per engine and the choice between them (engine/llm/engines/total_time.py, RT-6), pure, on
synthetic calibration data shaped like the owner's runtime study (2026-12-18, Qwen3.5 9B): Ollama holding the model
answers 50-100 written tokens first; from about 400 tokens llama.cpp answers first even when it must load.

The figures are synthetic (no GPU here): Ollama 40 tok/s, llama.cpp 90 tok/s (its twin with a draft), a cold load of
3 s, Ollama's release 1 s, a prompt of 2000 tokens of which 200 are new. RT-10 measures the real ones.
"""

from __future__ import annotations

import pytest

from engine.llm.engines import ENGINES, LLAMACPP, OLLAMA
from engine.llm.engines import total_time as tt

SLOW = tt.Speeds(ttft_s=0.30, decode_tps=40.0, prompt_tps=1500.0, load_s=2.5)
FAST = tt.Speeds(ttft_s=0.25, decode_tps=90.0, prompt_tps=2500.0, load_s=3.0)
STUDY = [(50, OLLAMA), (100, OLLAMA), (400, "other"), (1000, "other"), (4000, "other")]


def work(tokens, task=tt.CHAT, turns=1, calls=1, prompt=2000, fresh=200):
    return tt.Workload(task=task, prompt_tokens=prompt, fresh_tokens=fresh, output_tokens=tokens, calls=calls,
                       turns=turns)


def pick(tokens, other=LLAMACPP, resident=OLLAMA, task=tt.CHAT, turns=1, age=None, health=None):
    """Ollama (SLOW) holds the model and served the chat's last turn; `other` (FAST) must load."""
    load = work(tokens, task, turns)
    held = tt.estimate(resident, SLOW, load, tt.State(warm=True, prefix=True), health)
    cold = tt.estimate(other, FAST, load, tt.State(release={resident: tt.RELEASE_S[resident]}))
    return tt.decide([held, cold], today=OLLAMA, incumbent=resident, task=task, incumbent_age_s=age), held, cold


# ------------------------------------------------------------------ the study's table
@pytest.mark.parametrize("tokens,winner", STUDY)
def test_the_studys_table(tokens, winner):
    verdict, held, cold = pick(tokens)
    assert verdict.engine == (OLLAMA if winner == OLLAMA else LLAMACPP), (tokens, held, cold)


@pytest.mark.parametrize("other", [engine for engine in ENGINES if engine != OLLAMA])
@pytest.mark.parametrize("tokens,winner", STUDY)
def test_the_table_holds_for_every_engine_that_loads(other, tokens, winner):
    verdict, _, _ = pick(tokens, other=other)
    assert verdict.engine == (OLLAMA if winner == OLLAMA else other)


@pytest.mark.parametrize("resident", [engine for engine in ENGINES if engine != LLAMACPP])
def test_short_answers_stay_and_long_ones_move_whoever_holds_the_gpu(resident):
    assert pick(50, resident=resident)[0].engine == resident
    assert pick(4000, resident=resident)[0].engine == LLAMACPP


def test_every_part_is_counted():
    load = work(400)
    cold = tt.estimate(LLAMACPP, FAST, load, tt.State(release={OLLAMA: 1.0}, queue_s=0.5))
    assert cold.release_s == 1.0 and cold.load_s == 3.0 and cold.queue_s == 0.5 and cold.first_s == 0.0
    assert cold.prompt_s == pytest.approx(2000 / 2500) and cold.generation_s == pytest.approx(399 / 90)
    assert cold.this_turn_s == pytest.approx(0.5 + 1.0 + 3.0 + 0.8 + 399 / 90)
    warm = tt.estimate(OLLAMA, SLOW, load, tt.State(warm=True))           # warm, but not the chat's prefix
    assert warm.prompt_s == pytest.approx(2000 / 1500) and warm.first_s == 0.30 and warm.load_s == 0.0
    cached = tt.estimate(OLLAMA, SLOW, load, tt.State(warm=True, prefix=True))
    assert cached.prompt_s == pytest.approx(200 / 1500)
    assert set(cold.to_dict()) >= {"engine", "per_turn_s", "this_turn_s", "load_s", "release_s", "generation_s"}


def test_a_tool_loop_pays_a_first_token_per_call():
    one = tt.estimate(OLLAMA, SLOW, work(400), tt.State(warm=True))
    five = tt.estimate(OLLAMA, SLOW, work(400, calls=5), tt.State(warm=True))
    assert five.generation_s - one.generation_s == pytest.approx(4 * 0.30)


def test_the_prompt_decides_too():
    """A long prompt read slowly by the resident engine and quickly by the other (no prefix cache: a new chat)."""
    load = tt.Workload(prompt_tokens=30000, fresh_tokens=30000, output_tokens=100)
    slow_reader = tt.Speeds(ttft_s=0.3, decode_tps=40.0, prompt_tps=500.0, load_s=2.5)
    held = tt.estimate(OLLAMA, slow_reader, load, tt.State(warm=True))
    cold = tt.estimate(LLAMACPP, FAST, load, tt.State(release={OLLAMA: 1.0}))
    assert tt.decide([held, cold], today=OLLAMA, incumbent=OLLAMA).engine == LLAMACPP


# ------------------------------------------------------------------ amortised load, hysteresis, residency
def test_a_chat_with_history_amortises_the_load():
    """At 300 tokens one turn does not pay llama.cpp's load; three turns of the same chat do."""
    assert pick(300, turns=1)[0].engine == OLLAMA
    assert pick(300, turns=3)[0].engine == LLAMACPP


def test_no_ping_pong_within_the_hysteresis():
    """llama.cpp holds the model; Ollama would be a hair faster for this turn: it stays."""
    load = work(120, prompt=200, fresh=200)
    held = tt.estimate(LLAMACPP, tt.Speeds(ttft_s=0.25, decode_tps=38.0, prompt_tps=2500.0, load_s=3.0), load,
                       tt.State(warm=True, prefix=True))
    other = tt.estimate(OLLAMA, tt.Speeds(ttft_s=0.25, decode_tps=41.0, prompt_tps=2500.0, load_s=0.1), load,
                        tt.State(release={LLAMACPP: 0.0}))
    assert other.per_turn_s < held.per_turn_s
    verdict = tt.decide([held, other], today=OLLAMA, incumbent=LLAMACPP)
    assert verdict.engine == LLAMACPP and "hysteresis" in verdict.reason


def test_minimum_residency_unless_failing():
    verdict = pick(4000, age=30)[0]
    assert verdict.engine == OLLAMA and "minimum residency" in verdict.reason
    assert pick(4000, age=tt.MIN_RESIDENCY_S + 1)[0].engine == LLAMACPP
    failing = tt.Health(p_fail=0.6)
    assert pick(4000, age=30, health=failing)[0].engine == LLAMACPP


def test_an_agent_keeps_to_the_resident_model():
    assert pick(400, task=tt.CHAT)[0].engine == LLAMACPP
    verdict = pick(400, task=tt.AGENTS)[0]
    assert verdict.engine == OLLAMA and verdict.margin == tt.AGENT_HYSTERESIS
    assert pick(4000, task=tt.AGENTS)[0].engine == LLAMACPP          # a large gain still moves it


@pytest.mark.parametrize("task", tt.KINDS)
def test_every_task_kind_follows_its_size(task):
    assert pick(50, task=task)[0].engine == OLLAMA
    assert pick(4000, task=task)[0].engine == LLAMACPP


# ------------------------------------------------------------------ health
def test_a_failing_engine_pays_its_restarts_and_penalty():
    load = work(1000)
    healthy = tt.estimate(LLAMACPP, FAST, load, tt.State(release={OLLAMA: 1.0}))
    sick = tt.estimate(LLAMACPP, FAST, load, tt.State(release={OLLAMA: 1.0}), tt.Health(p_fail=0.4, penalty_s=10.0))
    assert sick.restarts_s > 0 and sick.per_turn_s == pytest.approx(healthy.per_turn_s + sick.restarts_s + 10.0)
    held = tt.estimate(OLLAMA, SLOW, load, tt.State(warm=True, prefix=True))
    assert tt.decide([held, sick], today=OLLAMA, incumbent=OLLAMA).engine == OLLAMA


def test_an_anomalous_speed_replaces_the_calibrated_one():
    slow = tt.estimate(LLAMACPP, FAST, work(1000), tt.State(), tt.Health(decode_tps=20.0))
    assert slow.generation_s == pytest.approx(999 / 20.0) and "observed" in slow.notes[0]


def test_nothing_usable_is_todays_choice():
    blocked = tt.estimate(LLAMACPP, FAST, work(400), tt.State(blocked="held by another running turn"))
    unmeasured = tt.estimate("colibri", tt.Speeds(ttft_s=0, decode_tps=0), work(400), tt.State())
    verdict = tt.decide([blocked, unmeasured], today=OLLAMA)
    assert verdict.engine == OLLAMA and blocked.excluded and unmeasured.excluded == "no valid measure"


def test_ties_keep_today():
    load = work(400)
    one = tt.estimate(OLLAMA, SLOW, load, tt.State())
    two = tt.estimate(LLAMACPP, SLOW, load, tt.State())
    assert tt.decide([two, one], today=OLLAMA).engine == OLLAMA
