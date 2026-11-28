"""
The causal-LM loss of the fine-tuning worker without the full token x vocabulary logits (I213 A1).

The plain path (HF `model(**inputs, labels=...)`) builds the logits of every token at once, casts them to fp32 and
keeps them (and their gradient) for the backward: tokens x vocab x ~10 bytes, often the largest single tensor of a
LoRA run (a 4096-token batch of a 152k-vocabulary model: ~6 GB). Here the LM head runs over CHUNKS of tokens (and,
optionally, tiles of the vocabulary with an online log-sum-exp), the loss and the gradients of the head's input
(and of its weight / bias when they are trained) are computed chunk by chunk in the forward, so only one chunk of
logits is ever alive. The numerics are those of the plain path: logits in the model's dtype, then fp32, the same
log-softmax, the same reduction (mean over the labelled tokens, or the sum / num_items_in_batch of the Trainer's
gradient accumulation); tests/unit/domains/science/mlresearch/training/test_lora_loss.py checks the equality.

Models whose head is not a plain linear layer (final logit soft-capping, logit scaling) keep the plain path:
`supports_chunked_loss` says why.
"""

from __future__ import annotations

import math
from typing import Any

import torch
import torch.nn.functional as F

from lora_memory import chunk_tokens                 # one rule for the plan and the loss

IGNORE = -100
# config attributes that change the logits after the head: the chunked loss does not replicate them
LOGIT_TRANSFORMS = ("final_logit_softcapping", "logit_scale", "logits_scaling", "output_multiplier_scale")


# --------------------------------------------------------------------------- #
# Which models
# --------------------------------------------------------------------------- #

def supports_chunked_loss(model: Any) -> tuple[bool, str]:
    """(usable, reason when not) for an HF causal LM, PEFT-wrapped or not."""
    base = unwrap(model)
    config = getattr(base, "config", None)
    text = getattr(config, "text_config", None) or config
    for name in LOGIT_TRANSFORMS:
        value = getattr(text, name, None)
        if value not in (None, 0, 1, 1.0, False):
            return False, f"the model's {name}={value} changes the logits after the head"
    head = base.get_output_embeddings() if hasattr(base, "get_output_embeddings") else None
    if not isinstance(head, torch.nn.Linear):
        return False, "the output head is not a plain linear layer"
    if decoder_of(base) is None:
        return False, "the decoder below the head was not found"
    return True, ""


# --------------------------------------------------------------------------- #
# The chunked linear + cross-entropy
# --------------------------------------------------------------------------- #

def _logits(hidden: torch.Tensor, weight: torch.Tensor, bias: torch.Tensor | None) -> torch.Tensor:
    return F.linear(hidden, weight, bias).float()


class _ChunkedLinearCrossEntropy(torch.autograd.Function):
    """sum over labelled tokens of -log softmax(h W^T + b)[y], times `scale`; gradients made in the forward."""

    @staticmethod
    def forward(ctx, hidden, weight, bias, labels, chunk, vocab_tile, scale):    # noqa: D401 - autograd API
        rows = hidden.shape[0]
        need_hidden, need_weight = hidden.requires_grad, weight.requires_grad
        need_bias = bias is not None and bias.requires_grad
        grad_hidden = torch.zeros_like(hidden) if need_hidden else None
        grad_weight = torch.zeros(weight.shape, dtype=torch.float32, device=weight.device) if need_weight else None
        grad_bias = torch.zeros(bias.shape, dtype=torch.float32, device=bias.device) if need_bias else None
        total = torch.zeros((), dtype=torch.float32, device=hidden.device)
        vocab = weight.shape[0]
        tile = vocab if not vocab_tile or vocab_tile >= vocab else int(vocab_tile)
        grads = need_hidden or need_weight or need_bias
        for start in range(0, rows, chunk):
            h, y = hidden[start:start + chunk], labels[start:start + chunk]
            valid = y != IGNORE
            if not bool(valid.any()):
                continue
            target = torch.where(valid, y, torch.zeros_like(y))
            if tile == vocab:
                logits = _logits(h, weight, bias)
                lse = torch.logsumexp(logits, dim=-1)
                picked = logits.gather(1, target[:, None]).squeeze(1)
            else:                                                   # online log-sum-exp over vocabulary tiles
                running_max = torch.full((h.shape[0],), -math.inf, dtype=torch.float32, device=h.device)
                running_sum = torch.zeros_like(running_max)
                picked = torch.zeros_like(running_max)
                for low in range(0, vocab, tile):
                    part = _logits(h, weight[low:low + tile], None if bias is None else bias[low:low + tile])
                    new_max = torch.maximum(running_max, part.max(dim=-1).values)
                    running_sum = running_sum * torch.exp(running_max - new_max) + \
                        torch.exp(part - new_max[:, None]).sum(dim=-1)
                    running_max = new_max
                    inside = (target >= low) & (target < low + part.shape[1])
                    index = (target - low).clamp(0, part.shape[1] - 1)
                    picked = torch.where(inside, part.gather(1, index[:, None]).squeeze(1), picked)
                lse = running_max + torch.log(running_sum)
            total += ((lse - picked) * valid).sum()
            if not grads:
                continue
            weight_rows = valid.to(torch.float32) * scale
            for low in range(0, vocab, tile):                       # d loss / d logits = (softmax - onehot) * scale
                if tile == vocab:
                    probabilities = torch.exp(logits - lse[:, None])
                else:
                    part = _logits(h, weight[low:low + tile], None if bias is None else bias[low:low + tile])
                    probabilities = torch.exp(part - lse[:, None])
                width = probabilities.shape[1]
                inside = valid & (target >= low) & (target < low + width)
                rows_in = inside.nonzero(as_tuple=True)[0]
                probabilities[rows_in, target[rows_in] - low] -= 1.0
                probabilities *= weight_rows[:, None]
                grad = probabilities.to(h.dtype)
                if need_hidden:
                    grad_hidden[start:start + chunk] += grad @ weight[low:low + width]
                if need_weight:
                    grad_weight[low:low + width] += probabilities.t() @ h.float()
                if need_bias:
                    grad_bias[low:low + width] += probabilities.sum(dim=0)
        ctx.save_for_backward(*(t if t is not None else torch.empty(0) for t in (grad_hidden, grad_weight, grad_bias)))
        ctx.present = (need_hidden, need_weight, need_bias)
        ctx.dtypes = (weight.dtype, None if bias is None else bias.dtype)
        return total * scale

    @staticmethod
    def backward(ctx, grad_output):
        grad_hidden, grad_weight, grad_bias = ctx.saved_tensors
        need_hidden, need_weight, need_bias = ctx.present
        return (grad_hidden * grad_output.to(grad_hidden.dtype) if need_hidden else None,
                (grad_weight * grad_output).to(ctx.dtypes[0]) if need_weight else None,
                (grad_bias * grad_output).to(ctx.dtypes[1]) if need_bias else None,
                None, None, None, None)


