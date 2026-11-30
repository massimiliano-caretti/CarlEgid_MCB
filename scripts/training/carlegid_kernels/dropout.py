"""
LoRA dropout for the fused QLoRA steps (qlora_linear / qlora_mlp / qlora_qkv) without a stored mask: whether an
element is kept is a pure function of (the call's seed, the adapter's index, the element's position), so the forward,
a gradient-checkpointing replay and the backward all see the same mask and none is kept in memory.

Triton: the random number is made in registers by Philox (counter-based), so applying the dropout is ONE pass that
reads x and writes the dropped x (or multiplies a gradient in place); PyTorch's way (a random tensor, a comparison, a
where) writes and reads three tensors of the input's size per adapter and per pass, which cost 20% of a QLoRA step on
Qwen3-1.7B at dropout 0.05 (measured 2026-11-30). One Philox call (key: the adapter's seed, counter: position // 4)
gives four 32-bit numbers, used for four consecutive elements (lane position % 4), as PyTorch's own CUDA dropout does;
Philox is what costs here (ten rounds of 32-bit multiplies per call), so this makes a mask four times cheaper than a
call per element. The fallback (no Triton, CPU, CARLEGID_KERNELS=fallback) draws the same kind of mask from a
torch.Generator seeded the same way: a different mask from Triton's, the same within one device, which is all the
steps need.
"""

from __future__ import annotations

import torch

from carlegid_kernels.runtime import tl, triton, triton_ok

BLOCK = 1024
MIX = 0x9E3779B1                                   # adapter index -> seed offset (odd: distinct seeds per index)

