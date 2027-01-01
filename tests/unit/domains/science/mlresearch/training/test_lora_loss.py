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


# --------------------------------------------------------------------------- #
# PC-5.1 (lora_techniques.py): the compacted rows and the precise loss, both off by default
# --------------------------------------------------------------------------- #

def reference64(h, w, b, labels):
    """The mean loss in float64 without cancellation: log1p of the others' sum relative to the target's term."""
    logits = F.linear(h, w, b)
    valid = labels != -100
    target = labels.clamp(min=0)[:, None]
    others = torch.exp(logits - logits.gather(1, target)).scatter(1, target, 0.0).sum(1)
    return (torch.log1p(others) * valid).sum() / valid.sum().clamp(min=1)


def as64(*tensors_):
    return [None if t is None else t.detach().double().requires_grad_(True) for t in tensors_]


def test_off_is_the_default_and_configure_sets_the_run_s_choice():
    h, w, b, labels = tensors()
    assert (loss.COMPACT, loss.PRECISE) == (False, False)
    before = loss.linear_cross_entropy(h, w, labels, b, chunk=7)
    explicit = loss.linear_cross_entropy(h, w, labels, b, chunk=7, compact=False, precise=False)
    assert torch.equal(before, explicit)
    try:
        loss.configure(compact=True)
        assert torch.equal(loss.linear_cross_entropy(h, w, labels, b, chunk=7),
                           loss.linear_cross_entropy(h, w, labels, b, chunk=7, compact=True))
    finally:
        loss.configure()
    assert (loss.COMPACT, loss.PRECISE) == (False, False)


@pytest.mark.parametrize("chunk", [1, 7, 64])
@pytest.mark.parametrize("tile", [0, 7])
def test_compacted_rows_give_the_loss_and_gradients_of_before(chunk, tile):
    """Every row's term is the same; only the order of the fp32 sums over rows changes (chunks hold other rows)."""
    h, w, b, labels = tensors()
    labels[::2] = -100                                                 # half the rows never reach the head
    before = loss.linear_cross_entropy(h, w, labels, b, chunk=chunk, vocab_tile=tile)
    compact = loss.linear_cross_entropy(h, w, labels, b, chunk=chunk, vocab_tile=tile, compact=True)
    tolerance = 1e-6
    assert abs(before.item() - compact.item()) <= tolerance * max(1.0, abs(before.item()))
    for expected, got in zip(grads(before, (h, w, b)), grads(compact, (h, w, b))):
        assert torch.allclose(expected, got, atol=tolerance, rtol=tolerance)
    nothing = loss.linear_cross_entropy(h, w, torch.full_like(labels, -100), b, compact=True)
    assert nothing.item() == 0.0 and all(bool((g == 0).all()) for g in grads(nothing, (h, w, b)))


@pytest.mark.parametrize("tile", [0, 7])
@pytest.mark.parametrize("compact", [False, True])
def test_the_precise_loss_equals_a_float64_reference(tile, compact):
    h, w, b, labels = tensors()
    precise = loss.linear_cross_entropy(h, w, labels, b, chunk=5, vocab_tile=tile, precise=True, compact=compact)
    h64, w64, b64 = as64(h, w, b)
    exact = reference64(h64, w64, b64, labels)
    assert abs(precise.item() - exact.item()) <= 1e-6 * abs(exact.item())
    for expected, got in zip(grads(exact, (h64, w64, b64)), grads(precise, (h, w, b))):
        assert torch.allclose(expected.float(), got, atol=1e-6, rtol=1e-5)
    nothing = loss.linear_cross_entropy(h, w, torch.full_like(labels, -100), b, precise=True)
    assert nothing.item() == 0.0 and all(bool((g == 0).all()) for g in grads(nothing, (h, w, b)))


@pytest.mark.parametrize("lead", [12.0, 20.0, 30.0])
@pytest.mark.parametrize("tile", [0, 16])
def test_past_the_softmax_cliff_the_precise_loss_keeps_a_confident_token_s_loss_and_gradient(lead, tile):
    vocab = 64
    generator = torch.Generator().manual_seed(int(lead))
    h = torch.randn(8, vocab, generator=generator)                     # identity head: the logits are h itself
    labels = torch.arange(8) * 7
    h[torch.arange(8), labels] = h.max(dim=1).values + lead            # the target leads every other logit
    h.requires_grad_(True)
    w = torch.eye(vocab)
    plain = loss.linear_cross_entropy(h, w, labels, vocab_tile=tile)
    precise = loss.linear_cross_entropy(h, w, labels, vocab_tile=tile, precise=True)
    (h64,) = as64(h)
    exact = reference64(h64, w.double(), None, labels)
    (exact_grad,) = grads(exact, (h64,))
    (precise_grad,) = grads(precise, (h,))
    rows = torch.arange(8)
    assert abs(precise.item() - exact.item()) <= 1e-5 * exact.item()
    assert torch.allclose(precise_grad[rows, labels].double(), exact_grad[rows, labels], rtol=1e-5, atol=0)
    if lead >= 20:                                                     # the path of before rounds both to 0
        assert plain.item() == 0.0 and bool((grads(plain, (h,))[0][rows, labels] == 0).all())