def linear_cross_entropy(hidden: torch.Tensor, weight: torch.Tensor, labels: torch.Tensor,
                         bias: torch.Tensor | None = None, chunk: int = 0, vocab_tile: int = 0,
                         num_items_in_batch: int | torch.Tensor | None = None) -> torch.Tensor:
    """
    Cross-entropy of F.linear(hidden, weight, bias) against labels (IGNORE = not trained), never materialising more
    than `chunk` x `vocab_tile` logits. hidden [..., H], labels [...] (already aligned: no shift here). Mean over the
    labelled tokens, or sum / num_items_in_batch when given (the Trainer's gradient accumulation).
    """
    flat_hidden = hidden.reshape(-1, hidden.shape[-1])
    flat_labels = labels.reshape(-1).to(flat_hidden.device)
    if num_items_in_batch is not None:
        denominator = float(num_items_in_batch.item() if torch.is_tensor(num_items_in_batch) else num_items_in_batch)
    else:
        denominator = float((flat_labels != IGNORE).sum().item())
    scale = 1.0 / max(denominator, 1.0)
    chunk = int(chunk) or chunk_tokens(flat_hidden.shape[0], flat_hidden.shape[1], weight.shape[0])
    return _ChunkedLinearCrossEntropy.apply(flat_hidden, weight, bias, flat_labels, chunk, int(vocab_tile), scale)


# --------------------------------------------------------------------------- #
# The causal-LM loss of an HF model through it
# --------------------------------------------------------------------------- #

def unwrap(model: Any) -> Any:
    """The transformers model under a PEFT wrapper (LoRA layers stay injected in it)."""
    return model.get_base_model() if hasattr(model, "get_base_model") else model


def decoder_of(base: Any) -> Any:
    """The decoder stack that yields the head's input (LlamaModel, Qwen2Model, ...)."""
    for name in ("model", "transformer", "language_model"):
        inner = getattr(base, name, None)
        if isinstance(inner, torch.nn.Module) and inner is not base:
            return inner
    return None


def shifted_labels(labels: torch.Tensor) -> torch.Tensor:
    """Token t is trained to predict token t+1: labels moved one to the left, IGNORE at the end of each row."""
    return F.pad(labels[..., 1:], (0, 1), value=IGNORE)


def causal_lm_loss(model: Any, inputs: dict, chunk: int = 0, vocab_tile: int = 0,
                   num_items_in_batch: int | torch.Tensor | None = None) -> torch.Tensor:
    """The loss `model(**inputs).loss` would give (labels in inputs), through the chunked head."""
    base = unwrap(model)
    decoder, head = decoder_of(base), base.get_output_embeddings()
    arguments = {k: v for k, v in inputs.items() if k in ("input_ids", "attention_mask", "position_ids",
                                                          "inputs_embeds") and v is not None}
    hidden = decoder(**arguments, use_cache=False).last_hidden_state
    return linear_cross_entropy(hidden, head.weight, shifted_labels(inputs["labels"]), head.bias, chunk, vocab_tile,
                                num_items_in_batch)
