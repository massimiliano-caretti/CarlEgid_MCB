"""
Selective recomputation (scripts/training/lora_recompute.py, I213 A2): only the last N decoder layers keep their
activations, and the gradients equal those of full recomputation and of none (tiny model, CPU). The plan side
(lora_memory.layers_without_recompute, recompute_plan) is pure arithmetic. The model part needs torch +
transformers; the offload by layer (carlegid_kernels/offload.py) moves real tensors only with CUDA.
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


QWEN3_1_7B = SimpleNamespace(params_b=1.72, n_layers=28, hidden=2048, vocab=151936)


@pytest.mark.parametrize("extra", [0, 30, 100, 250, 600, 1500, 3000, 10 ** 6])
def test_the_offload_by_budget_keeps_more_layers_moves_only_what_does_not_fit_and_fits(extra):
    model, own = QWEN3_1_7B, "carlegid_triton"
    need = memory.estimate_mb(model, "4bit", 1024, 2, 16, True, backend=own)
    budget = need + extra
    alone = memory.layers_without_recompute(model, 1024, 2, need, budget, own)
    assert memory.recompute_plan(model, 1024, 2, need, budget, own, offload=False) == (alone, 0)
    kept, moved = memory.recompute_plan(model, 1024, 2, need, budget, own, offload=True)
    assert kept >= alone and kept >= 1                     # short of VRAM, some layers are still kept
    assert 0 <= moved <= memory.offloadable(model.n_layers, kept) <= model.n_layers - kept   # never a kept layer
    if kept == model.n_layers:
        assert moved == 0
    estimate = memory.estimate_mb(model, "4bit", 1024, 2, 16, True, kept, backend=own, offload_layers=moved)
    room = (budget - need) * memory.RECOMPUTE_MARGIN
    assert estimate - need <= room + 1                     # what is kept fits once the inputs are in RAM
    if moved:                                              # and one input fewer in RAM would not
        assert memory.estimate_mb(model, "4bit", 1024, 2, 16, True, kept, backend=own,
                                  offload_layers=moved - 1) - need > room - 1
    if kept < model.n_layers:                              # one layer more does not fit even with all moved
        most = memory.offloadable(model.n_layers, kept + 1)
        assert memory.estimate_mb(model, "4bit", 1024, 2, 16, True, kept + 1, backend=own,
                                  offload_layers=most) - need > room


def test_the_offload_never_takes_the_last_layer_and_its_floor_moves_all_the_others():
    assert memory.offloadable(28, 0) == 27 and memory.offloadable(28, 1) == 27 and memory.offloadable(28, 28) == 0
    tiny_room = SimpleNamespace(params_b=1.72, n_layers=28, hidden=2048, vocab=151936)
    need = memory.estimate_mb(tiny_room, "4bit", 1024, 2, 16, True, backend="carlegid_triton")
    wide = SimpleNamespace(params_b=1.72, n_layers=4, hidden=2048, vocab=151936)   # 4 inputs < 1 kept layer
    assert memory.recompute_plan(wide, 1024, 2, need, need, "carlegid_triton", offload=True) == (0, 3)
    assert memory.estimate_mb(tiny_room, "4bit", 1024, 2, 16, True, 0, backend="carlegid_triton",
                              offload_layers=99) == memory.estimate_mb(tiny_room, "4bit", 1024, 2, 16, True, 0,
                                                                       backend="carlegid_triton", offload_layers=27)


def test_the_plan_offloads_by_budget_only_when_switched_on_and_only_for_carlegid_triton(monkeypatch):
    trainer = importlib.import_module("train_lora")
    backends = importlib.import_module("lora_backends")
    gpu = trainer.HardwareFacts(vendor="nvidia", gpus=[trainer.GpuFacts("GPU", 8192, 4400, 8.6, True)], ram_mb=32000,
                                backend="cuda")
    env = trainer.EnvFacts("/env/bin/python", {"torch": "2.11.0", "transformers": "5.15.0", "peft": "0.21.2",
                                               "accelerate": "1.15.0", "bitsandbytes": "0.50.2", "triton": "3.6.0"})
    facts = trainer.ModelFacts(path="/m", params_b=1.72, n_layers=28, hidden=2048, vocab=151936, context_length=40960)
    data = trainer.DatasetFacts(train=200, validation=20, p95_tokens=1000, max_tokens=2000)
    def plan(name):
        return trainer.plan_training(gpu, env, facts, data, options=backends.TrainingOptions(backend=name,
                                                                                            recompute="auto"))
    default = plan("carlegid_triton")                      # measured as a tie: off by default
    assert memory.OFFLOAD_BY_BUDGET is False and default.ok and default.offload_layers == 0
    monkeypatch.setattr(trainer, "OFFLOAD_BY_BUDGET", True)
    own, other = plan("carlegid_triton"), plan("carlegid")
    assert own.full_layers > default.full_layers
    assert own.ok and other.ok and (own.seq_len, own.batch_size) == (other.seq_len, other.batch_size)
    assert own.offload_layers > 0 and other.offload_layers == 0 and own.estimated_mb <= own.budget_mb
    alone = memory.layers_without_recompute(facts, own.seq_len, own.batch_size,
                                            memory.estimate_mb(facts, "4bit", own.seq_len, own.batch_size, 16, True),
                                            own.budget_mb, "carlegid_triton")
    assert own.full_layers > alone
    assert "layer inputs in RAM" in trainer.format_plan(own, gpu, env, facts, data)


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


def test_kept_layers_pause_the_offload_and_an_out_of_memory_retreat_undoes_both():
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny
    recompute = importlib.import_module("lora_recompute")

    model = tiny.model("llama", vocab=64, layers=4).train()
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.carlegid_kernels = ["cross_entropy", "offload"]
    assert recompute.keep_layers(model, 3) == 3 and model.carlegid_kernels == ["cross_entropy"]
    params = list(model.parameters())
    ids = torch.randint(0, 64, (2, 12), generator=torch.Generator().manual_seed(1))
    model(input_ids=ids, labels=ids).loss.backward()                  # a window half accumulated
    assert recompute.retreat(model, params)
    assert all(recompute.recomputed(model)) and model.carlegid_kernels == ["cross_entropy", "offload"]
    assert all(p.grad is None for p in params)
    assert not recompute.retreat(model, params)                       # nothing left to give back: a real error
    plain = tiny.model("llama", vocab=64, layers=4).train()
    plain.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    plain.carlegid_kernels = ["offload"]
    assert recompute.keep_layers(plain, 0) == 0 and plain.carlegid_kernels == ["offload"]   # none kept: offload stays


def test_the_offload_follows_the_plan_by_layer_and_the_retreat_goes_to_its_floor():
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny
    recompute = importlib.import_module("lora_recompute")

    model = tiny.model("llama", vocab=64, layers=6).train()
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.carlegid_kernels = ["cross_entropy", "offload"]
    plan = lambda: model.model.carlegid_offload_plan                     # noqa: E731
    assert recompute.keep_layers(model, 2, 3) == 2 and recompute.offloaded_layers(model) == 3
    assert plan().moved == [True, True, True, False, False, False] and not plan().outside
    assert model.carlegid_kernels == ["cross_entropy", "offload"]
    assert recompute.keep_layers(model, 2, 99) == 2 and plan().moved == [True] * 4 + [False] * 2   # never a kept one
    assert recompute.keep_layers(model, 0, None) == 0 and plan().moved == [True] * 5 + [False] and plan().outside
    assert recompute.keep_layers(model, 6, None) == 6 and model.carlegid_kernels == ["cross_entropy"]   # paused
    params = list(model.parameters())
    ids = torch.randint(0, 64, (2, 12), generator=torch.Generator().manual_seed(1))
    model(input_ids=ids, labels=ids).loss.backward()
    assert recompute.retreat(model, params) and all(recompute.recomputed(model))
    assert model.carlegid_kernels == ["cross_entropy", "offload"] and recompute.offloaded_layers(model) == 5
    assert plan().moved[-1] is False and all(p.grad is None for p in params)
    assert not recompute.retreat(model, params)                       # the floor: the error is real
    assert recompute.keep_layers(model, 0, 2) == 0 and recompute.offloaded_layers(model) == 2
    assert recompute.retreat(model, params) and recompute.offloaded_layers(model) == 5   # inputs left to move
    plain = tiny.model("llama", vocab=64, layers=4).train()            # no offload applied: nothing to follow
    plain.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    assert recompute.keep_layers(plain, 2, 1) == 2 and recompute.offloaded_layers(plain) == 0
    assert not hasattr(plain.model, "carlegid_offload_plan")


def test_only_the_planned_layer_inputs_move_and_the_gradients_are_unchanged():
    torch = pytest.importorskip("torch")
    pytest.importorskip("peft")
    if not torch.cuda.is_available():
        pytest.skip("the offload moves GPU tensors")
    from peft import LoraConfig, get_peft_model

    from tests.support import tiny_causal_lm as tiny
    recompute = importlib.import_module("lora_recompute")
    offload = importlib.import_module("carlegid_kernels.offload")
    patch = importlib.import_module("carlegid_kernels.patch")

    def build():
        model = tiny.model("llama", vocab=97, hidden=64, layers=6, seed=1)
        model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules="all-linear", lora_dropout=0.0))
        for name, param in model.named_parameters():
            if "lora_B" in name:
                torch.nn.init.normal_(param, std=0.02, generator=torch.Generator().manual_seed(len(name)))
        model = model.to("cuda")
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
        return model

    ids = torch.randint(1, 97, (3, 23), generator=torch.Generator().manual_seed(5)).cuda()
    batch = {"input_ids": ids, "labels": ids.clone(), "attention_mask": torch.ones_like(ids)}

    def step(model):
        loss = patch.causal_lm_loss(model, batch)
        loss.backward()
        return float(loss.detach()), {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}

    reference = build()
    patch.apply(reference, ["cross_entropy"])
    truth_loss, truth = step(reference)
    for keep, moved, layers_moved, outside in ((0, None, [0, 1, 2, 3, 4], True), (2, 3, [0, 1, 2], False),
                                               (3, 0, [], False)):
        model = build()
        patch.apply(model, ["cross_entropy", "offload"])
        recompute.keep_layers(model, keep, moved)
        inputs = {}

        def record(module, args, index):
            inputs.setdefault(index, args[0])
        for index, layer in enumerate(recompute.decoder_layers(model)):
            layer.register_forward_pre_hook(lambda module, args, index=index: record(module, args, index))
        packed = []
        original, before = offload.offloaded._pack, offload.MIN_BYTES

        def spy(self, tensor):
            result = original(self, tensor)
            if isinstance(result, tuple):
                packed.append(tensor)
            return result
        offload.offloaded._pack, offload.MIN_BYTES = spy, 1024           # the tiny model's tensors count too
        try:
            loss, grads = step(model)
        finally:
            offload.offloaded._pack, offload.MIN_BYTES = original, before
        assert sorted(i for i, t in inputs.items() if any(t is p for p in packed)) == layers_moved
        others = [p for p in packed if not any(p is t for t in inputs.values())]
        assert bool(others) == outside                                   # the head's tensors: only with none kept
        assert loss == pytest.approx(truth_loss, abs=1e-6)
        for name, grad in truth.items():
            torch.testing.assert_close(grads[name], grad, atol=1e-6, rtol=1e-5)


def test_out_of_memory_errors_of_torch_and_triton_are_recognised():
    recompute = importlib.import_module("lora_recompute")
    OutOfMemoryError = type("OutOfMemoryError", (RuntimeError,), {})
    assert recompute.out_of_memory(OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB"))
    assert recompute.out_of_memory(RuntimeError("Triton Error [CUDA]: out of memory"))
    assert not recompute.out_of_memory(RuntimeError("expected scalar type BFloat16 but found Float"))
