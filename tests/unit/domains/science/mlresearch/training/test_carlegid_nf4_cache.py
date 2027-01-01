"""
The one-launch NF4 dequantisation (scripts/training/carlegid_kernels/nf4.py) gives the same bits as bitsandbytes'
dequantize_4bit (torch.equal), nested (double-quantised scales) or flat, NF4 or FP4, every output dtype, into a slice
of a larger buffer too; without Triton or CUDA it is bitsandbytes' own call.
The cache of dequantised weights (dequant_cache.py): nothing before the first optimizer step, then the room the
measured memory leaves (free + held unused - in use - the step's reserved swing - a margin), shrunk at once for a longer step;
training with it gives exactly the losses and gradients of training without it (checkpointed or not); an
out-of-memory retreat gives the cache back first (and turns it off), the kept layers after.
"""

from __future__ import annotations

import importlib
import weakref

import pytest

torch = pytest.importorskip("torch")
bnb = pytest.importorskip("bitsandbytes")

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
nf4 = importlib.import_module("carlegid_kernels.nf4")
cache = importlib.import_module("carlegid_kernels.dequant_cache")
F = importlib.import_module("bitsandbytes.functional")
CUDA = torch.cuda.is_available()
MB = 1 << 20


@pytest.fixture(autouse=True)
def fresh_cache():
    cache.CACHE.reset()
    yield
    cache.CACHE.reset()


def quantise(shape, device, dtype=torch.bfloat16, nested=True, kind="nf4", blocksize=64, seed=0):
    generator = torch.Generator().manual_seed(seed)
    rows = torch.rand(shape[0], 1, generator=generator) * 10 + 1                      # scales far apart per row
    weight = (torch.randn(shape, generator=generator) * 0.05 * rows).to(device, dtype)
    return F.quantize_4bit(weight, blocksize=blocksize, quant_type=kind, compress_statistics=nested,
                           quant_storage=torch.uint8)


@pytest.mark.skipif(not CUDA, reason="the Triton kernel needs CUDA")
@pytest.mark.parametrize("shape", [(512, 2048), (1024, 192), (96, 6144), (7, 96), (333, 128)])
@pytest.mark.parametrize("nested", [True, False])
def test_the_kernel_gives_the_bits_of_bitsandbytes(shape, nested):
    for kind in ("nf4", "fp4"):
        for blocksize in (64, 128, 256):
            for dtype in (torch.bfloat16, torch.float16, torch.float32):
                packed, state = quantise(shape, "cuda", dtype, nested, kind, blocksize)
                assert nf4._fits(packed, state, None)
                expected = F.dequantize_4bit(packed, state)
                assert torch.equal(nf4.dequantize(packed, state), expected)
                wide = torch.full((shape[0] + 3, shape[1]), 7.0, dtype=dtype, device="cuda")
                nf4.dequantize(packed, state, out=wide[2:2 + shape[0]])      # a slice of a side-by-side buffer
                assert torch.equal(wide[2:2 + shape[0]], expected)
                assert bool((wide[:2] == 7).all()) and bool((wide[-1] == 7).all())


@pytest.mark.skipif(not CUDA, reason="the Triton kernel needs CUDA")
def test_the_kernel_reads_a_linear4bit_weight_as_the_model_loader_makes_it():
    layer = bnb.nn.Linear4bit(320, 448, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4",
                              compress_statistics=True)
    layer.weight = bnb.nn.Params4bit(torch.randn(448, 320) * 0.05, requires_grad=False, quant_type="nf4",
                                     compress_statistics=True)
    layer = layer.cuda()
    state = layer.weight.quant_state
    assert state.nested
    assert torch.equal(nf4.dequantize(layer.weight, state), F.dequantize_4bit(layer.weight, state))


@pytest.mark.parametrize("device", ["cpu"] + (["cuda"] if CUDA else []))
def test_without_triton_it_is_bitsandbytes_own_call(device, monkeypatch):
    monkeypatch.setenv("CARLEGID_KERNELS", "fallback")
    packed, state = quantise((64, 128), device)
    assert not nf4._fits(packed, state, None)
    assert torch.equal(nf4.dequantize(packed, state), F.dequantize_4bit(packed, state))


def test_the_cache_is_off_where_it_cannot_help():
    packed, state = quantise((64, 128), "cpu")
    cache.enable()
    assert torch.equal(cache.dense((packed,), (state,), torch.bfloat16, 5, torch.zeros(1)),
                       F.dequantize_4bit(packed, state))
    assert cache.stats()["entries"] == 0 and cache.CACHE.rest is None                # CPU: never measured


class FakeMemory:
    """torch.cuda's memory counters, set by the test."""

    def __init__(self, monkeypatch):
        self.free, self.total, self.reserved, self.allocated, self.peak = 6400 * MB, 8000 * MB, 0, 0, 0
        monkeypatch.setattr(torch.cuda, "mem_get_info", lambda device=None: (self.free, self.total))
        monkeypatch.setattr(torch.cuda, "memory_reserved", lambda device=None: self.reserved)
        monkeypatch.setattr(torch.cuda, "memory_allocated", lambda device=None: self.allocated)
        monkeypatch.setattr(torch.cuda, "max_memory_reserved", lambda device=None: self.peak)


