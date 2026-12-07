"""
FEAT-16, scripts/training/nvfp4_export.py: the E2M1 rounding (the grid, ties to the even code, the clamp, the sign),
the nibble order of the packing, the FP8 block scales and the global scale against a float32 reference written here,
the error bound of the round trip, which tensors are quantized / kept / ignored (fused groups whole), and a tiny model
folder converted end to end (sharded, its config, its report, the source untouched, the refusals). CPU only, tiny
random tensors; skipped without torch + safetensors (the engine's Python). compressed-tensors, where installed, reads
the packed bytes back the same way (skipped here: it is not installed).
"""

from __future__ import annotations

import hashlib
import importlib
import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
nvfp4 = importlib.import_module("nvfp4_export")
torch = pytest.importorskip("torch")
safetensors_torch = pytest.importorskip("safetensors.torch")

GRID = torch.tensor([0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0])


def reference_quantize(weight: torch.Tensor, scale_global: float):
    """The format's arithmetic in plain float32, written independently of the module: per block of 16, the scale
    global x amax / 6 rounded to E4M3, then each value / (scale / global) to the nearest grid value (argmin)."""
    rows, cols = weight.shape
    blocks = weight.float().reshape(rows, cols // 16, 16)
    scale = (blocks.abs().amax(-1) * (scale_global / 6.0)).clamp(2.0 ** -9, 448.0).to(torch.float8_e4m3fn).float()
    scaled = (blocks / (scale / scale_global).unsqueeze(-1)).clamp(-6.0, 6.0)
    distance = (scaled.abs().unsqueeze(-1) - GRID).abs()
    tied = distance == distance.min(-1, keepdim=True).values
    even = tied & (torch.arange(8) % 2 == 0)                         # a tie goes to the even code
    nearest = torch.where(even.any(-1), even.float().argmax(-1), tied.float().argmax(-1))
    values = GRID[nearest] * torch.sign(scaled)
    return (values * (scale / scale_global).unsqueeze(-1)).reshape(rows, cols), scale


def test_rounding_to_the_e2m1_grid_ties_to_even_and_the_sign_bit():
    values = torch.tensor([0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, -0.5, -6.0])
    assert torch.equal(nvfp4.fp4_values(nvfp4.fp4_codes(values)), values)
    assert nvfp4.fp4_codes(values).tolist() == [0, 1, 2, 3, 4, 5, 6, 7, 9, 15]
    ties = torch.tensor([0.25, 0.75, 1.25, 1.75, 2.5, 3.5, 5.0])
    assert nvfp4.fp4_values(nvfp4.fp4_codes(ties)).tolist() == [0.0, 1.0, 1.0, 2.0, 2.0, 4.0, 4.0]
    assert nvfp4.fp4_codes(-ties).tolist() == [8, 10, 10, 12, 12, 14, 14]             # the same ties below zero
    assert nvfp4.fp4_codes(torch.tensor([0.0, -0.0, 1e-30, -1e-30])).tolist() == [0, 0, 0, 8]
    torch.manual_seed(1)
    many = torch.randn(100_000) * 3                                    # against a nearest-grid search with sign
    expected = (many.abs().clamp(max=6).unsqueeze(-1) - GRID).abs().argmin(-1) | ((many < 0).long() << 3)
    assert torch.equal(nvfp4.fp4_codes(many).long(), expected)
    near = torch.tensor([0.26, 0.74, 1.26, 1.74, 2.51, 3.49, 5.01, 7.5, -100.0, -0.1])
    assert nvfp4.fp4_values(nvfp4.fp4_codes(near)).tolist() == [0.5, 0.5, 1.5, 1.5, 3.0, 3.0, 6.0, 6.0, -6.0, -0.0]


def test_two_codes_per_byte_the_even_element_in_the_low_nibble():
    codes = torch.tensor([[1, 2, 3, 4, 15, 0]], dtype=torch.uint8)
    packed = nvfp4.pack_nibbles(codes)
    assert packed.dtype == torch.uint8 and packed.tolist() == [[0x21, 0x43, 0x0F]]
    assert torch.equal(nvfp4.unpack_nibbles(packed), codes)
    every = torch.arange(256, dtype=torch.uint8).reshape(4, 64)
    assert torch.equal(nvfp4.pack_nibbles(nvfp4.unpack_nibbles(every)), every)


def test_the_global_scale_is_a_divisor_and_safe_for_zero():
    assert nvfp4.global_scale(2.0).dtype == torch.float32 and float(nvfp4.global_scale(2.0)) == 448 * 6 / 2.0
    assert float(nvfp4.global_scale(0.0)) == 1.0 and float(nvfp4.global_scale(float("nan"))) == 1.0
    assert float(nvfp4.global_scale(1e-45)) == 1.0                            # 2688 / tiny overflows: 1.0


@pytest.mark.parametrize("shape, spread", [((8, 64), 0.02), ((33, 160), 1.0), ((4, 16), 300.0)])
def test_block_scales_and_values_match_the_float32_reference(shape, spread):
    torch.manual_seed(sum(shape))
    weight = (torch.randn(shape) * spread * torch.logspace(-2, 0, shape[1])).to(torch.bfloat16)
    scale_global = nvfp4.global_scale(float(weight.abs().max().float()))
    packed, scales = nvfp4.quantize_weight(weight, scale_global)
    assert packed.shape == (shape[0], shape[1] // 2) and packed.dtype == torch.uint8
    assert scales.shape == (shape[0], shape[1] // 16) and scales.dtype == torch.float8_e4m3fn
    expected, expected_scales = reference_quantize(weight, float(scale_global))
    assert torch.equal(scales.float(), expected_scales)
    restored = nvfp4.dequantize_weight(packed, scales, scale_global)
    assert torch.equal(restored, expected)
    assert float(scales.float().max()) <= 448.0 and float(scales.float().min()) > 0


def test_round_trip_error_bounds():
    """Each value within one block divisor (the widest half gap, 4 -> 6, plus E4M3's rounding of the scale);
    a Gaussian weight's relative RMS error near FP4's ~0.09."""
    torch.manual_seed(3)
    weight = torch.randn(256, 512) * 0.03
    scale_global = nvfp4.global_scale(float(weight.abs().max()))
    packed, scales = nvfp4.quantize_weight(weight, scale_global)
    restored = nvfp4.dequantize_weight(packed, scales, scale_global)
    divisor = (scales.float() / scale_global).repeat_interleave(16, dim=1)
    assert bool(((weight - restored).abs() <= divisor * 1.0001).all())
    relative = float((weight - restored).norm() / weight.norm())
    assert 0.05 < relative < 0.12
    assert nvfp4.dequantize_weight(packed, scales, scale_global, torch.bfloat16).dtype == torch.bfloat16


def test_zeros_and_an_input_dimension_not_a_multiple_of_16():
    zeros = torch.zeros(4, 32)
    packed, scales = nvfp4.quantize_weight(zeros, nvfp4.global_scale(0.0))
    assert int(packed.sum()) == 0 and bool((scales.float() > 0).all())
    assert torch.equal(nvfp4.dequantize_weight(packed, scales, nvfp4.global_scale(0.0)), zeros)
    with pytest.raises(ValueError, match="multiple of 16"):
        nvfp4.quantize_weight(torch.ones(4, 40), nvfp4.global_scale(1.0))


def test_what_is_quantized_kept_or_ignored():
    entries = {
        "model.embed_tokens.weight": ((100, 64), True), "lm_head.weight": ((100, 64), True),
        "model.norm.weight": ((64,), True), "model.layers.0.input_layernorm.weight": ((64,), True),
        "model.layers.0.self_attn.q_proj.weight": ((64, 64), True),
        "model.layers.0.self_attn.q_proj.bias": ((64,), True),
        "model.layers.0.self_attn.k_proj.weight": ((32, 64), True),
        "model.layers.0.self_attn.v_proj.weight": ((32, 64), True),
        "model.layers.0.mlp.gate.weight": ((8, 64), True),
        "model.layers.0.mlp.experts.0.down_proj.weight": ((64, 128), True),
        "model.visual.blocks.0.attn.proj.weight": ((64, 64), True),
        "model.layers.1.mlp.gate_proj.weight": ((128, 64), True), "model.layers.1.mlp.up_proj.weight": ((128, 72), True),
        "model.layers.1.mlp.down_proj.weight": ((64, 128), True), "model.layers.1.counts.weight": ((4, 64), False)}
    actions = nvfp4.plan_tensors(entries)
    quantized = sorted(name for name, (action, _) in actions.items() if action == "quantize")
    assert quantized == ["model.layers.0.mlp.experts.0.down_proj.weight", "model.layers.0.self_attn.k_proj.weight",
                         "model.layers.0.self_attn.q_proj.weight", "model.layers.0.self_attn.v_proj.weight",
                         "model.layers.1.mlp.down_proj.weight"]
    assert actions["lm_head.weight"] == ("ignore", "lm_head stays 16-bit")
    assert actions["model.embed_tokens.weight"][0] == actions["model.norm.weight"][0] == "keep"
    assert actions["model.layers.0.mlp.gate.weight"] == ("ignore", "MoE router")
    assert actions["model.visual.blocks.0.attn.proj.weight"][0] == "ignore"
    assert actions["model.layers.1.mlp.up_proj.weight"][0] == "ignore"                    # 72 % 16
    assert actions["model.layers.1.mlp.gate_proj.weight"] == ("ignore", "a fused sibling stays 16-bit")
    assert actions["model.layers.1.counts.weight"][0] == "keep"                          # not floating
    config = nvfp4.quantization_config(["model.layers.0.mlp.gate"])
    assert config["ignore"] == ["lm_head", "model.layers.0.mlp.gate"]


def tiny_model(root, dtype=torch.float32, extra_config=None):
    """A Llama-shaped folder: embeddings, 2 layers (q/k/v/o, gate/up/down, norms), lm_head, a tokenizer file."""
    torch.manual_seed(0)
    root.mkdir(parents=True)
    hidden, inner, vocab = 64, 96, 50
    tensors = {"model.embed_tokens.weight": torch.randn(vocab, hidden), "model.norm.weight": torch.ones(hidden),
               "lm_head.weight": torch.randn(vocab, hidden)}
    for layer in range(2):
        prefix = f"model.layers.{layer}"
        for name, shape, spread in (("self_attn.q_proj", (hidden, hidden), 0.05), ("self_attn.k_proj", (32, hidden), 0.2),
                                    ("self_attn.v_proj", (32, hidden), 0.01), ("self_attn.o_proj", (hidden, hidden), 0.05),
                                    ("mlp.gate_proj", (inner, hidden), 0.05), ("mlp.up_proj", (inner, hidden), 0.08),
                                    ("mlp.down_proj", (hidden, inner), 0.05)):
            tensors[f"{prefix}.{name}.weight"] = torch.randn(shape) * spread
        tensors[f"{prefix}.input_layernorm.weight"] = torch.ones(hidden)
        tensors[f"{prefix}.post_attention_layernorm.weight"] = torch.ones(hidden)
    tensors = {name: value.to(dtype) for name, value in tensors.items()}
    safetensors_torch.save_file(tensors, str(root / "model.safetensors"), metadata={"format": "pt"})
    config = {"model_type": "llama", "torch_dtype": str(dtype).replace("torch.", ""), "hidden_size": hidden,
              **(extra_config or {})}
    (root / "config.json").write_text(json.dumps(config))
    (root / "tokenizer.json").write_text("{}")
    return root, tensors


def digest(folder):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())}


def load_folder(folder):
    from safetensors.torch import load_file

    tensors = {}
    for path in sorted(folder.glob("*.safetensors")):
        tensors.update(load_file(str(path)))
    return tensors


def test_a_tiny_model_folder_end_to_end(tmp_path):
    model, original = tiny_model(tmp_path / "merged")
    before = digest(model)
    lines = []
    report = nvfp4.convert(model, tmp_path / "nvfp4", shard_mb=0.01, progress=lines.append)
    out = tmp_path / "nvfp4"
    assert digest(model) == before                                                  # the source is never written
    assert report["quantized"] == 14 and report["format"] == "nvfp4-pack-quantized" and report["scheme"] == "NVFP4A16"
    assert len(report["files"]) > 1 and (out / "model.safetensors.index.json").is_file()
    assert (out / "tokenizer.json").is_file() and report["copied"] == ["tokenizer.json"] and lines
    index = json.loads((out / "model.safetensors.index.json").read_text())["weight_map"]
    tensors = load_folder(out)
    assert set(index) == set(tensors)
    config = json.loads((out / "config.json").read_text())
    quant = config["quantization_config"]
    assert config["torch_dtype"] == "bfloat16" and quant["quant_method"] == "compressed-tensors"
    assert quant["format"] == "nvfp4-pack-quantized" and quant["quantization_status"] == "compressed"
    group = quant["config_groups"]["group_0"]
    assert group["targets"] == ["Linear"] and group["input_activations"] is None
    assert group["weights"] == {"num_bits": 4, "type": "float", "symmetric": True, "group_size": 16,
                                "strategy": "tensor_group", "block_structure": None, "dynamic": False,
                                "actorder": None, "observer": "minmax", "observer_kwargs": {}}
    assert quant["ignore"] == ["lm_head"]
    for name in ("model.embed_tokens.weight", "lm_head.weight", "model.norm.weight"):
        assert tensors[name].dtype == torch.bfloat16 and torch.equal(tensors[name], original[name].to(torch.bfloat16))
    for name, weight in original.items():
        module = name[: -len(".weight")]
        if f"{module}.weight_packed" not in tensors:
            continue
        assert name not in tensors and tensors[f"{module}.weight_packed"].dtype == torch.uint8
        assert tensors[f"{module}.weight_scale"].dtype == torch.float8_e4m3fn
        scale_global = tensors[f"{module}.weight_global_scale"]
        assert scale_global.dtype == torch.float32 and scale_global.shape == (1,)
        restored = nvfp4.dequantize_weight(tensors[f"{module}.weight_packed"], tensors[f"{module}.weight_scale"],
                                           scale_global)
        assert float((weight - restored).norm() / weight.norm()) < 0.13
    for layer in range(2):                                       # fused siblings share their global scale
        prefix = f"model.layers.{layer}"
        qkv = {float(tensors[f"{prefix}.self_attn.{p}_proj.weight_global_scale"]) for p in "qkv"}
        gate_up = {float(tensors[f"{prefix}.mlp.{p}_proj.weight_global_scale"]) for p in ("gate", "up")}
        assert len(qkv) == 1 and len(gate_up) == 1
        largest = max(float(original[f"{prefix}.self_attn.{p}_proj.weight"].abs().max()) for p in "qkv")
        assert qkv.pop() == pytest.approx(448 * 6 / largest, rel=1e-6)
        own = float(tensors[f"{prefix}.self_attn.o_proj.weight_global_scale"])
        assert own == pytest.approx(448 * 6 / float(original[f"{prefix}.self_attn.o_proj.weight"].abs().max()))
    written = json.loads((out / "nvfp4_export.json").read_text())
    assert written["quantized"] == 14 and 0 < written["relative_error"]["overall"] < 0.13
    assert written["relative_error"]["max"] >= written["relative_error"]["mean"]


def test_a_bfloat16_source_keeps_its_dtype_and_one_shard(tmp_path):
    model, original = tiny_model(tmp_path / "m", torch.bfloat16)
    report = nvfp4.convert(model, tmp_path / "o")
    assert report["files"] == ["model.safetensors"] and not (tmp_path / "o" / "model.safetensors.index.json").exists()
    config = json.loads((tmp_path / "o" / "config.json").read_text())
    assert config["torch_dtype"] == "bfloat16"
    assert torch.equal(load_folder(tmp_path / "o")["model.embed_tokens.weight"], original["model.embed_tokens.weight"])


def test_refusals_and_replacing_an_earlier_export(tmp_path):
    model, _ = tiny_model(tmp_path / "m")
    with pytest.raises(ValueError, match="contain each other"):
        nvfp4.convert(model, model / "inside")
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "notes.txt").write_text("mine")
    with pytest.raises(ValueError, match="not empty"):
        nvfp4.convert(model, busy, replace=True)                      # not an earlier export: never removed
    assert (busy / "notes.txt").read_text() == "mine"
    nvfp4.convert(model, tmp_path / "o")
    with pytest.raises(ValueError, match="--replace"):
        nvfp4.convert(model, tmp_path / "o")
    assert nvfp4.convert(model, tmp_path / "o", replace=True)["quantized"] == 14
    quantized, _ = tiny_model(tmp_path / "q", extra_config={"quantization_config": {"quant_method": "gptq"}})
    with pytest.raises(ValueError, match="already quantized"):
        nvfp4.convert(quantized, tmp_path / "q-out")
    gpt2, _ = tiny_model(tmp_path / "g", extra_config={"model_type": "gpt2"})
    with pytest.raises(ValueError, match="Conv1D"):
        nvfp4.convert(gpt2, tmp_path / "g-out")
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "config.json").write_text("{}")
    with pytest.raises(ValueError, match="no safetensors"):
        nvfp4.convert(empty, tmp_path / "e-out")
    assert nvfp4.main(["--model", str(empty), "--out", str(tmp_path / "e-out")]) == 2


def test_main_prints_the_summary(tmp_path, capsys):
    model, _ = tiny_model(tmp_path / "m")
    assert nvfp4.main(["--model", str(model), "--out", str(tmp_path / "o")]) == 0
    assert "NVFP4 folder written" in capsys.readouterr().out


def test_compressed_tensors_reads_the_packing_the_same_way():
    helpers = pytest.importorskip("compressed_tensors.compressors.nvfp4.helpers")
    codes = torch.randint(0, 16, (8, 32), dtype=torch.uint8)
    unpacked = helpers.unpack_fp4_from_uint8(nvfp4.pack_nibbles(codes), 8, 32, dtype=torch.float32)
    assert torch.equal(unpacked, nvfp4.fp4_values(codes))
