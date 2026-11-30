"""
TRK2-F, scripts/training/lora_merge.py --rounding: the stochastic rounding to bfloat16 (only the two neighbours,
unbiased, seeded, the same bits on CUDA as on the CPU, infinities and NaN kept), the fold of a LoRA adapter against
a float32 merge, and the three roundings through main() on a tiny CPU model. Skipped without torch (+ peft).
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("training")
merge = importlib.import_module("lora_merge")
torch = pytest.importorskip("torch")


def neighbours(values):
    """The bfloat16 values just below and just above each float32 value (toward zero / away from it)."""
    bits = values.view(torch.int32)
    down = (bits & -65536).view(torch.float32)
    up = ((bits & -65536) + 65536).view(torch.float32)
    return down, up


def test_only_the_two_neighbours_and_exact_values_kept():
    values = torch.randn(4096) * torch.logspace(-6, 3, 4096)
    rounded = merge.stochastic_bfloat16(values, 7).float()
    down, up = neighbours(values)
    assert bool(((rounded == down) | (rounded == up)).all())
    exact = values.to(torch.bfloat16).float()
    assert torch.equal(merge.stochastic_bfloat16(exact, 3).float(), exact)


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_unbiased_where_rounding_to_nearest_loses_the_delta(sign):
    ulp = 2.0 ** -7                                       # bfloat16 spacing in [1, 2)
    values = torch.full((200_000,), sign * (1.0 + 0.3 * ulp))
    rounded = merge.stochastic_bfloat16(values, 11).float()
    assert torch.equal(values.to(torch.bfloat16).float(), torch.full_like(values, sign))     # nearest: delta lost
    assert abs(float(rounded.mean() - values.mean())) < 0.01 * ulp
    assert abs(float((rounded.abs() > 1.0).float().mean()) - 0.3) < 0.01


def test_seeded_and_special_values():
    values = torch.randn(1000)
    assert torch.equal(merge.stochastic_bfloat16(values, 5), merge.stochastic_bfloat16(values, 5))
    assert not torch.equal(merge.stochastic_bfloat16(values, 5), merge.stochastic_bfloat16(values, 6))
    special = torch.tensor([float("inf"), float("-inf"), float("nan"), 0.0, -0.0])
    out = merge.stochastic_bfloat16(special, 1).float()
    assert out[0] == float("inf") and out[1] == float("-inf") and bool(torch.isnan(out[2]))
    assert out[3] == 0 and out[4] == 0
    assert merge.layer_seed(0, "a") != merge.layer_seed(0, "b") != merge.layer_seed(1, "b")


@pytest.mark.skipif(not torch.cuda.is_available(), reason="no CUDA")
def test_the_same_bits_on_cuda():
    values = torch.randn(65_536)
    assert torch.equal(merge.stochastic_bfloat16(values.cuda(), 9).cpu(), merge.stochastic_bfloat16(values, 9))


def tiny_peft(tmp_path, scale_b: float = 1.0):
    pytest.importorskip("peft")
    pytest.importorskip("transformers")
    pytest.importorskip("tokenizers")
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM

    from tests.support import tiny_causal_lm as tiny

    base = tiny.model_folder(tmp_path / "base")
    model = get_peft_model(AutoModelForCausalLM.from_pretrained(str(base)),
                           LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj", "down_proj"],
                                      init_lora_weights=False))
    with torch.no_grad():
        for name, parameter in model.named_parameters():
            if "lora_B" in name:
                parameter.mul_(scale_b)
    model.save_pretrained(str(tmp_path / "adapter"))
    return base, model


def test_fold_matches_a_float32_merge_within_one_spacing(tmp_path):
    from peft import PeftModel
    from transformers import AutoModelForCausalLM

    base, _ = tiny_peft(tmp_path, scale_b=1e-4)          # small deltas: most below half a bfloat16 spacing
    exact = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(str(base), dtype=torch.bfloat16).float(),
                                      str(tmp_path / "adapter")).merge_and_unload().state_dict()   # bf16 W, fp32 sum
    original = AutoModelForCausalLM.from_pretrained(str(base), dtype=torch.bfloat16).state_dict()
    folded = merge.fold_stochastic(PeftModel.from_pretrained(
        AutoModelForCausalLM.from_pretrained(str(base), dtype=torch.bfloat16), str(tmp_path / "adapter")), seed=0)
    state = folded.state_dict()
    kept_sr = kept_nearest = wanted = 0.0
    for key, value in state.items():
        assert value.dtype == torch.bfloat16 and "lora" not in key
        if not any(target in key for target in ("q_proj.weight", "v_proj.weight", "down_proj.weight")):
            assert torch.equal(value, original[key])
            continue
        target = exact[key].float()
        down, up = neighbours(target)
        assert bool(((value.float() == down) | (value.float() == up)).all())     # within one spacing of fp32
        delta = target - original[key].float()
        wanted += float((delta * delta).sum())
        kept_sr += float(((value.float() - original[key].float()) * delta).sum())
        kept_nearest += float(((target.to(torch.bfloat16).float() - original[key].float()) * delta).sum())
    assert abs(kept_sr / wanted - 1) < 0.1                # unbiased: the delta kept on average
    assert kept_nearest / wanted < 0.5                    # to nearest: a share of it rounded away
    seeded = merge.fold_stochastic(PeftModel.from_pretrained(
        AutoModelForCausalLM.from_pretrained(str(base), dtype=torch.bfloat16), str(tmp_path / "adapter")), seed=0)
    assert all(torch.equal(seeded.state_dict()[key], value) for key, value in state.items())


@pytest.mark.parametrize("rounding", merge.ROUNDINGS)
def test_each_rounding_through_main(tmp_path, rounding, capsys):
    from transformers import AutoModelForCausalLM

    base, model = tiny_peft(tmp_path)
    ids = torch.tensor([[2, 7, 8, 9]])
    with torch.no_grad():
        expected = model(input_ids=ids).logits
    out = tmp_path / rounding
    assert merge.main(["--base", str(base), "--adapter", str(tmp_path / "adapter"), "--out", str(out),
                       "--rounding", rounding, "--seed", "3"]) == 0
    assert f"{rounding} rounding" in capsys.readouterr().out
    merged = AutoModelForCausalLM.from_pretrained(str(out))
    dtype = torch.float32 if rounding == "float32" else torch.bfloat16
    assert merged.model.layers[0].self_attn.q_proj.weight.dtype == dtype
    with torch.no_grad():
        got = merged.float()(input_ids=ids).logits
    assert torch.allclose(got, expected, atol=1e-5 if rounding == "float32" else 5e-2)