def test_the_room_is_measured_after_the_first_optimizer_step_and_shrinks_for_a_longer_step(monkeypatch):
    memory = FakeMemory(monkeypatch)
    adapter = torch.zeros(4)
    memory.allocated = memory.reserved = 1000 * MB
    cache._step_start(2048, adapter, "cuda")                       # the first step: what is resident
    memory.peak = 2500 * MB                                        # its swing: 1500 MB
    cache._step_start(2048, adapter, "cuda")                       # no optimizer step yet: nothing decided
    assert cache.CACHE.swing is None and cache.CACHE.budget == 0
    adapter.add_(1)                                                # the optimizer moved the adapter
    memory.allocated = 1200 * MB                                   # + its moments
    cache._step_start(2048, adapter, "cuda")
    margin = max(cache.MARGIN_MB * MB, cache.MARGIN_SHARE * 8000 * MB)
    assert cache.CACHE.swing == 1500 * MB
    assert cache.CACHE.budget == int(6400 * MB + 1000 * MB - 1200 * MB - 1500 * MB - margin)
    # entries in: the oldest are kept when the room shrinks
    weights = [torch.zeros(1) for _ in range(3)]
    for weight in weights:
        setattr(weight, cache.ATTR, ((), torch.bfloat16, 0, torch.zeros(1)))
        cache.CACHE.owners.append((weakref.ref(weight), 1000 * MB))
    cache.CACHE.used = 3000 * MB
    memory.allocated = 4200 * MB                                   # the same 1200 MB without the cache
    budget = cache.CACHE.budget
    cache._step_start(4096, adapter, "cuda")                       # twice the tokens: twice the swing
    assert cache.CACHE.budget == budget - 1500 * MB < 3000 * MB
    assert cache.CACHE.used == 2000 * MB and [ref() for ref, _ in cache.CACHE.owners] == weights[:2]
    assert cache.ATTR in weights[1].__dict__ and cache.ATTR not in weights[2].__dict__
    memory.free = 0                                                # another program took the card
    cache._step_start(2048, adapter, "cuda")
    assert cache.CACHE.budget == 0 and cache.stats()["entries"] == 0 and cache.CACHE.used == 0


def test_an_out_of_memory_retreat_gives_the_cache_back_first_then_the_layers():
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny
    recompute = importlib.import_module("lora_recompute")
    model = tiny.model("llama", vocab=64, layers=4).train()
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    assert recompute.keep_layers(model, 2) == 2
    cache.enable()
    holder = torch.zeros(1)
    setattr(holder, cache.ATTR, ((), torch.bfloat16, 0, torch.zeros(1)))
    cache.CACHE.owners.append((weakref.ref(holder), 300 * MB))
    cache.CACHE.used = 300 * MB
    params = list(model.parameters())
    params[0].grad = torch.ones_like(params[0])
    assert recompute.retreat(model, params) == "cache"
    assert cache.stats() == {"on": False, "mb": 0, "peak_mb": 0, "budget_mb": 0, "entries": 0}
    assert cache.ATTR not in holder.__dict__ and params[0].grad is None
    assert not all(recompute.recomputed(model))                    # the layers are still kept
    assert recompute.retreat(model, params) == "layers" and all(recompute.recomputed(model))
    assert recompute.retreat(model, params) == ""


def tiny_quantised(kind):
    module = importlib.import_module("tests.unit.domains.science.mlresearch.training.test_carlegid_kernels_qlora")
    return module.quantised_model(kind, "cuda", dropout=0.1)


@pytest.mark.skipif(not CUDA, reason="the cache is CUDA only")
@pytest.mark.parametrize("kept", [0, 1, 2])
def test_training_with_the_cache_gives_exactly_the_same_steps(kept, monkeypatch):
    pytest.importorskip("peft")
    pytest.importorskip("transformers")
    patch = importlib.import_module("carlegid_kernels.patch")
    recompute = importlib.import_module("lora_recompute")
    monkeypatch.setattr(cache, "MARGIN_MB", 0)                     # a tiny model on a shared card
    monkeypatch.setattr(cache, "MARGIN_SHARE", 0.0)
    ids = torch.randint(0, 97, (2, 19), generator=torch.Generator().manual_seed(9)).cuda()
    batch = {"input_ids": ids, "labels": ids, "attention_mask": torch.ones_like(ids)}
    runs = []
    for names in (["qlora_qkv", "qlora_mlp", "qlora_linear"], ["qlora_qkv", "qlora_mlp", "qlora_linear",
                                                                  "dequant_cache"]):
        cache.CACHE.reset()
        model = tiny_quantised("qwen3")
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
        model.train()
        recompute.selective_recompute(model, kept)
        assert sorted(patch.apply(model, names)) == sorted(names)
        optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-2,
                                      fused=kept == 1)           # the Trainer's default: fused
        torch.manual_seed(31)
        steps = []
        for _ in range(4):
            with torch.autocast("cuda", dtype=torch.bfloat16):
                loss = model(**batch).loss
            loss.backward()
            steps.append((loss.detach().clone(), {n: p.grad.clone() for n, p in model.named_parameters()
                                                  if p.grad is not None}))
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
        runs.append((steps, {**cache.stats(), "bytes": cache.CACHE.used}))
    (plain, _), (cached, stats) = runs
    assert stats["on"] and stats["entries"] == 2 * 4 and stats["bytes"] > 0     # q/k/v, o, gate/up, down a layer
    for (loss, grads), (loss_c, grads_c) in zip(plain, cached):
        assert torch.equal(loss, loss_c)
        assert grads.keys() == grads_c.keys()
        assert all(torch.equal(grads[name], grads_c[name]) for name in grads)
