"""
Selective recomputation (scripts/training/lora_recompute.py, I213 A2): only the last N decoder layers keep their
activations, and the gradients equal those of full recomputation and of none (tiny model, CPU). The plan side
(lora_memory.layers_without_recompute) is pure arithmetic. The model part needs torch + transformers.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
memory = importlib.import_module("lora_memory")


def test_the_plan_keeps_only_the_layers_the_room_holds():
    model = SimpleNamespace(params_b=1.5, n_layers=28, hidden=1536, vocab=151936)
    need = memory.estimate_mb(model, "none", 2048, 1, 16, chunked=True)
    assert memory.layers_without_recompute(model, 2048, 1, need, need) == 0
    some = memory.layers_without_recompute(model, 2048, 1, need, need + 1000)
    assert 0 < some < model.n_layers
    assert memory.estimate_mb(model, "none", 2048, 1, 16, True, some) <= need + 1000
    assert memory.layers_without_recompute(model, 2048, 1, need, need + 10 ** 6) == model.n_layers


def test_gradients_equal_with_all_some_or_no_layers_recomputed():
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny
    recompute = importlib.import_module("lora_recompute")

    ids = torch.randint(0, 64, (2, 12), generator=torch.Generator().manual_seed(1))
    results = []
    for keep in (None, 0, 2, 4):
        model = tiny.model("llama", vocab=64, layers=4).train()
        if keep is not None:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
            assert recompute.selective_recompute(model, keep) == keep
            assert recompute.recomputed(model) == [i < 4 - keep for i in range(4)]
        loss = model(input_ids=ids, labels=ids).loss
        results.append(torch.autograd.grad(loss, list(model.parameters())))
    for other in results[1:]:
        assert all(torch.allclose(a, b, atol=1e-6) for a, b in zip(results[0], other))
