"""
RSN-M4, the learned chooser on the turn (engine/agents/reasoning/ranker/choose.py, switch reasoning.method_ranker):
off nothing runs and nothing is recorded; on, the saved winner may exchange the slot's method hint for another
admissible one or withdraw it for a confident silence (the displaced one recorded as suppressed); every missing input,
mismatch, bad file, error or timeout keeps D, today's deterministic choice, with the reason recorded; an embedding is
read only from the turn's cache (never an embed call). The weights here are written by hand: what is tested is the
integration, not a learned gain.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import slot
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.methods.library import version
from engine.agents.reasoning.ranker import challengers, choose, weights
from engine.llm.backends import embedding_prompts
from engine.llm.residency.embedding_cache import EmbeddingCache

SERVICE = {"entities": ["service", "records API", "keys"], "objective": {"sense": "min", "of": "record requests"},
           "relations": [{"kind": "depends_on", "between": ["service", "records API"]}],
           "variables": [{"name": "batch", "domain": "set"}],
           "constraints": [{"kind": "capacity", "text": "the bulk endpoint takes at most 200 keys per call"}],
           "properties": ["batchable", "repeated_inputs", "immutable_inputs"]}
REQUEST = "The service is slow: it requests thousands of records, many with the same key."
MODEL, EMBEDDER = "qwen3.5:9b", "embedder"
PREFER_REUSE = {"id=reuse_by_key@1*property=repeated_inputs": 2.0}
PREFER_SILENCE = {"kind=silence*property=repeated_inputs": 3.0}


def payload(model: dict | None = None, winner: str = "logistic", **changes) -> dict:
    model = model if model is not None else challengers.Logistic(PREFER_REUSE).payload()
    data = {"format": weights.WEIGHTS_FORMAT, "contract_version": 1, "feature_version": 1,
            "library_versions": [version()], "primary_models": [MODEL], "data_digest": "", "winner": winner,
            "margin": 0.0, "embedding_dim": 0, "models": {winner: model}, "report": {}}
    return weights.sealed({**data, **changes})


def hard_loop(tmp_path, ranker: bool = True, data: dict | None = None, cache: EmbeddingCache | None = None):
    if data is not None:
        weights.save(tmp_path / weights.FILE, data)
    reasoning = SimpleNamespace(problem_structure=True, method_hints=True, method_ranker=ranker)
    settings = SimpleNamespace(reasoning=reasoning, paths=SimpleNamespace(data_dir=str(tmp_path)),
                               memory=SimpleNamespace(embedding_model=EMBEDDER))

    async def embed(*_args, **_kwargs):
        raise AssertionError("the ranker never asks for an embedding")
    ollama = SimpleNamespace(embedding_cache=cache or EmbeddingCache(), embed=embed)
    return SimpleNamespace(intent=IntentContract(goal="speed up the service"), _trace=None, _request_text=REQUEST,
                           _config=SimpleNamespace(model=SimpleNamespace(name=MODEL)),
                           _services=SimpleNamespace(settings=settings, ollama=ollama, database=None))


def run(loop):
    return reasoning_turn.after_contract(loop, {"structure": json.dumps(SERVICE)})


# --------------------------------------------------------------------------- #
# Off, and the choice
# --------------------------------------------------------------------------- #

def test_off_nothing_runs_and_the_turn_is_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(choose, "apply_turn", lambda *a, **k: pytest.fail("the ranker ran with its switch off"))
    loop = hard_loop(tmp_path, ranker=False, data=payload())
    exposure = run(loop)
    assert exposure.chosen == "bin_packing@1" and exposure.ranker == {} and "ranker" not in exposure.item_ms
    assert reasoning_turn.after_contract(loop, {}) is None


def test_on_the_winner_exchanges_the_method_and_records_what_it_displaced(tmp_path):
    off = hard_loop(tmp_path / "off", ranker=False)
    run(off)
    loop = hard_loop(tmp_path, data=payload())
    exposure = run(loop)
    assert exposure.hint_source == slot.METHOD and exposure.chosen == "reuse_by_key@1"
    assert exposure.suppressed == {slot.METHOD: "bin_packing@1"} and "reuse" in loop.intent.hint.lower()
    assert exposure.ranker["default"] == "method:bin_packing@1" and exposure.ranker["choice"] == "method:reuse_by_key@1"
    assert exposure.ranker["fallback"] == "" and exposure.ranker["winner"] == "logistic"
    assert exposure.ranker["ms"] < choose.BUDGET_MS and exposure.item_ms["ranker"] == exposure.ranker["ms"]
    assert loop.intent.note().count(slot.PREFIX) == 1
    assert loop.intent.note().rsplit("\n", 1)[0] == off.intent.note().rsplit("\n", 1)[0]   # only the slot's line
    print(f"\nRSN-M4 on the turn (load cached, choose, exchange): {exposure.ranker['ms']:.3f} ms")


def test_a_confident_silence_withdraws_only_the_optional_hint(tmp_path):
    loop = hard_loop(tmp_path, data=payload(challengers.Logistic(PREFER_SILENCE).payload()))
    exposure = run(loop)
    assert loop.intent.hint == "" and not exposure.hint_sent and exposure.chosen == "" and exposure.hint_tokens == 0
    assert exposure.suppressed == {slot.METHOD: "bin_packing@1"} and exposure.ranker["choice"] == "silence"
    assert exposure.hint_delivered is None and exposure.structure_status == "valid"


def test_a_small_winning_margin_keeps_d(tmp_path):
    exposure = run(hard_loop(tmp_path, data=payload(margin=5.0)))
    assert exposure.chosen == "bin_packing@1" and exposure.ranker["choice"] == exposure.ranker["default"]


# --------------------------------------------------------------------------- #
# Every fallback keeps D
# --------------------------------------------------------------------------- #

FALLBACKS = {
    "no weights": None,
    "digest does not match": {**payload(), "margin": 1.0},
    "another format or feature contract": payload(contract_version=2),
    "method library version": payload(library_versions=["17 cards 000000000000"]),
    "structure feature version": payload(feature_version=2),
    "main model not trained on": payload(primary_models=["another:7b"]),
    "fixed": payload(challengers.Fixed().payload(), winner="fixed"),
}


@pytest.mark.parametrize("reason", sorted(FALLBACKS))
def test_a_missing_or_mismatched_input_keeps_d(reason, tmp_path):
    loop = hard_loop(tmp_path, data=FALLBACKS[reason])
    exposure = run(loop)
    assert exposure.chosen == "bin_packing@1" and exposure.suppressed == {} and "bin_packing" in loop.intent.hint
    assert exposure.ranker["choice"] == exposure.ranker["default"]
    assert reason == "fixed" or reason in exposure.ranker["fallback"], exposure.ranker


def test_a_timeout_an_error_or_a_slot_it_does_not_rank_keeps_d(tmp_path, monkeypatch):
    loop = hard_loop(tmp_path, data=payload())
    monkeypatch.setattr(choose, "BUDGET_MS", -1.0)
    exposure = run(loop)
    assert exposure.chosen == "bin_packing@1" and exposure.ranker["fallback"].startswith("timeout")
    monkeypatch.setattr(choose, "BUDGET_MS", 5.0)
    monkeypatch.setattr(challengers.Logistic, "choose", lambda *a: 1 / 0)
    exposure = run(hard_loop(tmp_path / "error", data=payload()))
    assert exposure.chosen == "bin_packing@1" and exposure.ranker["fallback"] == "error (ZeroDivisionError)"
    held = hard_loop(tmp_path / "held", data=payload())
    exposure = run(held)
    exposure.hint_source = slot.SIMULATION                     # a computed source holds the slot: never touched
    hint = held.intent.hint
    assert choose.apply_turn(held, exposure)["fallback"] == "slot held by simulation" and held.intent.hint == hint


# --------------------------------------------------------------------------- #
# The embedding: cache-only
# --------------------------------------------------------------------------- #

def embedding_payload(dim: int = 4) -> dict:
    index = {"kind=method": 0}
    mlp = challengers.Mlp(index, [[0.0] * 64 for _ in range(1 + dim)], [0.0] * 64, [0.0] * 64, dim)
    return payload(mlp.payload(), winner="mlp", embedding_dim=dim)


def test_an_embedding_is_read_from_the_cache_only_and_a_miss_keeps_d(tmp_path):
    exposure = run(hard_loop(tmp_path, data=embedding_payload()))
    assert exposure.ranker["fallback"] == "request embedding not cached" and exposure.chosen == "bin_packing@1"
    cache = EmbeddingCache()
    cache.store(EMBEDDER, [embedding_prompts.query_text(EMBEDDER, REQUEST)], [[0.1, 0.2, 0.3, 0.4]])
    exposure = run(hard_loop(tmp_path / "hit", data=embedding_payload(), cache=cache))
    assert exposure.ranker["fallback"] == "" and exposure.ranker["winner"] == "mlp"
    assert cache.stats()["hits"] == 0 and cache.stats()["misses"] == 0          # peek: no counter touched
    wrong = EmbeddingCache()
    wrong.store(EMBEDDER, [embedding_prompts.query_text(EMBEDDER, REQUEST)], [[0.1, 0.2]])
    exposure = run(hard_loop(tmp_path / "dim", data=embedding_payload(), cache=wrong))
    assert exposure.ranker["fallback"] == "request embedding not cached"
