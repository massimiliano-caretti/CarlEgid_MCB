"""
UNS-6, the Model Arena's small parts: the request's checks, its one context for both models and the blind draw; the
measurements of an answer (Ollama's own tok/s, the fallback for a stopped answer); the GPU sampler; the votes table
(one row per run, a vote replaced, wins per pair whatever the order and per model, the file closed after each call).
"""

from __future__ import annotations

import asyncio
import random

import pytest

from engine.llm.model_arena import turns
from engine.llm.model_arena.request import ArenaRequest, Refused, from_fields
from engine.llm.model_arena.votes import ArenaVotes
from tests.unit.llm.model_arena.fakes import gpu_probe


def test_the_request_checks_its_fields():
    asked = from_fields({"prompt": "hi", "model_a": "x", "model_b": "y", "temperature": None, "max_tokens": None})
    assert (asked.temperature, asked.max_tokens, asked.blind) == (0.7, 512, False)
    for wrong in ({"prompt": "  "}, {"prompt": "hi", "temperature": 3}, {"prompt": "hi", "max_tokens": 0},
                  {"prompt": "x" * 20_001}, {"prompt": "hi", "system": "s" * 8_001}):
        with pytest.raises(Refused) as refused:
            from_fields(wrong)
        assert refused.value.status == 400


def test_one_context_for_both_and_the_blind_draw():
    assert ArenaRequest("hi", "x", "y").context_tokens() == 4096
    assert ArenaRequest("p" * 30_000, "x", "y", max_tokens=4000).context_tokens() == 14336
    blind = ArenaRequest("hi", "x", "y", blind=True)
    draws = {(blind.drawn(random.Random(seed)).model_a) for seed in range(20)}
    assert draws == {"x", "y"}
    assert ArenaRequest("hi", "x", "y").drawn(random.Random(1)).model_a == "x"       # only in blind mode


def test_measurements_from_ollama_and_for_a_stopped_answer():
    final = {"eval_count": 50, "eval_duration": 1e9, "prompt_eval_count": 20, "load_duration": 2.5e9}
    numbers = turns.measurements(final, started=10.0, first=10.4, ended=12.0, pieces=50)
    assert numbers["tokens_per_s"] == 50.0 and numbers["ttft_ms"] == 400 and numbers["load_ms"] == 2500
    stopped = turns.measurements({}, started=0.0, first=1.0, ended=3.0, pieces=10)
    assert stopped["tokens_per_s"] == 5.0 and stopped["output_tokens"] == 10 and stopped["load_ms"] is None
    assert turns.measurements({}, 0.0, None, 1.0, 0)["ttft_ms"] is None


def test_the_gpu_sampler_keeps_the_peak_and_probes_once_without_a_gpu():
    async def go(probe):
        async with turns.VramSampler(probe, 0.001) as sampler:
            await asyncio.sleep(0.02)
        return sampler

    peak = asyncio.run(go(gpu_probe([1000, 7000, 3000])))
    assert peak.numbers() == {"gpu_peak_mb": 7000, "gpu_total_mb": 8192}
    calls = []

    async def no_gpu():
        calls.append(1)
        return type("NoGpu", (), {"available": False})()

    assert asyncio.run(go(no_gpu)).numbers() == {} and len(calls) == 2                # before and after, no loop


def test_votes_and_the_wins_per_pair_and_per_model(tmp_path):
    store = ArenaVotes(tmp_path / "votes.sqlite3")
    assert store.wins() == {"pairs": [], "models": []} and not store.path.exists()
    for run_id, a, b in (("r1", "x", "y"), ("r2", "y", "x"), ("r3", "x", "y"), ("r4", "x", "z"), ("r5", "x", "y")):
        store.save_run(run_id, a, b, False, {"a": {}, "b": {}})
    store.vote("r1", "a")                     # x wins
    store.vote("r2", "a")                     # y wins (y was A)
    store.vote("r3", "b")
    store.vote("r3", "tie")                   # replaced: a tie
    store.vote("r4", "a")
    assert store.vote("missing", "a") is None
    with pytest.raises(ValueError):
        store.vote("r1", "both")
    wins = store.wins()
    assert wins["pairs"][0] == {"first": "x", "second": "y", "first_wins": 1, "second_wins": 1, "ties": 1, "votes": 3}
    assert wins["pairs"][1]["first_wins"] == 1 and wins["pairs"][1]["votes"] == 1
    x = next(model for model in wins["models"] if model["name"] == "x")
    assert (x["wins"], x["losses"], x["ties"], x["votes"]) == (2, 1, 1, 4) and x["win_rate"] == 0.625
    assert wins["models"][0]["name"] == "x"
