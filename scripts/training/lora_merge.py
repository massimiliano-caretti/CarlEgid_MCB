"""
I213 E2: merges a LoRA adapter into its base model (the merged route of lora_export.py), run in the TRAINING Python
(torch + transformers + peft). The base is reloaded in 16 bit on the CPU (never the 4-bit training copy: merging
into quantized weights loses the adapter's precision), the adapter applied and folded in (merge_and_unload), the
result saved as safetensors with the base's tokenizer and chat template. Local files only (Hugging Face offline).

    python lora_merge.py --base BASE_DIR --adapter ADAPTER_DIR --out MERGED_DIR
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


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


def merge(base: Path, adapter: Path, out: Path) -> dict:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import torch
    import transformers
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    config = json.loads((base / "config.json").read_text(encoding="utf-8"))
    dtype = merged_dtype(config)
    vision = isinstance(config.get("vision_config"), dict)          # FEAT-10: a vision-language model
    if vision:
        try:
            from transformers import AutoModelForImageTextToText as AutoModelForCausalLM  # noqa: N814
        except ImportError:
            from transformers import AutoModelForVision2Seq as AutoModelForCausalLM  # noqa: N814
        from transformers import AutoProcessor as AutoTokenizer  # noqa: N814
    model = AutoModelForCausalLM.from_pretrained(str(base), local_files_only=True, low_cpu_mem_usage=True,
                                                 **{dtype_argument(transformers.__version__): getattr(torch, dtype)})
    merged = PeftModel.from_pretrained(model, str(adapter), is_trainable=False).merge_and_unload()
    out.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(str(out), safe_serialization=True, max_shard_size="5GB")
    AutoTokenizer.from_pretrained(str(base), local_files_only=True).save_pretrained(str(out))
    return {"out": str(out), "dtype": dtype, "parameters": sum(p.numel() for p in merged.parameters())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge a LoRA adapter into its 16-bit base (local files only)")
    parser.add_argument("--base", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    base, adapter, out = (Path(value).expanduser().resolve() for value in (args.base, args.adapter, args.out))
    for folder, marker in ((base, "config.json"), (adapter, "adapter_config.json")):
        if not (folder / marker).is_file():
            print(f"{folder}: {marker} missing", file=sys.stderr)
            return 2
    try:
        done = merge(base, adapter, out)
    except ImportError as exc:
        print(f"the merge needs torch + transformers + peft in this Python ({sys.executable}): {exc}", file=sys.stderr)
        return 2
    print(f"Merged ({done['dtype']}, {done['parameters'] / 1e9:.2f}B parameters): {done['out']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
