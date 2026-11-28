"""
Padding-free packing for the fine-tuning worker (I213 A3), torch-free except `flatten`.

Examples are grouped into bins of at most a token budget (first fit by decreasing length, deterministic), and one
bin is ONE row: the examples one after the other, no padding, position ids restarting at 0 for each example, the
first label of each example IGNORE (the last token of the previous example never learns to predict it). Attention
never crosses examples: transformers >= 4.53 derives a block-diagonal causal mask from position ids that restart
when no attention mask is passed (masking_utils.find_packed_sequence_indices for eager / sdpa / flex; the varlen
kernels of FlashAttention read the same position ids). `boundary_aware` checks that the installed transformers
does it; without it the worker keeps padded batches grouped by length (`length_grouped`), never a packed row whose
examples could see each other. The test (tests/unit/domains/science/mlresearch/training/test_lora_packing.py) runs
a tiny model and compares the logits of a packed row with those of each example alone.
"""

from __future__ import annotations

import random
from typing import Any

IGNORE = -100
PACKING_SINCE = (4, 53)                    # transformers: packed sequences detected from the position ids


def _version(text: str | None) -> tuple[int, ...]:
    parts = []
    for piece in str(text or "").split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def packing_supported(transformers_version: str | None) -> bool:
    """The planning side's answer (from the installed version, nothing imported)."""
    return transformers_version is not None and _version(transformers_version) >= PACKING_SINCE


def boundary_aware() -> bool:                                       # pragma: no cover - the worker's own check
    """The worker side's answer: the installed transformers builds document masks from position ids."""
    try:
        from transformers.masking_utils import find_packed_sequence_indices  # noqa: F401
    except ImportError:
        return False
    return True


# --------------------------------------------------------------------------- #
# Grouping
# --------------------------------------------------------------------------- #

def pack(lengths: list[int], budget: int) -> list[list[int]]:
    """Indices grouped into bins of at most `budget` tokens (an example longer than it gets a bin of its own)."""
    order = sorted(range(len(lengths)), key=lambda i: (-lengths[i], i))
    bins: list[list[int]] = []
    room: list[int] = []
    for index in order:
        size = lengths[index]
        for slot, left in enumerate(room):
            if size <= left:
                bins[slot].append(index)
                room[slot] -= size
                break
        else:
            bins.append([index])
            room.append(budget - size)
    return [sorted(group) for group in bins]


def length_grouped(lengths: list[int], batch_size: int, seed: int = 0) -> list[list[int]]:
    """The fallback: padded batches of similar lengths (less padding), the batches in a seeded random order."""
    order = sorted(range(len(lengths)), key=lambda i: (lengths[i], i))
    batches = [order[start:start + batch_size] for start in range(0, len(order), max(1, batch_size))]
    random.Random(seed).shuffle(batches)
    return batches


def packed_items(items: list[dict], budget: int) -> list[dict]:
    """The encoded examples (input_ids + labels) as bins: {"examples": [item, ...]} for the collator."""
    groups = pack([len(item["input_ids"]) for item in items], budget)
    return [{"examples": [items[index] for index in group]} for group in groups]


# --------------------------------------------------------------------------- #
# The packed row
# --------------------------------------------------------------------------- #

def flat_row(examples: list[dict]) -> dict[str, list[int]]:
    """input_ids / labels / position_ids of the examples as one row (plain lists)."""
    ids, labels, positions = [], [], []
    for example in examples:
        tokens = list(example["input_ids"])
        marks = list(example["labels"])
        if marks:
            marks[0] = IGNORE
        ids += tokens
        labels += marks
        positions += list(range(len(tokens)))
    return {"input_ids": ids, "labels": labels, "position_ids": positions}


def flatten(batch: list[dict]) -> dict[str, Any]:                  # needs torch (the worker's collator)
    """The collator of packed bins: one row per bin, no attention mask (the position ids carry the boundaries)."""
    import torch

    row = flat_row([example for item in batch for example in item["examples"]])
    return {key: torch.tensor([value]) for key, value in row.items()}
