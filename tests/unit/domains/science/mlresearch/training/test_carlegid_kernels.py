"""
CarlEgid's own training kernels (scripts/training/carlegid_kernels/, TRK-1) against their PyTorch references: the
forward values and every input gradient within tolerance in fp32 and bf16, odd sizes and strided inputs included,
then the fallbacks (no CUDA, or CARLEGID_KERNELS=fallback) equal to the references on the CPU. The Triton cases
need torch + triton + a CUDA / ROCm GPU and are skipped cleanly elsewhere; the fallback cases need only torch.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
rmsnorm = importlib.import_module("carlegid_kernels.rmsnorm")
rope = importlib.import_module("carlegid_kernels.rope")
swiglu = importlib.import_module("carlegid_kernels.swiglu")
cross_entropy = importlib.import_module("carlegid_kernels.cross_entropy")
runtime = importlib.import_module("carlegid_kernels.runtime")
lora_loss = importlib.import_module("lora_loss")

GPU = runtime.triton is not None and torch.cuda.is_available()
needs_gpu = pytest.mark.skipif(not GPU, reason="needs Triton and a CUDA / ROCm GPU")
TOLERANCE = {torch.float32: (2e-5, 2e-5), torch.bfloat16: (2e-2, 2e-2)}


def leaves(*tensors):
    return [t.detach().clone().requires_grad_(True) for t in tensors]


def close(a, b, dtype):
    """Within the dtype's tolerance, the absolute one relative to the tensor's scale (bf16 sums round differently)."""
    atol, rtol = TOLERANCE[dtype]
    scale = max(1.0, float(b.float().abs().max()))
    torch.testing.assert_close(a.float(), b.float(), atol=atol * scale, rtol=rtol)


def compare(fn, ref, inputs, dtype, grad_out=None):
    ours, theirs = leaves(*inputs), leaves(*inputs)
    out, expected = fn(*ours), ref(*theirs)
    outs = out if isinstance(out, tuple) else (out,)
    expected = expected if isinstance(expected, tuple) else (expected,)
    for a, b in zip(outs, expected):
        assert a.dtype == b.dtype and a.shape == b.shape
        close(a, b, dtype)
    generator = torch.Generator(device=outs[0].device).manual_seed(3)
    grads = [torch.randn(o.shape, generator=generator, device=o.device, dtype=o.dtype) for o in outs]
    torch.autograd.backward(outs, grads)
    torch.autograd.backward(expected, grads)
    for a, b in zip(ours, theirs):
        if b.grad is not None:
            close(a.grad, b.grad, dtype)


# --------------------------------------------------------------------------- #
# Triton kernels vs PyTorch
# --------------------------------------------------------------------------- #

@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
@pytest.mark.parametrize("width", [128, 2048, 1000])
def test_rmsnorm_matches_the_module(dtype, width):
    x = torch.randn(3, 37, width, device="cuda", dtype=dtype)
    w = torch.randn(width, device="cuda", dtype=dtype)
    compare(lambda a, b: rmsnorm.rms_norm(a, b, 1e-6), lambda a, b: rmsnorm.reference(a, b, 1e-6), (x, w), dtype)


@needs_gpu
def test_rmsnorm_with_an_fp32_weight_returns_fp32_like_the_module():
    x = torch.randn(64, 256, device="cuda", dtype=torch.bfloat16)
    w = torch.randn(256, device="cuda", dtype=torch.float32)
    compare(lambda a, b: rmsnorm.rms_norm(a, b, 1e-6), lambda a, b: rmsnorm.reference(a, b, 1e-6), (x, w),
            torch.bfloat16)


@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
@pytest.mark.parametrize("batch_cos", [1, 2])
def test_rope_matches_the_module_on_transposed_views(dtype, batch_cos):
    b, t, hq, hk, d = 2, 19, 6, 2, 64
    q = torch.randn(b, t, hq, d, device="cuda", dtype=dtype).transpose(1, 2)      # the attention's layout
    k = torch.randn(b, t, hk, d, device="cuda", dtype=dtype).transpose(1, 2)
    angles = torch.randn(batch_cos, t, d // 2, device="cuda")
    cos = torch.cat([angles.cos()] * 2, -1).to(dtype)
    sin = torch.cat([angles.sin()] * 2, -1).to(dtype)
    compare(lambda a, c: rope.apply_rotary(a, c, cos, sin), lambda a, c: rope.reference(a, c, cos, sin), (q, k),
            dtype)


@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
def test_swiglu_matches_silu_times_up(dtype):
    g = torch.randn(3, 41, 1531, device="cuda", dtype=dtype)
    u = torch.randn(3, 41, 1531, device="cuda", dtype=dtype)
    compare(swiglu.silu_mul, swiglu.reference, (g, u), dtype)
    compare(lambda a, b: swiglu.silu_mul(a * 1, b * 1, reuse_inputs=True), swiglu.reference, (g, u), dtype)


def _plain_loss(hidden, weight, labels, bias=None):
    logits = torch.nn.functional.linear(hidden, weight, bias).float()
    return torch.nn.functional.cross_entropy(logits, labels, ignore_index=-100)


@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
@pytest.mark.parametrize("bias", [False, True])
def test_fused_cross_entropy_matches_the_plain_loss(dtype, bias):
    rows, hidden, vocab = 300, 64, 5003
    generator = torch.Generator(device="cuda").manual_seed(0)
    h = torch.randn(rows, hidden, device="cuda", dtype=dtype, generator=generator)
    w = torch.randn(vocab, hidden, device="cuda", dtype=dtype, generator=generator) * 0.1
    b = torch.randn(vocab, device="cuda", dtype=dtype, generator=generator) if bias else None
    labels = torch.randint(0, vocab, (rows,), device="cuda", generator=generator)
    labels[::3] = -100
    inputs = (h, w) + ((b,) if bias else ())
    compare(lambda *a: cross_entropy.linear_cross_entropy(a[0], a[1], labels, a[2] if bias else None, chunk=64),
            lambda *a: _plain_loss(a[0], a[1], labels, a[2] if bias else None), inputs, dtype, None)


@needs_gpu
def test_fused_cross_entropy_under_autocast_and_with_num_items():
    h = torch.randn(2, 50, 32, device="cuda", requires_grad=True)
    w = torch.randn(999, 32, device="cuda") * 0.1
    labels = torch.randint(0, 999, (2, 50), device="cuda")
    labels[0, :10] = -100
    with torch.autocast("cuda", dtype=torch.bfloat16):
        ours = cross_entropy.linear_cross_entropy(h, w, labels, num_items_in_batch=200)
        theirs = lora_loss.linear_cross_entropy(h, w, labels, num_items_in_batch=200)
    torch.testing.assert_close(ours, theirs, atol=2e-2, rtol=2e-2)
    assert ours.dtype == torch.float32


@needs_gpu
def test_fused_cross_entropy_without_any_label_is_zero():
    h = torch.randn(8, 16, device="cuda", requires_grad=True)
    loss = cross_entropy.linear_cross_entropy(h, torch.randn(40, 16, device="cuda"), torch.full((8,), -100, device="cuda"))
    loss.backward()
    assert float(loss) == 0.0 and float(h.grad.abs().sum()) == 0.0


@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
def test_the_loss_kernel_stays_exact_past_the_softmax_cliff(dtype):
    """Rows whose target leads every other logit by 5 to 30 nats (and one far below), logits offset by +80, 151,936
    columns: the loss and the target column of the gradient match fp64 (made without cancellation) to fp32's
    relative precision; the plain log-sum-exp - target gives 0 past ~17 nats."""
    vocab, offsets = 151936, (5.0, 12.0, 17.0, 20.0, 30.0)
    generator = torch.Generator(device="cuda").manual_seed(0)
    base = torch.randn(vocab, device="cuda", dtype=torch.float64, generator=generator) * 2 + 80
    rows, labels = [], []
    for i, lead in enumerate(offsets):
        z = base.clone()
        z[100 + i] = z.max() + lead
        rows.append(z)
        labels.append(100 + i)
    z = base.clone()
    z[7] = z.min() - 50
    rows.append(z)
    labels.append(7)
    logits = torch.stack(rows).to(dtype)
    y = torch.tensor(labels, device="cuda")
    exact = logits.double()
    picked = exact.gather(1, y[:, None])[:, 0]
    others = exact.scatter(1, y[:, None], float("-inf"))
    loss64 = torch.log1p(torch.exp(torch.logsumexp(others, -1) - picked))
    target64 = -torch.exp(others - torch.logsumexp(exact, -1)[:, None]).sum(-1)       # p_t - 1
    losses = torch.empty(len(rows), device="cuda")
    work = logits.clone()
    cross_entropy._rows[(len(rows),)](work, work.stride(0), work, work.stride(0), y, losses, vocab,
                                      torch.ones(1, device="cuda"), GRAD=True)
    torch.testing.assert_close(losses.double(), loss64, rtol=2e-6, atol=0)
    stored = 4e-3 if dtype == torch.bfloat16 else 2e-6                               # the gradient's own rounding
    torch.testing.assert_close(work.double().gather(1, y[:, None])[:, 0], target64, rtol=stored, atol=0)
    assert bool((losses > 0).all())


@needs_gpu
@pytest.mark.parametrize("bias", [False, True])
def test_fp32_logits_follow_the_fp32_head_closer_than_the_bf16_ones(bias):
    """TRK-2: with `wide` (kernel fp32_logits) bf16 inputs give the loss of the fp32 head (the GEMM's accumulator kept),
    where bf16 logits are off by their rounding; the gradients stay those of the plain path (bf16 after softmax)."""
    rows, hidden, vocab = 300, 256, 5003
    generator = torch.Generator(device="cuda").manual_seed(1)
    h = torch.randn(rows, hidden, device="cuda", generator=generator).bfloat16()
    w = (torch.randn(vocab, hidden, device="cuda", generator=generator) * 0.3).bfloat16()
    b = torch.randn(vocab, device="cuda", generator=generator).bfloat16() if bias else None
    labels = torch.randint(0, vocab, (rows,), device="cuda", generator=generator)
    labels[::4] = -100
    truth_inputs = leaves(h.float(), w.float(), *((b.float(),) if bias else ()))
    truth = _plain_loss(truth_inputs[0], truth_inputs[1], labels, truth_inputs[2] if bias else None)
    truth.backward()
    errors = {}
    for wide in (False, True):
        ours = leaves(h, w, *((b,) if bias else ()))
        loss = cross_entropy.linear_cross_entropy(ours[0], ours[1], labels, ours[2] if bias else None, chunk=64,
                                                  wide=wide)
        loss.backward()
        errors[wide] = abs(float(loss) - float(truth))
        assert loss.dtype == torch.float32
        for mine, exact in zip(ours, truth_inputs):
            assert mine.grad.dtype == mine.dtype
            close(mine.grad, exact.grad, torch.bfloat16)
    assert errors[True] < 1e-5 < errors[False] and errors[True] < errors[False] / 10


@needs_gpu
def test_the_fused_loss_reads_the_host_once_and_keeps_a_num_items_tensor_on_the_device():
    import warnings
    h = torch.randn(64, 32, device="cuda", requires_grad=True)
    w = torch.randn(999, 32, device="cuda") * 0.1
    labels = torch.randint(0, 999, (64,), device="cuda")
    labels[:9] = -100
    items = torch.tensor(80, device="cuda")
    cross_entropy.linear_cross_entropy(h, w, labels, num_items_in_batch=items)               # compiled, tuned
    torch.cuda.synchronize()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        torch.cuda.set_sync_debug_mode("warn")
        try:
            loss = cross_entropy.linear_cross_entropy(h, w, labels, num_items_in_batch=items)
        finally:
            torch.cuda.set_sync_debug_mode(0)
    assert sum("called a synchronizing" in str(w.message) for w in caught) == 1                   # the labelled-row count
    reference = lora_loss.linear_cross_entropy(h.detach(), w, labels, num_items_in_batch=80)
    torch.testing.assert_close(loss, reference, atol=1e-4, rtol=1e-4)


# --------------------------------------------------------------------------- #
# Fallbacks: the same functions without Triton / CUDA
# --------------------------------------------------------------------------- #

def test_fallbacks_on_the_cpu_equal_the_references(monkeypatch):
    x, w = torch.randn(5, 16, requires_grad=True), torch.randn(16)
    assert torch.equal(rmsnorm.rms_norm(x, w, 1e-6), rmsnorm.reference(x, w, 1e-6))
    g, u = torch.randn(4, 9), torch.randn(4, 9)
    assert torch.equal(swiglu.silu_mul(g, u), swiglu.reference(g, u))
    q, k = torch.randn(1, 2, 3, 8), torch.randn(1, 1, 3, 8)
    cos, sin = torch.randn(1, 3, 8), torch.randn(1, 3, 8)
    for a, b in zip(rope.apply_rotary(q, k, cos, sin), rope.reference(q, k, cos, sin)):
        assert torch.equal(a, b)
    h, weight = torch.randn(6, 8), torch.randn(11, 8)
    labels = torch.tensor([1, 2, -100, 4, 5, 10])
    torch.testing.assert_close(cross_entropy.linear_cross_entropy(h, weight, labels), _plain_loss(h, weight, labels))


@needs_gpu
def test_the_owner_can_force_the_fallback_on_the_gpu(monkeypatch):
    monkeypatch.setenv(runtime.FORCE_FALLBACK, "fallback")
    assert not runtime.triton_ok(torch.zeros(1, device="cuda"))


def test_rope_keeps_pytorch_for_shapes_it_does_not_cover():
    q, k = torch.randn(1, 2, 3, 6), torch.randn(1, 2, 3, 6)                 # half width 3: not a power of two
    cos, sin = torch.randn(1, 3, 6), torch.randn(1, 3, 6)
    assert not rope.usable(q, k, cos, sin, 1)
    assert not rope.usable(q, k, cos, sin, 2)
