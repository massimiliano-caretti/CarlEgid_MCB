"""
Qwen3's q / k norms and the rotary embedding in one pass (scripts/training/carlegid_kernels/qk_norm_rope.py) against
the HF modules (Qwen3RMSNorm, then the family's apply_rotary_pos_emb): the outputs and every gradient (q, k and both
norm weights) in fp32 and bf16, strided q / k views of a fused q / k / v output, an fp32 norm weight on a bf16 input,
odd sizes; in bf16 the same bits as rmsnorm.py followed by rope.py; the fallbacks (CPU, CARLEGID_KERNELS=fallback)
equal to the modules. Then whole tiny Qwen3 models: QLoRA (inside qlora_qkv's step, with and without gradient
checkpointing) and a LoRA on a bf16 / fp32 base with trainable norms train like the unpatched model.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
fused = importlib.import_module("carlegid_kernels.qk_norm_rope")
rmsnorm = importlib.import_module("carlegid_kernels.rmsnorm")
rope = importlib.import_module("carlegid_kernels.rope")
runtime = importlib.import_module("carlegid_kernels.runtime")
patch = importlib.import_module("carlegid_kernels.patch")
qwen3 = importlib.import_module("transformers.models.qwen3.modeling_qwen3")

GPU = runtime.triton is not None and torch.cuda.is_available()
needs_gpu = pytest.mark.skipif(not GPU, reason="needs Triton and a CUDA / ROCm GPU")
DEVICES = ["cpu"] + (["cuda"] if GPU else [])
TOLERANCE = {torch.float32: 2e-5, torch.bfloat16: 2e-2}
EPS = 1e-6


def close(a, b, dtype):
    scale = max(1.0, float(b.detach().float().abs().max()))
    torch.testing.assert_close(a.float(), b.float(), atol=TOLERANCE[dtype] * scale, rtol=TOLERANCE[dtype])


def tables(batch, tokens, width, device, dtype, seed=0):
    """cos / sin [batch, tokens, width] of the Llama / Qwen layout (two equal halves), positions shuffled."""
    generator = torch.Generator().manual_seed(seed)
    positions = torch.randint(0, 4096, (batch, tokens), generator=generator).float()
    inverse = 1.0 / (1e6 ** (torch.arange(0, width, 2).float() / width))
    angles = positions[..., None] * inverse
    angles = torch.cat((angles, angles), -1)
    return angles.cos().to(device, dtype), angles.sin().to(device, dtype)


def inputs(batch, tokens, hq, hk, width, device, dtype, weight_dtype=None, seed=1):
    """q / k [B, T, H, D] as strided views of one q / k / v output (as the fused projection gives them)."""
    generator = torch.Generator().manual_seed(seed)
    qkv = torch.randn(batch, tokens, (hq + 2 * hk) * width, generator=generator) * 3
    q = qkv[..., :hq * width].unflatten(-1, (hq, width))
    k = qkv[..., hq * width:(hq + hk) * width].unflatten(-1, (hk, width))
    weights = [1 + torch.randn(width, generator=generator) * 0.3 for _ in range(2)]
    return [t.to(device, dtype) for t in (q, k)] + [w.to(device, weight_dtype or dtype) for w in weights]


def modules(q_weight, k_weight):
    norms = []
    for weight in (q_weight, k_weight):
        norm = qwen3.Qwen3RMSNorm(weight.shape[0], eps=EPS).to(weight.device, weight.dtype)
        with torch.no_grad():
            norm.weight.copy_(weight)
        norms.append(norm)
    return norms


def hf(q, k, q_norm, k_norm, cos, sin):
    """The stock Qwen3 attention's steps, back to [B, T, H, D]."""
    q, k = q_norm(q).transpose(1, 2), k_norm(k).transpose(1, 2)
    rotary = getattr(qwen3.apply_rotary_pos_emb, "carlegid_original", qwen3.apply_rotary_pos_emb)
    q, k = rotary(q, k, cos, sin)
    return q.transpose(1, 2), k.transpose(1, 2)


def run_both(values, cos, sin, ours=fused.qk_norm_rope):
    """(outputs, grads of q, k, q weight, k weight) through ours and through the HF modules, same output grads."""
    q, k, wq, wk = values
    results = []
    for path in ("ours", "hf"):
        qq, kk = (t.detach().clone().requires_grad_(True) for t in (q, k))
        q_norm, k_norm = modules(wq, wk)
        if path == "ours":
            out = ours(qq, kk, q_norm.weight, k_norm.weight, EPS, EPS, cos, sin)
        else:
            out = hf(qq, kk, q_norm, k_norm, cos, sin)
        generator = torch.Generator().manual_seed(7)
        grads = [torch.randn(o.transpose(1, 2).shape, generator=generator).bfloat16().to(o.device, o.dtype)
                 .transpose(1, 2) for o in out]                                  # [B, H, T, D] grads seen as [B, T, H, D]
        torch.autograd.backward(out, grads)
        results.append((out, (qq.grad, kk.grad, q_norm.weight.grad, k_norm.weight.grad)))
    return results


