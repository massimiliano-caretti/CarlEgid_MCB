"""
The fused QLoRA projection (scripts/training/carlegid_kernels/qlora_linear.py, TRK-1): a peft LoRA layer around a
bitsandbytes 4-bit Linear gives the same output and the same gradients (input, A, B) through the fused step as
through its own forward, in bf16 under autocast and with an fp32 input (the fp32 residual stream), at odd token
counts, with and without bias; the cases it does not cover (dropout, disabled adapters) go to the original forward.
The fused MLP (qlora_mlp.py: gate and up in one GEMM, the activation and down in the same step) and the fused q / k / v
(qlora_qkv.py) against the same layers unfused, in tiny 4-bit Llama and Qwen3 models.
CPU always (bitsandbytes' CPU 4-bit path), CUDA when present.
"""

from __future__ import annotations

import importlib

import pytest

torch = pytest.importorskip("torch")
bnb = pytest.importorskip("bitsandbytes")
pytest.importorskip("peft")

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("training")
qlora = importlib.import_module("carlegid_kernels.qlora_linear")
patch = importlib.import_module("carlegid_kernels.patch")
DEVICES = ["cpu"] + (["cuda"] if torch.cuda.is_available() else [])


class Tiny(torch.nn.Module):
    def __init__(self, inner: int, outer: int, bias: bool):
        super().__init__()
        self.proj = bnb.nn.Linear4bit(inner, outer, bias=bias, compute_dtype=torch.bfloat16, quant_type="nf4",
                                      compress_statistics=True)

    def forward(self, x):
        return self.proj(x)


def layer(device, inner=192, outer=320, bias=False, dropout=0.0, seed=3):
    from peft import LoraConfig, get_peft_model
    torch.manual_seed(seed)
    model = Tiny(inner, outer, bias)
    with torch.no_grad():
        model.proj.weight = bnb.nn.Params4bit(torch.randn(outer, inner) * 0.05, requires_grad=False,
                                              quant_type="nf4", compress_statistics=True)
        if bias:
            model.proj.bias = torch.nn.Parameter(torch.randn(outer) * 0.1, requires_grad=False)
    model = model.to(device)
    model = get_peft_model(model, LoraConfig(r=8, lora_alpha=24, target_modules=["proj"], lora_dropout=dropout))
    for name, param in model.named_parameters():
        if "lora_B" in name:
            values = torch.randn(param.shape, generator=torch.Generator().manual_seed(11)) * 0.05
            with torch.no_grad():
                param.copy_(values.to(param.device, param.dtype))
    return model


def run(model, x, autocast):
    x = x.clone().requires_grad_(True)
    with torch.autocast(x.device.type, dtype=torch.bfloat16, enabled=autocast):
        y = model(x)
    (y.float() * torch.linspace(-1, 1, y.shape[-1], device=x.device)).sum().backward()
    grads = {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}
    return y.detach().float(), x.grad.float(), grads


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("dtype", [torch.bfloat16, torch.float32])
@pytest.mark.parametrize("bias", [False, True])
def test_the_fused_step_equals_the_peft_layer(device, dtype, bias):
    x = torch.randn(3, 37, 192, device=device, dtype=dtype)
    plain = run(layer(device, bias=bias), x, autocast=True)
    model = layer(device, bias=bias)
    assert patch._patch_qlora(model) == 1
    fused = run(model, x, autocast=True)
    scale = plain[0].abs().max()
    torch.testing.assert_close(fused[0], plain[0], atol=float(scale) * 2e-2, rtol=0)
    torch.testing.assert_close(fused[1], plain[1], atol=float(plain[1].abs().max()) * 2e-2, rtol=0)
    assert fused[2].keys() == plain[2].keys() and len(plain[2]) == 2
    for name, grad in plain[2].items():
        torch.testing.assert_close(fused[2][name], grad, atol=float(grad.abs().max()) * 2e-2, rtol=0)
    assert fused[1].dtype == torch.float32


