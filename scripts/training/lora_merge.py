"""
I213 E2: merges a LoRA adapter into its base model (the merged route of lora_export.py), run in the TRAINING Python
(torch + transformers + peft). The base is reloaded in 16 bit on the CPU (never the 4-bit training copy: merging
into quantized weights loses the adapter's precision), the adapter applied and folded in (merge_and_unload), the
result saved as safetensors with the base's tokenizer and chat template. Local files only (Hugging Face offline).

TRK2-F, --rounding: how W + scale * B @ A (always summed in float32) is written. In a 16-bit weight, a LoRA delta
smaller than half the spacing of the weight next to it is lost to rounding (docs/research/2026-11-30-trk2-F.md):
  nearest     round to nearest in the base's 16-bit dtype (peft's merge_and_unload): the default, unchanged
  stochastic  bfloat16 rounded up or down with a probability proportional to the distance (seeded, one seed per
              layer name): unbiased, the delta is kept on average, at the cost of more noise per weight. Measured
              on Qwen3-1.7B: better than nearest for a 20-step adapter (KL to the unmerged adapter 7-14x lower),
              worse for a 100-step one (1.6-1.9x higher), so it is not the default
  float32     the merge kept in float32 and saved so (twice the disk, ~3x the merge's peak RAM): best when the
              result is converted to an f16 GGUF (KL 10-100x lower than nearest), the same as nearest for a
              consumer that loads it in bfloat16

    python lora_merge.py --base BASE_DIR --adapter ADAPTER_DIR --out MERGED_DIR [--rounding R] [--seed N]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zlib
from pathlib import Path

ROUNDINGS = ("nearest", "stochastic", "float32")
DEFAULT_ROUNDING = "nearest"


def merged_dtype(config: dict) -> str:
    """float16 when the base was saved in it, else bfloat16 (a float32 base is saved in 16 bit too)."""
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    saved = str(config.get("torch_dtype") or config.get("dtype") or text.get("torch_dtype") or "")
    return "float16" if saved.endswith("float16") and "bfloat" not in saved else "bfloat16"


def dtype_argument(version: str) -> str:
    """transformers >= 4.56 takes dtype=, older versions torch_dtype=."""
    try:
        major, minor = (int(part) for part in version.split(".")[:2])
    except ValueError:
        return "dtype"
    return "dtype" if (major, minor) >= (4, 56) else "torch_dtype"


def stochastic_bfloat16(values, seed: int):
    """
    float32 -> bfloat16 with stochastic rounding: a uniform 16-bit integer is added to the low half of the float32
    bits, which are then dropped, so a value goes to the bfloat16 above it (in magnitude) with a probability equal to
    its distance from the one below over their spacing. IEEE floats are sign-magnitude, so this holds for both signs
    and the result is unbiased: its mean is the value. Seeded (a CPU torch.Generator): the same seed gives the same
    bits on any device. Infinities and NaN are rounded to nearest (the carry would corrupt them).
    """
    import torch

    values = values.detach().to(torch.float32).contiguous()
    generator = torch.Generator(device="cpu").manual_seed(int(seed) & 0x7FFF_FFFF_FFFF_FFFF)
    noise = torch.randint(0, 1 << 16, values.shape, generator=generator, dtype=torch.int32).to(values.device)
    rounded = ((values.view(torch.int32) + noise) & -65536).view(torch.float32).to(torch.bfloat16)
    return torch.where(torch.isfinite(values), rounded, values.to(torch.bfloat16))


def layer_seed(seed: int, name: str) -> int:
    """One seed per layer, from its name: the same bits whatever the order the layers are visited in."""
    return (int(seed) << 32) ^ zlib.crc32(name.encode("utf-8"))


def fold_stochastic(peft_model, seed: int = 0):
    """
    Folds every plain LoRA Linear of a PeftModel into its bfloat16 base weight: W + scale * B @ A summed in float32,
    then stochastic_bfloat16. The layers it cannot fold that way (DoRA and the other variants, a LoRA bias,
    embeddings, a base that is not bfloat16) use peft's own merge. Returns the base model, LoRA modules removed.
    """
    import torch
    from peft.tuners.lora import LoraLayer

    for name, module in peft_model.named_modules():
        if not isinstance(module, LoraLayer):
            continue
        base = module.get_base_layer()
        adapters = [adapter for adapter in module.active_adapters if adapter in module.lora_A]
        plain = (isinstance(base, torch.nn.Linear) and base.weight.dtype == torch.bfloat16
                 and not any(adapter in getattr(module, "lora_variant", {}) for adapter in adapters)
                 and not any(getattr(module, "lora_bias", {}).get(adapter) for adapter in adapters)
                 and not any(getattr(module, "use_dora", {}).get(adapter) for adapter in adapters))
        if not plain:
            module.merge()
            continue
        weight = base.weight.data.to(torch.float32)
        for adapter in adapters:
            delta = module.lora_B[adapter].weight.float() @ module.lora_A[adapter].weight.float()
            weight += (delta.T if module.fan_in_fan_out else delta) * module.scaling[adapter]
        if not torch.isfinite(weight).all():
            raise ValueError(f"{name}: the merged weight is not finite (the adapter seems broken)")
        base.weight.data.copy_(stochastic_bfloat16(weight, layer_seed(seed, name)))   # in place: no second copy
    return peft_model.unload()


def merge(base: Path, adapter: Path, out: Path, rounding: str = DEFAULT_ROUNDING, seed: int = 0,
          trust_remote_code: bool = False) -> dict:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import torch
    import transformers
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    config = json.loads((base / "config.json").read_text(encoding="utf-8"))
    dtype = merged_dtype(config)
    notes = []
    if rounding == "float32":
        dtype = "float32"
    elif rounding == "stochastic" and dtype != "bfloat16":
        notes.append(f"stochastic rounding is for bfloat16: the {dtype} base is rounded to nearest")
        rounding = "nearest"
    vision = isinstance(config.get("vision_config"), dict)          # FEAT-10: a vision-language model
    if vision:
        try:
            from transformers import AutoModelForImageTextToText as AutoModelForCausalLM  # noqa: N814
        except ImportError:
            from transformers import AutoModelForVision2Seq as AutoModelForCausalLM  # noqa: N814
        from transformers import AutoProcessor as AutoTokenizer  # noqa: N814
    trust = {"trust_remote_code": True} if trust_remote_code else {}      # UNS-23: the owner's approval only
    model = AutoModelForCausalLM.from_pretrained(str(base), local_files_only=True, low_cpu_mem_usage=True,
                                                 **{dtype_argument(transformers.__version__): getattr(torch, dtype)},
                                                 **trust)
    peft_model = PeftModel.from_pretrained(model, str(adapter), is_trainable=False)
    merged = fold_stochastic(peft_model, seed) if rounding == "stochastic" else peft_model.merge_and_unload()
    out.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(str(out), safe_serialization=True, max_shard_size="5GB")
    AutoTokenizer.from_pretrained(str(base), local_files_only=True, **trust).save_pretrained(str(out))
    return {"out": str(out), "dtype": dtype, "rounding": rounding, "notes": notes,
            "parameters": sum(p.numel() for p in merged.parameters())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge a LoRA adapter into its 16-bit base (local files only)")
    parser.add_argument("--base", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--rounding", choices=ROUNDINGS, default=DEFAULT_ROUNDING,
                        help=f"how the merged weights are written (default {DEFAULT_ROUNDING})")
    parser.add_argument("--seed", type=int, default=0, help="the seed of the stochastic rounding")
    parser.add_argument("--trust-remote-code", action="store_true", help="UNS-23: run the base model's own code "
                        "(lora_export.py passes it only for a run trained with the owner's approval still active)")
    args = parser.parse_args(argv)
    base, adapter, out = (Path(value).expanduser().resolve() for value in (args.base, args.adapter, args.out))
    for folder, marker in ((base, "config.json"), (adapter, "adapter_config.json")):
        if not (folder / marker).is_file():
            print(f"{folder}: {marker} missing", file=sys.stderr)
            return 2
    try:
        done = merge(base, adapter, out, args.rounding, args.seed, args.trust_remote_code)
    except ImportError as exc:
        print(f"the merge needs torch + transformers + peft in this Python ({sys.executable}): {exc}", file=sys.stderr)
        return 2
    for note in done["notes"]:
        print(note, file=sys.stderr)
    print(f"Merged ({done['dtype']}, {done['rounding']} rounding, {done['parameters'] / 1e9:.2f}B parameters): "
          f"{done['out']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