# --------------------------------------------------------------------------- #
# The Triton kernel against the HF modules
# --------------------------------------------------------------------------- #

@needs_gpu
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
@pytest.mark.parametrize("shape", [(2, 37, 16, 8, 128), (3, 5, 3, 1, 32), (1, 129, 4, 4, 64)])
@pytest.mark.parametrize("per_example_tables", [False, True])
def test_the_fused_pass_matches_the_modules(dtype, shape, per_example_tables):
    batch, tokens, hq, hk, width = shape
    values = inputs(batch, tokens, hq, hk, width, "cuda", dtype)
    cos, sin = tables(batch if per_example_tables else 1, tokens, width, "cuda", dtype)
    (out, grads), (expected, expected_grads) = run_both(values, cos, sin)
    for a, b in zip(out, expected):
        assert a.dtype == b.dtype and a.shape == b.shape
        close(a, b, dtype)
    for a, b in zip(grads, expected_grads):
        assert a is not None and a.dtype == b.dtype and a.shape == b.shape
        close(a, b, dtype)


@needs_gpu
def test_an_fp32_norm_weight_on_a_bf16_input_gives_fp32_like_the_modules():
    values = inputs(2, 23, 8, 2, 128, "cuda", torch.bfloat16, weight_dtype=torch.float32)
    cos, sin = tables(1, 23, 128, "cuda", torch.bfloat16)
    (out, grads), (expected, expected_grads) = run_both(values, cos, sin)
    assert out[0].dtype == expected[0].dtype == torch.float32
    for a, b in zip(out, expected):
        close(a, b, torch.bfloat16)
    for a, b in zip(grads, expected_grads):
        assert a.dtype == b.dtype
        close(a, b, torch.bfloat16)


@needs_gpu
def test_in_bf16_the_output_is_the_two_kernels_bit_for_bit():
    q, k, wq, wk = inputs(2, 41, 16, 8, 128, "cuda", torch.bfloat16)
    cos, sin = tables(1, 41, 128, "cuda", torch.bfloat16)
    ours = fused.qk_norm_rope(q, k, wq, wk, EPS, EPS, cos, sin)
    two = rope.apply_rotary(rmsnorm.rms_norm(q, wq, EPS).transpose(1, 2), rmsnorm.rms_norm(k, wk, EPS).transpose(1, 2),
                            cos, sin)
    assert torch.equal(ours[0], two[0].transpose(1, 2)) and torch.equal(ours[1], two[1].transpose(1, 2))


@needs_gpu
def test_in_bf16_the_gradients_are_closer_to_exact_maths_than_the_modules():
    """One fp32 pass rounded once: every gradient on average no further from the float64 maths than the modules'
    bf16 chain (the largest error is the last rounding of the largest values for both)."""
    values = inputs(2, 64, 16, 8, 128, "cuda", torch.bfloat16)
    cos, sin = tables(1, 64, 128, "cuda", torch.bfloat16)
    (_, grads), (_, expected_grads) = run_both(values, cos, sin)
    exact_values = [v.double() for v in values]
    (_, truth), _ = run_both(exact_values, cos.double(), sin.double(), ours=fused.reference)
    for ours, theirs, exact in zip(grads, expected_grads, truth):
        assert (ours.double() - exact).abs().mean() <= (theirs.double() - exact).abs().mean()


@needs_gpu
def test_unusual_shapes_fall_back_to_the_modules_maths():
    values = inputs(2, 9, 4, 2, 96, "cuda", torch.float32)          # half 48: not a power of two
    assert not fused.usable(*values, *tables(1, 9, 96, "cuda", torch.float32))
    (out, grads), (expected, expected_grads) = run_both(values, *tables(1, 9, 96, "cuda", torch.float32))
    for a, b in zip((*out, *grads), (*expected, *expected_grads)):
        torch.testing.assert_close(a, b)


# --------------------------------------------------------------------------- #
# The fallbacks: the modules (the weights' sums up to their order)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("dtype", [torch.float32, torch.bfloat16])
def test_the_fallback_is_the_modules(device, dtype, monkeypatch):
    monkeypatch.setenv(runtime.FORCE_FALLBACK, "fallback")
    values = inputs(2, 13, 4, 2, 32, device, dtype)
    (out, grads), (expected, expected_grads) = run_both(values, *tables(2, 13, 32, device, dtype))
    for a, b in zip((*out, *grads[:2]), (*expected, *expected_grads[:2])):
        assert torch.equal(a, b)
    for a, b in zip(grads[2:], expected_grads[2:]):             # the same sum over [B, T, H] in another order
        close(a, b, dtype)