@pytest.mark.parametrize("device", DEVICES)
def test_the_fused_step_is_closer_to_fp32_maths_than_bf16_rounding_allows(device):
    model = layer(device)
    patch._patch_qlora(model)
    inner = model.base_model.model.proj
    full = bnb.functional.dequantize_4bit(inner.base_layer.weight, inner.base_layer.weight.quant_state).float()
    x = torch.randn(53, 192, device=device)
    a, b = inner.lora_A["default"].weight, inner.lora_B["default"].weight
    exact = x.bfloat16().float() @ full.t() + (x.bfloat16().float() @ a.bfloat16().float().t()) @ \
        b.bfloat16().float().t() * inner.scaling["default"]
    with torch.autocast(device, dtype=torch.bfloat16):
        y = model(x).float()
    assert (y - exact).abs().max() <= exact.abs().max() * 2 ** -7


@pytest.mark.parametrize("device", DEVICES)
def test_uncovered_cases_use_the_original_forward(device):
    model = layer(device, dropout=0.1)
    patch._patch_qlora(model)
    inner = model.base_model.model.proj
    x = torch.randn(4, 192, device=device)
    assert qlora._covered(inner, x, {}) == ""
    clean = layer(device)
    patch._patch_qlora(clean)
    inner = clean.base_model.model.proj
    assert qlora._covered(inner, x, {}) == "default"
    with clean.disable_adapter():
        assert qlora._covered(inner, x, {}) == ""
    assert patch._patch_qlora(clean) == 0                       # patched once


