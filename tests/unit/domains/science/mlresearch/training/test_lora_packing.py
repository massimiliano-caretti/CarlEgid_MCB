"""
Padding-free packing (scripts/training/lora_packing.py, I213 A3): the bins and the packed row (pure), then on a tiny
model on the CPU that the logits of a packed row equal those of each example run alone (no attention across
examples) and the packed loss equals the separate losses. The model part needs torch + transformers.
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
packing = importlib.import_module("lora_packing")


def test_bins_hold_every_example_once_within_the_budget():
    lengths = [5, 9, 3, 12, 7, 1, 4, 30]
    bins = packing.pack(lengths, 16)
    flat = sorted(i for group in bins for i in group)
    assert flat == list(range(len(lengths)))
    assert all(sum(lengths[i] for i in group) <= 16 for group in bins if len(group) > 1)
    assert [7] in bins                                                # longer than the budget: alone
    assert bins == packing.pack(lengths, 16)                          # deterministic
    assert len(bins) < len(lengths)


def test_the_row_restarts_positions_and_never_trains_across_a_boundary():
    row = packing.flat_row([{"input_ids": [1, 2, 3], "labels": [1, 2, 3]},
                            {"input_ids": [4, 5], "labels": [-100, 5]}])
    assert row["input_ids"] == [1, 2, 3, 4, 5]
    assert row["position_ids"] == [0, 1, 2, 0, 1]
    assert row["labels"] == [-100, 2, 3, -100, 5]


def test_length_grouping_fallback_and_the_version_gate():
    batches = packing.length_grouped([5, 1, 9, 2, 8, 3], 2, seed=1)
    assert sorted(i for b in batches for i in b) == list(range(6))
    assert all(len(b) == 2 for b in batches)
    assert packing.packing_supported("5.15.0") and packing.packing_supported("4.53.1")
    assert not packing.packing_supported("4.46.3") and not packing.packing_supported(None)


@pytest.mark.parametrize("attention", ["sdpa", "eager"])
def test_packed_logits_equal_each_example_alone(attention):
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny

    model = tiny.model("llama", vocab=300, attn_implementation=attention).eval()
    generator = torch.Generator().manual_seed(4)
    examples = [{"input_ids": torch.randint(0, 300, (n,), generator=generator).tolist()} for n in (5, 9, 3)]
    for example in examples:
        example["labels"] = list(example["input_ids"])
    row = packing.flatten([{"examples": examples[:2]}, {"examples": examples[2:]}])
    assert set(row) == {"input_ids", "labels", "position_ids"}            # no attention mask: positions carry it
    with torch.no_grad():
        packed = model(input_ids=row["input_ids"], position_ids=row["position_ids"], use_cache=False).logits[0]
        alone = torch.cat([model(input_ids=torch.tensor([e["input_ids"]]), use_cache=False).logits[0]
                           for e in examples])
    assert torch.allclose(packed, alone, atol=1e-5)
    # the boundary-aware mask is what makes it equal: one causal row over all the tokens differs
    with torch.no_grad():
        crossing = model(input_ids=row["input_ids"], use_cache=False).logits[0]
    assert not torch.allclose(crossing, alone, atol=1e-3)


def test_packed_loss_equals_the_separate_losses():
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    from tests.support import tiny_causal_lm as tiny
    loss = importlib.import_module("lora_loss")

    model = tiny.model("qwen2", vocab=300).eval()
    generator = torch.Generator().manual_seed(5)
    examples = []
    for n in (6, 4, 8):
        ids = torch.randint(0, 300, (n,), generator=generator).tolist()
        examples.append({"input_ids": ids, "labels": [-100, -100] + ids[2:]})
    row = packing.flatten([{"examples": examples}])
    with torch.no_grad():
        packed = loss.causal_lm_loss(model, row, num_items_in_batch=1)
        separate = sum(loss.causal_lm_loss(model, {"input_ids": torch.tensor([e["input_ids"]]),
                                                   "labels": torch.tensor([e["labels"]])}, num_items_in_batch=1)
                       for e in examples)
    assert abs(packed.item() - separate.item()) <= 1e-4
