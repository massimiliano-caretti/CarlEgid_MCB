"""
The chunked cross-entropy of the fine-tuning worker (scripts/training/lora_loss.py, I213 A1) against the plain loss:
the value and every gradient within 1e-5 on the CPU, over token chunks and vocabulary tiles, with ignored labels,
a bias, the Trainer's num_items_in_batch; then through tiny Llama / Qwen2 models with and without a PEFT LoRA adapter.
Needs torch + transformers (+ peft): the training Python; skipped elsewhere.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")
F = torch.nn.functional

from tests.support import tiny_causal_lm as tiny               # noqa: E402
from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
loss = importlib.import_module("lora_loss")
memory = importlib.import_module("lora_memory")

TOLERANCE = 1e-5


def tensors(rows=37, hidden=16, vocab=50, bias=True, seed=0):
    generator = torch.Generator().manual_seed(seed)
    h = torch.randn(rows, hidden, generator=generator, requires_grad=True)
    w = torch.randn(vocab, hidden, generator=generator, requires_grad=True)
    b = torch.randn(vocab, generator=generator, requires_grad=True) if bias else None
    labels = torch.randint(0, vocab, (rows,), generator=generator)
    labels[::5] = -100
    return h, w, b, labels


def grads(value, inputs):
    return torch.autograd.grad(value, [t for t in inputs if t is not None])


@pytest.mark.parametrize("chunk", [1, 7, 64])
@pytest.mark.parametrize("tile", [0, 7, 50])
def test_value_and_gradients_equal_the_full_loss(chunk, tile):
    h, w, b, labels = tensors()
    reference = F.cross_entropy(F.linear(h, w, b), labels, ignore_index=-100)
    chunked = loss.linear_cross_entropy(h, w, labels, b, chunk=chunk, vocab_tile=tile)
    assert abs(reference.item() - chunked.item()) <= TOLERANCE * max(1.0, abs(reference.item()))
    for expected, got in zip(grads(reference, (h, w, b)), grads(chunked, (h, w, b))):
        assert torch.allclose(expected, got, atol=TOLERANCE, rtol=TOLERANCE)


def test_sum_over_num_items_in_batch_as_the_trainer_accumulates():
    h, w, _, labels = tensors(bias=False)
    reference = F.cross_entropy(F.linear(h, w), labels, ignore_index=-100, reduction="sum") / 100
    chunked = loss.linear_cross_entropy(h, w, labels, chunk=5, num_items_in_batch=torch.tensor(100))
    assert abs(reference.item() - chunked.item()) <= TOLERANCE
    for expected, got in zip(grads(reference, (h, w)), grads(chunked, (h, w))):
        assert torch.allclose(expected, got, atol=TOLERANCE)


def test_a_frozen_head_gets_no_gradient_and_all_ignored_is_zero():
    h, w, _, labels = tensors(bias=False)
    w.requires_grad_(False)
    value = loss.linear_cross_entropy(h, w, labels, chunk=4)
    (grad_h,) = torch.autograd.grad(value, [h])
    reference = F.cross_entropy(F.linear(h, w), labels, ignore_index=-100)
    assert torch.allclose(grad_h, torch.autograd.grad(reference, [h])[0], atol=TOLERANCE)
    nothing = loss.linear_cross_entropy(h, w, torch.full_like(labels, -100), chunk=4)
    assert nothing.item() == 0.0


def test_the_chunk_rule_bounds_the_logits_and_is_shared_with_the_plan():
    assert loss.chunk_tokens is memory.chunk_tokens
    size = memory.chunk_tokens(8192, 3584, 151936)
    assert size & (size - 1) == 0 and size * 151936 <= 2 * 8192 * 3584
    assert memory.chunk_tokens(10, 4096, 1000) == 10                   # never larger than the batch


def batch(vocab, seed=0):
    generator = torch.Generator().manual_seed(seed)
    ids = torch.randint(0, vocab, (2, 19), generator=generator)
    labels = ids.clone()
    labels[:, :6] = -100
    return {"input_ids": ids, "labels": labels, "attention_mask": torch.ones_like(ids)}


@pytest.mark.parametrize("kind", ["llama", "qwen2"])
def test_the_model_loss_and_its_gradients_equal_the_hf_loss(kind):
    model = tiny.model(kind, vocab=300).train()
    inputs = batch(300)
    reference = model(**inputs).loss
    expected = torch.autograd.grad(reference, list(model.parameters()))
    chunked = loss.causal_lm_loss(model, inputs, chunk=5)
    got = torch.autograd.grad(chunked, list(model.parameters()))
    assert abs(reference.item() - chunked.item()) <= TOLERANCE
    assert all(torch.allclose(a, b, atol=TOLERANCE) for a, b in zip(expected, got))
    assert loss.supports_chunked_loss(model) == (True, "")


def test_through_a_peft_lora_adapter_with_the_trainer_reduction():
    peft = pytest.importorskip("peft")
    model = peft.get_peft_model(tiny.model("llama", vocab=300),
                                peft.LoraConfig(r=4, lora_alpha=8, target_modules="all-linear", lora_dropout=0.0))
    trained = [p for p in model.parameters() if p.requires_grad]
    inputs = batch(300, seed=3)
    items = int((inputs["labels"][:, 1:] != -100).sum()) + 7           # as if the step had more micro-batches
    reference = model(**inputs, num_items_in_batch=items).loss
    chunked = loss.causal_lm_loss(model, inputs, num_items_in_batch=items)
    assert abs(reference.item() - chunked.item()) <= TOLERANCE
    for a, b in zip(torch.autograd.grad(reference, trained), torch.autograd.grad(chunked, trained)):
        assert torch.allclose(a, b, atol=TOLERANCE)


def test_heads_that_change_the_logits_keep_the_plain_path():
    model = tiny.model("llama", vocab=64)
    model.config.final_logit_softcapping = 30.0
    usable, reason = loss.supports_chunked_loss(model)
    assert not usable and "final_logit_softcapping" in reason
