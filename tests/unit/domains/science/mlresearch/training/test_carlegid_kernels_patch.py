"""
Switching CarlEgid's kernels on in a model (scripts/training/carlegid_kernels/patch.py, TRK-1): on tiny Llama /
Qwen2 models, PEFT-wrapped, the patched model's loss (through the fused head) and its LoRA gradients equal the
unpatched model's; the kernels a family does not support are not applied; the registry is torch-free. On the CPU
the kernels run their PyTorch fallbacks; with a CUDA GPU and Triton the same comparison runs the Triton kernels.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")
pytest.importorskip("peft")

from tests.support import tiny_causal_lm as tiny               # noqa: E402
from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
patch = importlib.import_module("carlegid_kernels.patch")
registry = importlib.import_module("carlegid_kernels.registry")
runtime = importlib.import_module("carlegid_kernels.runtime")
DEVICES = ["cpu"] + (["cuda"] if runtime.triton is not None and torch.cuda.is_available() else [])
ALL = list(registry.NAMES)
UNQUANTISED = [name for name in ALL if not name.startswith("qlora")   # test_carlegid_kernels_qlora.py
               and name != "dequant_cache"                          # the cache needs the qlora steps
               and name != "qk_norm_rope"                           # Qwen3 only: test_carlegid_qk_norm_rope.py
               and (name != "offload" or torch.cuda.is_available())]  # activation offload needs a CUDA device


def adapted(kind, device):
    from peft import LoraConfig, get_peft_model
    model = tiny.model(kind, vocab=97, hidden=64, layers=2, seed=1)
    model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, target_modules="all-linear", lora_dropout=0.0))
    for name, param in model.named_parameters():
        if "lora_B" in name:
            torch.nn.init.normal_(param, std=0.02, generator=torch.Generator().manual_seed(len(name)))
    return model.to(device)


def inputs(device, lengths=(23, 23)):
    """Right-padded rows of these lengths (pad id 0, labels IGNORE on the prompt and the padding)."""
    generator = torch.Generator().manual_seed(5)
    width = max(lengths)
    ids = torch.randint(1, 97, (len(lengths), width), generator=generator)
    mask = (torch.arange(width)[None] < torch.tensor(lengths)[:, None]).long()
    ids = ids * mask
    labels = ids.clone()
    labels[:, :7] = -100
    labels[mask == 0] = -100
    return {"input_ids": ids.to(device), "labels": labels.to(device), "attention_mask": mask.to(device)}


@pytest.fixture(autouse=True)
def rope_restored(monkeypatch):
    """The rope kernel replaces a module function of transformers: put back after each test."""
    for name in ("llama", "qwen2"):
        module = importlib.import_module(f"transformers.models.{name}.modeling_{name}")
        monkeypatch.setattr(module, "apply_rotary_pos_emb", module.apply_rotary_pos_emb)


def loss_and_grads(model, batch, fused):
    loss = patch.causal_lm_loss(model, batch) if fused else model(**batch).loss
    loss.backward()
    return float(loss), {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("kind", ["llama", "qwen2"])
@pytest.mark.parametrize("lengths", [(23, 23), (23, 11, 17)])
def test_the_patched_model_trains_like_the_plain_one(kind, device, lengths):
    batch = inputs(device, lengths)
    plain_loss, plain_grads = loss_and_grads(adapted(kind, device), batch, fused=False)
    model = adapted(kind, device)
    assert sorted(patch.apply(model, ALL)) == sorted(UNQUANTISED)
    ours_loss, ours_grads = loss_and_grads(model, batch, fused=True)
    assert ours_loss == pytest.approx(plain_loss, abs=1e-4)
    assert plain_grads.keys() == ours_grads.keys() and plain_grads
    for name, grad in plain_grads.items():
        torch.testing.assert_close(ours_grads[name], grad, atol=1e-4, rtol=1e-3)


@pytest.mark.parametrize("device", DEVICES)
def test_a_left_padded_batch_is_not_packed_and_still_exact(device):
    batch = inputs(device, (23, 15))
    batch = {k: v.flip(-1) for k, v in batch.items()}            # padding first
    varlen = importlib.import_module("carlegid_kernels.varlen")
    assert varlen.pack(batch, batch["labels"]) is None
    plain_loss, _ = loss_and_grads(adapted("llama", device), batch, fused=False)
    model = adapted("llama", device)
    patch.apply(model, ["varlen"])
    ours_loss, _ = loss_and_grads(model, batch, fused=True)
    assert ours_loss == pytest.approx(plain_loss, abs=1e-4)


def test_packing_keeps_each_token_and_its_next_token_label():
    varlen = importlib.import_module("carlegid_kernels.varlen")
    batch = inputs("cpu", (5, 3))
    shifted = torch.nn.functional.pad(batch["labels"][:, 1:], (0, 1), value=-100)
    packed, labels = varlen.pack(batch, shifted)
    assert packed["input_ids"].tolist() == [batch["input_ids"][0, :5].tolist() + batch["input_ids"][1, :3].tolist()]
    assert packed["position_ids"].tolist() == [[0, 1, 2, 3, 4, 0, 1, 2]]
    assert packed["cu_seq_lens_q"].tolist() == [0, 5, 8] and packed["max_length_q"] == 5
    assert labels.tolist() == shifted[0, :5].tolist() + shifted[1, :3].tolist()


@pytest.mark.skipif(not torch.cuda.is_available(), reason="host syncs are a GPU matter")
def test_packing_reads_the_host_once():
    import warnings
    varlen = importlib.import_module("carlegid_kernels.varlen")
    batch = inputs("cuda", (23, 11, 17))
    shifted = torch.nn.functional.pad(batch["labels"][:, 1:], (0, 1), value=-100)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        torch.cuda.set_sync_debug_mode("warn")
        try:
            packed, labels = varlen.pack(batch, shifted)
        finally:
            torch.cuda.set_sync_debug_mode(0)
    assert sum("called a synchronizing" in str(w.message) for w in caught) == 1
    keep = batch["attention_mask"].reshape(-1).bool().cpu()
    assert packed["input_ids"][0].tolist() == batch["input_ids"].reshape(-1).cpu()[keep].tolist()
    assert labels.tolist() == shifted.reshape(-1).cpu()[keep].tolist()
    assert packed["cu_seq_lens_q"].tolist() == [0, 23, 34, 51] and packed["max_length_q"] == 23
    assert packed["attention_mask"].dim() == 4          # transformers takes it as is: no packed-sequence search


def test_other_families_are_left_alone():
    model = tiny.model("llama", vocab=97, hidden=32)
    model.config.model_type = "gemma"                          # (1 + w) norms, another activation: not covered
    assert patch.apply(model, ALL) == []


def test_the_registry_lists_only_measured_kernels_as_kept():
    assert set(registry.kept()) <= set(registry.NAMES)
    for name in registry.NAMES:
        assert registry.KERNELS[name]["measured"], f"{name}: the measurement that decided it"
    assert "geglu" in registry.NOT_BUILT and "Qwen3-1.7B" in registry.NOT_BUILT["geglu"]
    assert not set(registry.NOT_BUILT) & set(registry.NAMES)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="the variable-length kernel needs a GPU")
def test_the_variable_length_kernel_equals_attention_example_by_example():
    varlen = importlib.import_module("carlegid_kernels.varlen")
    generator = torch.Generator(device="cuda").manual_seed(2)
    lengths = [37, 64, 5]
    starts = torch.tensor([0, 37, 101, 106], dtype=torch.int32, device="cuda")
    q, k, v = (torch.randn(106, heads, 64, device="cuda", dtype=torch.bfloat16, generator=generator)
               for heads in (8, 2, 2))
    grads = []
    for kernel in (varlen.packed_attention, varlen._per_example):
        leaves = [t.clone().requires_grad_(True) for t in (q, k, v)]
        out = kernel(*leaves, starts, max(lengths), 0.125) if kernel is varlen.packed_attention else \
            kernel(*leaves, starts, 0.125)
        (out.float() * torch.linspace(-1, 1, 64, device="cuda")).sum().backward()
        grads.append([out.float()] + [t.grad.float() for t in leaves])
    for ours, reference in zip(*grads):
        torch.testing.assert_close(ours, reference, atol=float(reference.abs().max()) * 2e-2, rtol=0)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="offloading moves GPU tensors")
def test_offloaded_activations_give_the_same_loss_and_gradients():
    offload = importlib.import_module("carlegid_kernels.offload")
    batch = inputs("cuda", (23, 11, 17))
    plain = adapted("llama", "cuda")
    plain.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    plain_loss, plain_grads = loss_and_grads(plain, batch, fused=False)
    model = adapted("llama", "cuda")
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    assert "offload" in patch.apply(model, ["offload", "cross_entropy"])
    moved = []
    keep = offload.offloaded._pack
    def spy(self, tensor):
        packed = keep(self, tensor)
        moved.append(isinstance(packed, tuple))
        return packed
    offload.offloaded._pack = spy
    try:
        offload.MIN_BYTES, before = 1024, offload.MIN_BYTES
        ours_loss, ours_grads = loss_and_grads(model, batch, fused=True)
    finally:
        offload.offloaded._pack, offload.MIN_BYTES = keep, before
    assert any(moved)                                           # some activations did go to the CPU
    assert ours_loss == pytest.approx(plain_loss, abs=1e-4)
    for name, grad in plain_grads.items():
        torch.testing.assert_close(ours_grads[name], grad, atol=1e-4, rtol=1e-3)