# --------------------------------------------------------------------------- #
# Whole tiny Qwen3 models
# --------------------------------------------------------------------------- #

def qwen3_model(device, quantised, base_dtype=torch.float32, dropout=0.0):
    from peft import LoraConfig, get_peft_model
    torch.manual_seed(4)
    config = qwen3.Qwen3Config(vocab_size=97, hidden_size=128, intermediate_size=192, num_hidden_layers=2,
                               num_attention_heads=4, num_key_value_heads=2, head_dim=32, max_position_embeddings=128)
    model = qwen3.Qwen3ForCausalLM(config)
    with torch.no_grad():                                         # norms away from 1: their gradients matter
        for name, param in model.named_parameters():
            if name.endswith(("q_norm.weight", "k_norm.weight")):
                param.copy_(1 + torch.randn(param.shape, generator=torch.Generator().manual_seed(len(name))) * 0.3)
    if quantised:
        bnb = pytest.importorskip("bitsandbytes")
        for module in list(model.modules()):
            for name, child in list(module.named_children()):
                if isinstance(child, torch.nn.Linear) and name != "lm_head":
                    layer = bnb.nn.Linear4bit(child.in_features, child.out_features, bias=False,
                                              compute_dtype=torch.bfloat16, quant_type="nf4")
                    layer.weight = bnb.nn.Params4bit(child.weight.data.clone(), requires_grad=False, quant_type="nf4")
                    setattr(module, name, layer)
    else:
        model = model.to(base_dtype)
    model = get_peft_model(model.to(device), LoraConfig(r=4, lora_alpha=8, lora_dropout=dropout, target_modules=[
        "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    for index, (name, param) in enumerate(model.named_parameters()):
        if "lora_B" in name:
            values = torch.randn(param.shape, generator=torch.Generator().manual_seed(index)) * 0.05
            with torch.no_grad():
                param.copy_(values.to(param.device, param.dtype))
        if not quantised and name.endswith(("q_norm.weight", "k_norm.weight")):
            param.requires_grad_(True)                            # a LoRA whose norms are trained too
    return model


def train_once(model, device, names, checkpointed, autocast):
    if checkpointed:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    model.train()
    applied = patch.apply(model, names)
    ids = torch.randint(0, 97, (2, 19), generator=torch.Generator().manual_seed(9)).to(device)
    torch.manual_seed(31)
    with torch.autocast(device, dtype=torch.bfloat16, enabled=autocast):
        loss = model(input_ids=ids, labels=ids, attention_mask=torch.ones_like(ids)).loss
    loss.backward()
    return applied, float(loss.detach()), {n: p.grad.float() for n, p in model.named_parameters() if p.grad is not None}


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("checkpointed", [False, True])
@pytest.mark.parametrize("dropout", [0.0, 0.3])
def test_inside_the_fused_qlora_attention_the_model_trains_the_same(device, checkpointed, dropout):
    pytest.importorskip("bitsandbytes")
    names = ["qlora_qkv", "qlora_mlp", "qlora_linear"]
    results = [train_once(qwen3_model(device, True, dropout=dropout), device, extra + names, checkpointed, True)
               for extra in ([], ["qk_norm_rope"])]
    (applied, plain, plain_grads), (fused_applied, ours, ours_grads) = results
    assert "qk_norm_rope" not in applied and "qk_norm_rope" in fused_applied
    assert ours == pytest.approx(plain, abs=2e-3)
    assert ours_grads.keys() == plain_grads.keys() and len(plain_grads) == 2 * 7 * 2
    for name, grad in plain_grads.items():
        torch.testing.assert_close(ours_grads[name], grad, atol=float(grad.abs().max()) * 2e-2, rtol=0)


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("base_dtype", [torch.float32, torch.bfloat16])
def test_a_lora_with_trained_norms_trains_the_same(device, base_dtype):
    results = [train_once(qwen3_model(device, False, base_dtype), device, names, False, False)
               for names in ([], ["qk_norm_rope"])]
    (_, plain, plain_grads), (applied, ours, ours_grads) = results
    assert applied == ["qk_norm_rope"]
    assert ours == pytest.approx(plain, abs=1e-4 if base_dtype == torch.float32 else 2e-2)
    norms = [n for n in plain_grads if n.endswith(("q_norm.weight", "k_norm.weight"))]
    assert len(norms) == 4 and plain_grads.keys() == ours_grads.keys()
    for name, grad in plain_grads.items():
        tolerance = 1e-4 if base_dtype == torch.float32 else 5e-2
        torch.testing.assert_close(ours_grads[name], grad, atol=float(grad.abs().max()) * tolerance, rtol=0)


def test_families_without_q_k_norms_are_left_alone():
    from tests.support import tiny_causal_lm as tiny
    assert patch.apply(tiny.model("llama", vocab=97, hidden=32), ["qk_norm_rope"]) == []
