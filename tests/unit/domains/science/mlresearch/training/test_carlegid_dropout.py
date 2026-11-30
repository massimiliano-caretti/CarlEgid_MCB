"""
LoRA dropout without a stored mask (scripts/training/carlegid_kernels/dropout.py), on the CPU fallback and in Triton
when a GPU is present: `dropped` and `through_dropout` apply exactly the mask `keep_mask` gives for (seed, index),
the same mask every time for the same seed, a different one for another adapter index, about 1 - p of the values kept.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
dropout = importlib.import_module("carlegid_kernels.dropout")
DEVICES = ["cpu"] + (["cuda"] if torch.cuda.is_available() else [])


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("dtype", [torch.bfloat16, torch.float32])
def test_the_mask_is_a_function_of_seed_and_index(device, dtype):
    p, seed = 0.1, 12345
    x = torch.randn(301, 257, device=device, dtype=dtype)
    keep = dropout.keep_mask(x.shape, device, p, seed, 2)
    assert torch.equal(keep, dropout.keep_mask(x.shape, device, p, seed, 2))
    assert not torch.equal(keep, dropout.keep_mask(x.shape, device, p, seed, 1))
    assert abs(keep.float().mean().item() - (1 - p)) < 0.01
    expected = torch.where(keep, x.float() / (1 - p), 0.0)
    torch.testing.assert_close(dropout.dropped(x, p, seed, 2).float(), expected, atol=0.02, rtol=0.01)
    grad = torch.randn_like(x)
    back = dropout.through_dropout(grad.clone(), p, seed, 2)
    torch.testing.assert_close(back.float(), torch.where(keep, grad.float() / (1 - p), 0.0), atol=0.02, rtol=0.01)
    assert dropout.dropped(x, 0.0, seed) is x and dropout.dropout_seed((0.0, 0.0)) == 0
    torch.manual_seed(5)
    first = dropout.dropout_seed((0.0, p))
    torch.manual_seed(5)
    assert dropout.dropout_seed((p,)) == first != 0                     # the CPU generator decides it