def quantised(inner, outer, seed):
    layer = bnb.nn.Linear4bit(inner, outer, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4")
    weight = torch.randn(outer, inner, generator=torch.Generator().manual_seed(seed)) * 0.05
    layer.weight = bnb.nn.Params4bit(weight, requires_grad=False, quant_type="nf4", compress_statistics=True)
    return layer


class TinyMLP(torch.nn.Module):
    def __init__(self, hidden=128, inner=320):
        super().__init__()
        self.gate_proj, self.up_proj = quantised(hidden, inner, 1), quantised(hidden, inner, 2)
        self.down_proj, self.act_fn = quantised(inner, hidden, 3), torch.nn.SiLU()

    def forward(self, x):
        return self.down_proj(self.act_fn(self.gate_proj(x)) * self.up_proj(x))


def mlp(device):
    from peft import LoraConfig, get_peft_model
    torch.manual_seed(0)                                         # the same LoRA A in every copy
    model = get_peft_model(TinyMLP().to(device), LoraConfig(r=8, lora_alpha=16, lora_dropout=0.0,
                                                             target_modules=["gate_proj", "up_proj", "down_proj"]))
    for index, (name, param) in enumerate(model.named_parameters()):
        if "lora_B" in name:
            values = torch.randn(param.shape, generator=torch.Generator().manual_seed(20 + index)) * 0.05
            with torch.no_grad():
                param.copy_(values.to(param.device, param.dtype))
    return model


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("dtype", [torch.bfloat16, torch.float32])
def test_the_fused_mlp_equals_three_peft_layers(device, dtype):
    x = torch.randn(2, 29, 128, device=device, dtype=dtype)
    plain = run(mlp(device), x, autocast=True)
    model = mlp(device)
    assert patch._patch_qlora_mlp(model) == 1
    fused = run(model, x, autocast=True)
    torch.testing.assert_close(fused[0], plain[0], atol=float(plain[0].abs().max()) * 2e-2, rtol=0)
    torch.testing.assert_close(fused[1], plain[1], atol=float(plain[1].abs().max()) * 2e-2, rtol=0)
    assert fused[2].keys() == plain[2].keys() and len(plain[2]) == 6
    for name, grad in plain[2].items():
        torch.testing.assert_close(fused[2][name], grad, atol=float(grad.abs().max()) * 3e-2, rtol=0)


def test_an_mlp_with_dropout_keeps_its_own_forward():
    from peft import LoraConfig, get_peft_model
    model = get_peft_model(TinyMLP(), LoraConfig(r=4, lora_alpha=8, lora_dropout=0.1,
                                                 target_modules=["gate_proj", "up_proj", "down_proj"]))
    patch._patch_qlora_mlp(model)
    inner = model.base_model.model
    assert importlib.import_module("carlegid_kernels.qlora_mlp")._adapters(inner, torch.zeros(1, 128)) is None


@pytest.mark.parametrize("device", DEVICES)
def test_a_residual_writer_gives_its_output_in_fp32_without_bf16_rounding(device):
    model = layer(device)
    patch._patch_qlora(model)
    inner = model.base_model.model.proj
    x = torch.randn(41, 192, device=device)
    with torch.autocast(device, dtype=torch.bfloat16):
        rounded = model(x)
        inner.carlegid_wide_output = True
        wide = model(x)
    assert rounded.dtype == torch.bfloat16 and wide.dtype == torch.float32
    torch.testing.assert_close(wide.bfloat16().float(), rounded.float(), atol=float(rounded.abs().max()) * 2e-2,
                               rtol=0)
    assert (wide - wide.bfloat16().float()).abs().max() > 0       # it kept bits bf16 would drop


def quantised_model(kind, device):
    """A tiny Llama / Qwen3 whose linear layers are 4-bit, with LoRA on all of them."""
    from peft import LoraConfig, get_peft_model
    from transformers import LlamaConfig, LlamaForCausalLM, Qwen3Config, Qwen3ForCausalLM
    torch.manual_seed(4)
    classes = {"llama": (LlamaConfig, LlamaForCausalLM), "qwen3": (Qwen3Config, Qwen3ForCausalLM)}
    config_class, model_class = classes[kind]
    model = model_class(config_class(vocab_size=97, hidden_size=128, intermediate_size=192, num_hidden_layers=2,
                                     num_attention_heads=4, num_key_value_heads=2, head_dim=32,
                                     max_position_embeddings=128))
    for module in list(model.modules()):
        for name, child in list(module.named_children()):
            if isinstance(child, torch.nn.Linear) and name != "lm_head":
                layer = bnb.nn.Linear4bit(child.in_features, child.out_features, bias=False,
                                          compute_dtype=torch.bfloat16, quant_type="nf4")
                layer.weight = bnb.nn.Params4bit(child.weight.data.clone(), requires_grad=False, quant_type="nf4")
                setattr(module, name, layer)
    model = model.to(device)
    model = get_peft_model(model, LoraConfig(r=4, lora_alpha=8, lora_dropout=0.0, target_modules=[
        "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    for index, (name, param) in enumerate(model.named_parameters()):
        if "lora_B" in name:
            values = torch.randn(param.shape, generator=torch.Generator().manual_seed(index)) * 0.05
            with torch.no_grad():
                param.copy_(values.to(param.device, param.dtype))
    return model


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize("kind", ["llama", "qwen3"])
@pytest.mark.parametrize("checkpointed", [False, True])
def test_the_fused_qkv_and_mlp_train_like_the_peft_model(device, kind, checkpointed):
    generator = torch.Generator().manual_seed(9)
    ids = torch.randint(0, 97, (2, 19), generator=generator).to(device)
    batch = {"input_ids": ids, "labels": ids, "attention_mask": torch.ones_like(ids)}
    results = []
    for names in ([], ["qlora_qkv", "qlora_mlp", "qlora_linear"]):
        model = quantised_model(kind, device)
        if checkpointed:                                          # the recomputation skips the down GEMM
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
            model.enable_input_require_grads()
            model.train()
        if names:
            assert sorted(patch.apply(model, names)) == sorted(names)
        with torch.autocast(device, dtype=torch.bfloat16):
            loss = model(**batch).loss
        loss.backward()
        results.append((float(loss), {n: p.grad.float() for n, p in model.named_parameters() if p.grad is not None}))
    (plain, plain_grads), (fused, fused_grads) = results
    assert fused == pytest.approx(plain, abs=2e-2)
    assert fused_grads.keys() == plain_grads.keys() and len(plain_grads) == 2 * 7 * 2
    for name, grad in plain_grads.items():
        torch.testing.assert_close(fused_grads[name], grad, atol=float(grad.abs().max()) * 5e-2, rtol=0)
