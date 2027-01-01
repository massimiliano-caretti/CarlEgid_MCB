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


def _plain(rows, stacked, grad, ps, seed, ranks, first):
    """The three adapter products with each adapter's mask from keep_mask, in fp32 (the reference)."""
    starts = [sum(ranks[:i]) for i in range(len(ranks))]
    forward, grad_a, back = [], [], 0.0
    for i, (p, rank, start) in enumerate(zip(ps, ranks, starts)):
        a, g = stacked[start:start + rank].float(), grad[:, start:start + rank].float()
        keep = dropout.keep_mask(rows.shape, rows.device, p, seed, first + i)
        inner = torch.where(keep, rows.float() / (1 - p), 0.0).to(rows.dtype).float()
        forward.append(inner @ a.t())
        grad_a.append(g.t() @ inner)
        back = back + torch.where(keep, (g @ a) / (1 - p), 0.0)
    return torch.cat(forward, 1), torch.cat(grad_a, 0), back


def _close(got, want, tolerance):
    torch.testing.assert_close(got.float(), want.float(), atol=float(want.abs().max()) * tolerance, rtol=0)


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("dtype", [torch.bfloat16, torch.float16])
@pytest.mark.parametrize("ps, ranks", [((0.1, 0.2, 0.3), (4, 4, 4)), ((0.05,), (16,)), ((0.0, 0.25), (8, 8)),
                                       ((0.5, 0.5), (64, 64)), ((0.2, 0.1, 0.3), (8, 4, 8))])
def test_the_adapter_products_apply_each_adapters_own_mask(device, dtype, ps, ranks):
    """dropped_matmul / dropped_grad / through_dropout_sum (one Triton kernel each on CUDA, the plain way on the CPU
    and for unequal ranks) give the products of the rows through keep_mask's masks, at odd sizes."""
    from carlegid_kernels.qlora_linear import _mm32
    generator = torch.Generator().manual_seed(3)
    tokens, width, seed, first = 301, 257, 987654321987, 1
    rows = torch.randn(tokens, width, generator=generator).to(device, dtype)
    stacked = (torch.randn(sum(ranks), width, generator=generator) * 0.05).to(device, dtype)
    grad = torch.randn(tokens, sum(ranks), generator=generator).to(device, dtype)
    forward, grad_a, back = _plain(rows, stacked, grad, ps, seed, ranks, first)
    got = dropout.dropped_matmul(rows, stacked, ps, seed, ranks, first)
    assert got.dtype == dtype and got.shape == forward.shape
    _close(got, forward, 1e-2)
    got = dropout.dropped_grad(grad, rows, ps, seed, _mm32, ranks, first)
    assert got.dtype == torch.float32
    _close(got, grad_a, 1e-4)
    for mm, out_dtype, tolerance in ((torch.mm, dtype, 1e-2), (_mm32, torch.float32, 1e-5)):
        got = dropout.through_dropout_sum(grad, stacked, ps, seed, mm, out_dtype, ranks, first)
        assert got.dtype == out_dtype
        _close(got, back, tolerance)


@pytest.mark.parametrize("device", DEVICES)
def test_without_dropout_the_adapter_products_are_the_plain_products(device):
    from carlegid_kernels.qlora_linear import _mm32
    rows, stacked = torch.randn(37, 64, device=device), torch.randn(24, 64, device=device)
    grad = torch.randn(37, 24, device=device)
    assert torch.equal(dropout.dropped_matmul(rows, stacked, (0.0, 0.0, 0.0), 5), rows @ stacked.t())
    assert torch.equal(dropout.dropped_grad(grad, rows, (0.0, 0.0), 5, _mm32), _mm32(grad.t(), rows))
    assert torch.equal(dropout.through_dropout_sum(grad, stacked, (0.0,), 5, torch.mm, rows.dtype), grad @ stacked)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="the kernels run on CUDA")
@pytest.mark.parametrize("width", [96, 98])                     # four numbers per Philox call: aligned rows or not
def test_on_cuda_the_masks_are_those_of_dropped_bit_for_bit(width):
    """The fused forward reads the same Philox numbers as `dropped`: with p = 0.5 any mask difference would show."""
    rows = torch.randn(130, width, device="cuda", dtype=torch.bfloat16)
    stacked = torch.eye(width, device="cuda", dtype=torch.bfloat16)[:48].contiguous()       # three rank-16 slices
    got = dropout.dropped_matmul(rows, stacked, (0.5, 0.5, 0.5), 77, first=4)
    for i in range(3):
        assert torch.equal(got[:, 16 * i:16 * (i + 1)], dropout.dropped(rows, 0.5, 77, 4 + i)[:, 16 * i:16 * (i + 1)])


@pytest.mark.skipif(not torch.cuda.is_available(), reason="the kernels run on CUDA")
def test_on_cuda_each_of_the_four_numbers_of_a_philox_call_is_a_fair_independent_draw():
    p = 0.3
    keep = dropout.keep_mask((1024, 1024), "cuda", p, 5, 0).float().view(-1, 4)
    other = dropout.keep_mask((1024, 1024), "cuda", p, 5, 1).float().view(-1, 4)
    assert torch.allclose(keep.mean(0), torch.full((4,), 1 - p, device="cuda"), atol=0.003)   # each lane
    pairs = (keep[:, :, None] * keep[:, None, :]).mean(0)                                      # lanes of one call
    off_diagonal = pairs[~torch.eye(4, dtype=torch.bool, device="cuda")]
    assert torch.allclose(off_diagonal, torch.full_like(off_diagonal, (1 - p) ** 2), atol=0.003)
    assert abs((keep * other).mean().item() - (1 - p) ** 2) < 0.003                           # two adapters


@pytest.mark.skipif(not torch.cuda.is_available(), reason="the kernels run on CUDA")
def test_the_fallback_switch_gives_the_plain_way(monkeypatch):
    from carlegid_kernels.qlora_linear import _mm32
    rows = torch.randn(64, 80, device="cuda", dtype=torch.bfloat16)
    stacked = (torch.randn(32, 80, device="cuda") * 0.05).bfloat16()
    grad = torch.randn(64, 32, device="cuda", dtype=torch.bfloat16)
    monkeypatch.setenv("CARLEGID_KERNELS", "fallback")
    forward, grad_a, back = _plain(rows, stacked, grad, (0.3, 0.2), 11, (16, 16), 0)   # torch.Generator masks
    _close(dropout.dropped_matmul(rows, stacked, (0.3, 0.2), 11), forward, 1e-2)
    _close(dropout.dropped_grad(grad, rows, (0.3, 0.2), 11, _mm32), grad_a, 1e-4)
    _close(dropout.through_dropout_sum(grad, stacked, (0.3, 0.2), 11, _mm32, torch.float32), back, 1e-5)