if triton is not None:
    @triton.jit
    def _quads(seed, counters):
        """The four Philox numbers of each counter as U(0, 1), in a new [..., 2, 2] tail whose row-major order is
        lanes 0, 1, 2, 3 (reshaped by the caller so that they follow one another)."""
        u0, u1, u2, u3 = tl.rand4x(seed, counters)
        return tl.join(tl.join(u0, u2), tl.join(u1, u3))

    # Not specialised on the seed and the sizes: Triton would compile a new variant whenever a random seed or a
    # packed batch's token count happens to be divisible by 16 (seconds of compilation in the middle of training).
    @triton.jit(do_not_specialize=["n", "seed"])
    def _dropout(X, OUT, n, seed, p, scale, MASK_ONLY: tl.constexpr, BLOCK: tl.constexpr):
        start = tl.program_id(0) * BLOCK                                   # int32: n < 2**31 (checked by the caller)
        offsets = start + tl.arange(0, BLOCK)
        inside = offsets < n
        keep = tl.reshape(_quads(seed, start // 4 + tl.arange(0, BLOCK // 4)), (BLOCK,)) >= p
        if MASK_ONLY:
            tl.store(OUT + offsets, keep.to(tl.int8), mask=inside)
        else:
            x = tl.load(X + offsets, mask=inside, other=0.0).to(tl.float32)
            tl.store(OUT + offsets, tl.where(keep, x * scale, 0.0).to(OUT.dtype.element_ty), mask=inside)


def _seed(seed: int, index: int) -> int:
    return (seed + index * MIX) % (1 << 62)


def _triton(tensor: torch.Tensor) -> bool:
    return triton_ok(tensor) and tensor.numel() < (1 << 31)


def dropout_seed(ps) -> int:
    """0 without dropout; else a seed from the CPU generator (gradient checkpointing restores that generator when it
    replays a layer, so the replay draws the same seed)."""
    return int(torch.randint(1, 1 << 62, (1,)).item()) if any(p > 0 for p in ps) else 0


def keep_mask(shape, device, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """The keep mask of adapter `index` of a call (bool): the one `dropped` and `through_dropout` apply."""
    device = torch.device(device)
    if triton is not None and device.type == "cuda" and triton_ok(torch.empty(0, device=device)):
        out = torch.empty(shape, dtype=torch.int8, device=device)
        n = out.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](out, out, n, _seed(seed, index), float(p), 1.0, MASK_ONLY=True, BLOCK=BLOCK)
        return out.view(torch.bool)
    generator = torch.Generator(device=device)
    generator.manual_seed(_seed(seed, index))
    return torch.rand(shape, generator=generator, device=device) >= p


def dropped(rows: torch.Tensor, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """rows through adapter `index`'s dropout (kept values scaled by 1 / (1 - p), as nn.Dropout); a new tensor."""
    if p <= 0:
        return rows
    scale = 1.0 / (1.0 - p)
    if _triton(rows):
        source = rows.contiguous()
        out = torch.empty_like(source)
        n = out.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](source, out, n, _seed(seed, index), float(p), scale, MASK_ONLY=False,
                                           BLOCK=BLOCK)
        return out
    return torch.where(keep_mask(rows.shape, rows.device, p, seed, index), rows * scale, 0.0).to(rows.dtype)


def through_dropout(grad: torch.Tensor, p: float, seed: int, index: int = 0) -> torch.Tensor:
    """A gradient taken back through adapter `index`'s dropout, in place (the same mask as `dropped`)."""
    if p <= 0:
        return grad
    scale = 1.0 / (1.0 - p)
    if _triton(grad) and grad.is_contiguous():
        n = grad.numel()
        _dropout[(triton.cdiv(n, BLOCK),)](grad, grad, n, _seed(seed, index), float(p), scale, MASK_ONLY=False,
                                           BLOCK=BLOCK)
        return grad
    return grad.mul_(keep_mask(grad.shape, grad.device, p, seed, index)).mul_(scale)


# --------------------------------------------------------------------------- #
# The adapters' A products with dropout, the mask applied inside the GEMM
# --------------------------------------------------------------------------- #
# Up to three adapters of one fused step read the same rows, each through its own mask (index first + i). The plain
# way writes one dropped copy of the rows per adapter and runs one small GEMM per copy, in the forward, in the
# recomputation and in the backward; here each tile of the rows is read once and each adapter's mask is made in
# registers right before its tl.dot, with the same Philox numbers as `keep_mask` (seed _seed(seed, index), counter
# = the element's row-major position // 4, lane position % 4), so the masks are exactly those of `dropped` /
# `through_dropout`:
#   dropped_matmul       cat_i(dropped(rows, p_i) @ A_i^T)          [tokens x N r]   the forward's x A^T
#   dropped_grad         cat_i(G_i^T @ dropped(rows, p_i))          [N r x in] fp32  the A gradients
#   through_dropout_sum  sum_i through_dropout(G_i @ A_i, p_i)      [tokens x in]    the adapters' part of dx
# `stacked` is the adapters' A matrices one under the other ([N r x in], equal ranks) in the compute dtype, G the
# matching [tokens x N r] gradient. Each falls back to the plain way (the same masks on one device) when Triton
# cannot run it (CPU, no Triton, CARLEGID_KERNELS=fallback, fp32 rows, a rank above MAX_RANK).

MAX_RANK = 128                                     # a wider rank would not fit the per-adapter tiles in registers


def _fusable(rows: torch.Tensor, count: int, rank: int, *others: torch.Tensor) -> bool:
    return (1 <= count <= 3 and 0 < rank <= MAX_RANK and _triton(rows) and rows.dim() == 2
            and rows.dtype in (torch.float16, torch.bfloat16)
            and all(t.is_cuda and t.dtype == rows.dtype and t.is_contiguous() for t in (rows, *others)))


def _launch_args(ps, seed: int, first: int) -> list:
    """Seeds, probabilities and scales of the (up to three) adapters, padded to three."""
    seeds = [_seed(seed, first + i) for i in range(len(ps))]
    seeds += seeds[:1] * (3 - len(ps))                 # unused; the same integer type as a real seed (one variant)
    probs = [float(p) for p in ps] + [0.0] * (3 - len(ps))
    scales = [1.0 / (1.0 - p) if p > 0 else 1.0 for p in probs]
    return [*seeds, *probs, *scales]


def _rank_block(rank: int) -> int:
    return max(16, triton.next_power_of_2(rank))


if triton is not None:
    @triton.jit
    def _uniform(seed, rm, k0, K, offsets, PACKED: tl.constexpr, BM: tl.constexpr, BK: tl.constexpr):
        """_dropout's U(0, 1) numbers of the elements (rm, k0 .. k0 + BK) of a row-major [M x K] tensor. PACKED (K
        and k0 multiples of 4): one Philox call per four elements; else one per element, its lane picked."""
        if PACKED:
            counters = (rm[:, None] * K + k0) // 4 + tl.arange(0, BK // 4)[None, :]
            u = tl.reshape(_quads(seed, counters), (BM, BK))
        else:
            u0, u1, u2, u3 = tl.rand4x(seed, offsets // 4)
            lane = offsets % 4
            u = tl.where(lane == 0, u0, tl.where(lane == 1, u1, tl.where(lane == 2, u2, u3)))
        return u

    @triton.jit
    def _drop_tile(x, u, p, scale):
        """A tile of rows through one adapter's dropout, in the rows' dtype (exactly `dropped`'s values)."""
        return tl.where(u >= p, x.to(tl.float32) * scale, 0.0).to(x.dtype)

    @triton.jit(do_not_specialize=["M", "s0", "s1", "s2"])
    def _dropped_matmul(X, A, OUT, M, K, R, s0, s1, s2, p0, p1, p2, c0, c1, c2, N: tl.constexpr, RP: tl.constexpr,
                        BM: tl.constexpr, BK: tl.constexpr, PACKED: tl.constexpr):
        rm = tl.program_id(0) * BM + tl.arange(0, BM)
        rr = tl.arange(0, RP)
        acc0 = tl.zeros((BM, RP), tl.float32)
        acc1 = tl.zeros((BM, RP), tl.float32)
        acc2 = tl.zeros((BM, RP), tl.float32)
        for k0 in range(0, K, BK):
            rk = k0 + tl.arange(0, BK)
            offsets = rm[:, None] * K + rk[None, :]           # int32: M * K < 2**31 (checked by the caller)
            x = tl.load(X + offsets, mask=(rm[:, None] < M) & (rk[None, :] < K), other=0.0)
            a_mask = (rr[:, None] < R) & (rk[None, :] < K)
            a_ptr = A + rr[:, None] * K + rk[None, :]
            acc0 = tl.dot(_drop_tile(x, _uniform(s0, rm, k0, K, offsets, PACKED, BM, BK), p0, c0),
                          tl.trans(tl.load(a_ptr, mask=a_mask, other=0.0)), acc0)
            if N > 1:
                acc1 = tl.dot(_drop_tile(x, _uniform(s1, rm, k0, K, offsets, PACKED, BM, BK), p1, c1),
                              tl.trans(tl.load(a_ptr + R * K, mask=a_mask, other=0.0)), acc1)
            if N > 2:
                acc2 = tl.dot(_drop_tile(x, _uniform(s2, rm, k0, K, offsets, PACKED, BM, BK), p2, c2),
                              tl.trans(tl.load(a_ptr + 2 * R * K, mask=a_mask, other=0.0)), acc2)
        out_mask = (rm[:, None] < M) & (rr[None, :] < R)
        out_ptr = OUT + rm[:, None] * (N * R) + rr[None, :]
        tl.store(out_ptr, acc0.to(OUT.dtype.element_ty), mask=out_mask)
        if N > 1:
            tl.store(out_ptr + R, acc1.to(OUT.dtype.element_ty), mask=out_mask)
        if N > 2:
            tl.store(out_ptr + 2 * R, acc2.to(OUT.dtype.element_ty), mask=out_mask)

    @triton.jit(do_not_specialize=["M", "CHUNK", "s0", "s1", "s2"])
    def _dropped_grad(G, X, OUT, M, K, R, CHUNK, s0, s1, s2, p0, p1, p2, c0, c1, c2, N: tl.constexpr,
                      RP: tl.constexpr, BM: tl.constexpr, BK: tl.constexpr, PACKED: tl.constexpr):
        k0 = tl.program_id(0) * BK
        rk = k0 + tl.arange(0, BK)
        split = tl.program_id(1)
        rr = tl.arange(0, RP)
        acc0 = tl.zeros((RP, BK), tl.float32)
        acc1 = tl.zeros((RP, BK), tl.float32)
        acc2 = tl.zeros((RP, BK), tl.float32)
        start = split * CHUNK
        for m0 in range(start, tl.minimum(start + CHUNK, M), BM):
            rm = m0 + tl.arange(0, BM)
            offsets = rm[:, None] * K + rk[None, :]
            x = tl.load(X + offsets, mask=(rm[:, None] < M) & (rk[None, :] < K), other=0.0)
            g_mask = (rm[:, None] < M) & (rr[None, :] < R)
            g_ptr = G + rm[:, None] * (N * R) + rr[None, :]
            acc0 = tl.dot(tl.trans(tl.load(g_ptr, mask=g_mask, other=0.0)),
                          _drop_tile(x, _uniform(s0, rm, k0, K, offsets, PACKED, BM, BK), p0, c0), acc0)
            if N > 1:
                acc1 = tl.dot(tl.trans(tl.load(g_ptr + R, mask=g_mask, other=0.0)),
                              _drop_tile(x, _uniform(s1, rm, k0, K, offsets, PACKED, BM, BK), p1, c1), acc1)
            if N > 2:
                acc2 = tl.dot(tl.trans(tl.load(g_ptr + 2 * R, mask=g_mask, other=0.0)),
                              _drop_tile(x, _uniform(s2, rm, k0, K, offsets, PACKED, BM, BK), p2, c2), acc2)
        out_mask = (rr[:, None] < R) & (rk[None, :] < K)
        out_ptr = OUT + split * (N * R * K) + rr[:, None] * K + rk[None, :]
        tl.store(out_ptr, acc0, mask=out_mask)
        if N > 1:
            tl.store(out_ptr + R * K, acc1, mask=out_mask)
        if N > 2:
            tl.store(out_ptr + 2 * R * K, acc2, mask=out_mask)

    @triton.jit(do_not_specialize=["M", "s0", "s1", "s2"])
    def _through_dropout_sum(G, A, OUT, M, K, R, s0, s1, s2, p0, p1, p2, c0, c1, c2, N: tl.constexpr,
                             RP: tl.constexpr, BM: tl.constexpr, BK: tl.constexpr, PACKED: tl.constexpr):
        rm = tl.program_id(0) * BM + tl.arange(0, BM)
        k0 = tl.program_id(1) * BK
        rk = k0 + tl.arange(0, BK)
        rr = tl.arange(0, RP)
        offsets = rm[:, None] * K + rk[None, :]
        g_mask = (rm[:, None] < M) & (rr[None, :] < R)
        a_mask = (rr[:, None] < R) & (rk[None, :] < K)
        g_ptr = G + rm[:, None] * (N * R) + rr[None, :]
        a_ptr = A + rr[:, None] * K + rk[None, :]
        part = tl.dot(tl.load(g_ptr, mask=g_mask, other=0.0), tl.load(a_ptr, mask=a_mask, other=0.0))
        total = tl.where(_uniform(s0, rm, k0, K, offsets, PACKED, BM, BK) >= p0, part * c0, 0.0)
        if N > 1:
            part = tl.dot(tl.load(g_ptr + R, mask=g_mask, other=0.0), tl.load(a_ptr + R * K, mask=a_mask, other=0.0))
            total += tl.where(_uniform(s1, rm, k0, K, offsets, PACKED, BM, BK) >= p1, part * c1, 0.0)
        if N > 2:
            part = tl.dot(tl.load(g_ptr + 2 * R, mask=g_mask, other=0.0),
                          tl.load(a_ptr + 2 * R * K, mask=a_mask, other=0.0))
            total += tl.where(_uniform(s2, rm, k0, K, offsets, PACKED, BM, BK) >= p2, part * c2, 0.0)
        tl.store(OUT + offsets, total.to(OUT.dtype.element_ty), mask=(rm[:, None] < M) & (rk[None, :] < K))


def _plan(ps, total: int, ranks):
    """(the adapters' ranks, their start columns, whether one kernel can run them: equal ranks, dropout on)."""
    ranks = tuple(ranks) if ranks is not None else (total // len(ps),) * len(ps)
    starts = [sum(ranks[:i]) for i in range(len(ranks))]
    return ranks, starts, len(set(ranks)) == 1 and sum(ranks) == total


def dropped_matmul(rows: torch.Tensor, stacked: torch.Tensor, ps, seed: int, ranks=None,
                   first: int = 0) -> torch.Tensor:
    """cat_i(dropped(rows, ps[i], seed, first + i) @ A_i^T) in rows' dtype: [tokens x sum r]."""
    if not any(p > 0 for p in ps):
        return rows @ stacked.t()
    ranks, starts, even = _plan(ps, stacked.shape[0], ranks)
    m, k = rows.shape
    if not (even and _fusable(rows, len(ps), ranks[0], stacked) and m * k < (1 << 31)):
        return torch.cat([dropped(rows, p, seed, first + i) @ stacked[start:start + rank].t()
                          for i, (p, rank, start) in enumerate(zip(ps, ranks, starts))], 1)
    out = torch.empty(m, stacked.shape[0], dtype=rows.dtype, device=rows.device)
    block_m = 32
    _dropped_matmul[(triton.cdiv(m, block_m),)](rows, stacked, out, m, k, ranks[0], *_launch_args(ps, seed, first),
                                                N=len(ps), RP=_rank_block(ranks[0]), BM=block_m, BK=64, PACKED=k % 4 == 0,
                                                num_warps=4)
    return out


def dropped_grad(grad: torch.Tensor, rows: torch.Tensor, ps, seed: int, mm, ranks=None,
                 first: int = 0) -> torch.Tensor:
    """cat_i(G_i^T @ dropped(rows, ps[i], seed, first + i)) in fp32: [sum r x in]. mm: the fp32-output product of
    the plain way (qlora_linear._mm32)."""
    if not any(p > 0 for p in ps):
        return mm(grad.t(), rows)
    ranks, starts, even = _plan(ps, grad.shape[1], ranks)
    m, k = rows.shape
    if not (even and _fusable(rows, len(ps), ranks[0], grad) and m * k < (1 << 31)):
        return torch.cat([mm(grad[:, start:start + rank].t(), dropped(rows, p, seed, first + i))
                          for i, (p, rank, start) in enumerate(zip(ps, ranks, starts))], 0)
    block_m, block_k = 32, 64
    blocks = triton.cdiv(k, block_k)
    splits = max(1, min(triton.cdiv(m, block_m), 160 // blocks))       # about four programs per SM of a laptop GPU
    chunk = triton.cdiv(triton.cdiv(m, splits), block_m) * block_m
    splits = triton.cdiv(m, chunk)
    out = torch.empty(splits, grad.shape[1], k, dtype=torch.float32, device=rows.device)
    _dropped_grad[(blocks, splits)](grad, rows, out, m, k, ranks[0], chunk, *_launch_args(ps, seed, first),
                                    N=len(ps), RP=_rank_block(ranks[0]), BM=block_m, BK=block_k, PACKED=k % 4 == 0,
                                    num_warps=4)
    return out[0] if splits == 1 else out.sum(0)


def through_dropout_sum(grad: torch.Tensor, stacked: torch.Tensor, ps, seed: int, mm, out_dtype: torch.dtype,
                        ranks=None, first: int = 0) -> torch.Tensor:
    """sum_i through_dropout(G_i @ A_i, ps[i], seed, first + i): [tokens x in] in out_dtype, which must be what mm
    gives (torch.mm: the compute dtype; qlora_linear._mm32: fp32). The kernel sums in fp32 and rounds once; the plain
    way rounds each product and each sum."""
    if not any(p > 0 for p in ps):
        return mm(grad, stacked)
    ranks, starts, even = _plan(ps, stacked.shape[0], ranks)
    m, k = grad.shape[0], stacked.shape[1]
    if not (even and _fusable(grad, len(ps), ranks[0], stacked) and m * k < (1 << 31)
            and out_dtype in (torch.float32, grad.dtype)):
        part = None
        for i, (p, rank, start) in enumerate(zip(ps, ranks, starts)):
            piece = through_dropout(mm(grad[:, start:start + rank], stacked[start:start + rank]), p, seed, first + i)
            part = piece if part is None else part.add_(piece)
        return part
    out = torch.empty(m, k, dtype=out_dtype, device=grad.device)
    block_m, block_k = 64, 64
    _through_dropout_sum[(triton.cdiv(m, block_m), triton.cdiv(k, block_k))](
        grad, stacked, out, m, k, ranks[0], *_launch_args(ps, seed, first), N=len(ps), RP=_rank_block(ranks[0]),
        BM=block_m, BK=block_k, PACKED=k % 4 == 0, num_warps=4)
    return out
