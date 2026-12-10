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

PC-5.1 (lora_techniques.py, each OFF by default; off, the path above is unchanged byte for byte):
  compact  only the LABELLED rows go through the head and the loss (gathered by index, the gradient scattered back);
           prompt and padding rows never touch the head's GEMMs. Same loss and gradients (their terms were 0).
  precise  the loss past the "softmax cliff": with m the row's max, d = z_t - m and R the sum of exp(z_j - m) over
           the OTHER columns, loss = softplus(log R - d) and the target column of the gradient p_t - 1 =
           expm1(-loss), exact where lse - z_t and exp(z_t - lse) - 1 round to 0 in fp32 (a lead over ~16.6 nats);
           on CUDA under autocast the head's GEMM writes fp32 logits from 16-bit inputs (no bf16 rounding first).
"""

from __future__ import annotations

import math
from typing import Any

import torch
import torch.nn.functional as F

from lora_memory import chunk_tokens                 # one rule for the plan and the loss

IGNORE = -100
COMPACT, PRECISE = False, False       # PC-5.1: set once per run by lora_techniques.py (configure)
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

def configure(compact: bool = False, precise: bool = False) -> None:
    """PC-5.1: the run's techniques for every later call (both off: the path of before)."""
    global COMPACT, PRECISE
    COMPACT, PRECISE = bool(compact), bool(precise)


def _logits(hidden: torch.Tensor, weight: torch.Tensor, bias: torch.Tensor | None) -> torch.Tensor:
    return F.linear(hidden, weight, bias).float()


def _wide_logits(hidden: torch.Tensor, weight: torch.Tensor, bias: torch.Tensor | None) -> torch.Tensor:
    """precise: fp32 logits straight out of a 16-bit GEMM where the device has it (CUDA under autocast), else the
    plain logits (fp32 inputs already give fp32 logits)."""
    if not (hidden.is_cuda and torch.is_autocast_enabled("cuda")):
        return _logits(hidden, weight, bias)
    dtype = torch.get_autocast_dtype("cuda")
    try:
        with torch.autocast("cuda", enabled=False):
            out = torch.mm(hidden.to(dtype), weight.to(dtype).t(), out_dtype=torch.float32)
    except (TypeError, RuntimeError, NotImplementedError):          # an older torch: the plain path
        return _logits(hidden, weight, bias)
    return out if bias is None else out + bias.float()


def _precise_rows(h, weight, bias, target, tile, logits_of):
    """(lse, loss per row, the logits when one tile holds the vocabulary): the sum R of the OTHER columns kept apart
    from the target's own term, online over the vocabulary tiles, all in fp32."""
    vocab = weight.shape[0]
    best = torch.full((h.shape[0],), -math.inf, dtype=torch.float32, device=h.device)
    others, picked, logits = torch.zeros_like(best), torch.zeros_like(best), None
    for low in range(0, vocab, tile):
        part = logits_of(h, weight[low:low + tile], None if bias is None else bias[low:low + tile])
        logits = part if tile >= vocab else None
        inside = (target >= low) & (target < low + part.shape[1])
        index = (target - low).clamp(0, part.shape[1] - 1)[:, None]
        picked = torch.where(inside, part.gather(1, index).squeeze(1), picked)
        new = torch.maximum(best, part.max(dim=-1).values)
        terms = torch.exp(part - new[:, None])
        terms = terms.scatter(1, index, torch.where(inside[:, None], 0.0, terms.gather(1, index)))
        others = others * torch.exp(best - new) + terms.sum(dim=-1)
        best = new
    lead = picked - best                                            # d <= 0
    a = torch.log(others) - lead                                    # R = 0 (a single column): loss 0
    loss = a.clamp(min=0) + torch.log1p(torch.exp(-a.abs()))
    return best + torch.log(torch.exp(lead) + others), loss, logits


class _ChunkedLinearCrossEntropy(torch.autograd.Function):
    """sum over labelled tokens of -log softmax(h W^T + b)[y], times `scale`; gradients made in the forward."""

    @staticmethod
    def forward(ctx, hidden, weight, bias, labels, chunk, vocab_tile, scale, precise=False):   # noqa: D401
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
            if precise:                                             # PC-5.1: exact past the softmax cliff
                lse, row_loss, logits = _precise_rows(h, weight, bias, target, tile, _wide_logits)
                total += (row_loss * valid).sum()
            elif tile == vocab:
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
            if not precise:
                total += ((lse - picked) * valid).sum()
            if not grads:
                continue
            weight_rows = valid.to(torch.float32) * scale
            for low in range(0, vocab, tile):                       # d loss / d logits = (softmax - onehot) * scale
                if tile == vocab:
                    probabilities = torch.exp(logits - lse[:, None])
                else:
                    part = (_wide_logits if precise else _logits)(h, weight[low:low + tile],
                                                                  None if bias is None else bias[low:low + tile])
                    probabilities = torch.exp(part - lse[:, None])
                width = probabilities.shape[1]
                inside = valid & (target >= low) & (target < low + width)
                rows_in = inside.nonzero(as_tuple=True)[0]
                if precise:                                         # p_t - 1 = expm1(-loss), never rounded to 0
                    probabilities[rows_in, target[rows_in] - low] = torch.expm1(-row_loss[rows_in])
                else:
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
                None, None, None, None, None)


def linear_cross_entropy(hidden: torch.Tensor, weight: torch.Tensor, labels: torch.Tensor,
                         bias: torch.Tensor | None = None, chunk: int = 0, vocab_tile: int = 0,
                         num_items_in_batch: int | torch.Tensor | None = None, compact: bool | None = None,
                         precise: bool | None = None) -> torch.Tensor:
    """
    Cross-entropy of F.linear(hidden, weight, bias) against labels (IGNORE = not trained), never materialising more
    than `chunk` x `vocab_tile` logits. hidden [..., H], labels [...] (already aligned: no shift here). Mean over the
    labelled tokens, or sum / num_items_in_batch when given (the Trainer's gradient accumulation).
    compact / precise (PC-5.1): None = the run's choice (configure), both off by default.
    """
    compact = COMPACT if compact is None else compact
    precise = PRECISE if precise is None else precise
    flat_hidden = hidden.reshape(-1, hidden.shape[-1])
    flat_labels = labels.reshape(-1).to(flat_hidden.device)
    if num_items_in_batch is not None:
        denominator = float(num_items_in_batch.item() if torch.is_tensor(num_items_in_batch) else num_items_in_batch)
    else:
        denominator = float((flat_labels != IGNORE).sum().item())
    scale = 1.0 / max(denominator, 1.0)
    chunk = int(chunk) or chunk_tokens(flat_hidden.shape[0], flat_hidden.shape[1], weight.shape[0])
    if not (compact or precise):
        return _ChunkedLinearCrossEntropy.apply(flat_hidden, weight, bias, flat_labels, chunk, int(vocab_tile), scale)
    if compact:                     # the labelled rows only; autograd scatters their gradient back (zeros elsewhere)
        index = (flat_labels != IGNORE).nonzero(as_tuple=True)[0]
        flat_hidden, flat_labels = flat_hidden.index_select(0, index), flat_labels.index_select(0, index)
    return _ChunkedLinearCrossEntropy.apply(flat_hidden, weight, bias, flat_labels, chunk, int(vocab_tile), scale,
                                            bool(precise))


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
