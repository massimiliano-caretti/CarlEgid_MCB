"""
A Qwen3 dense Hugging Face folder written as one GGUF file (Q8_0 weights, F32 norms), for the trials' YaRN screen
(agent.yarn needs a qwen2 / qwen3 GGUF that is not a vision model; this computer's only one is the Qwen3-1.7B folder
the runner already reads as --base-model). Our own short writer on the `gguf` package (no llama.cpp checkout here has
convert_hf_to_gguf.py); nothing is downloaded, the source folder is only read.

    PY_WITH_GGUF scripts/trials/hf_to_gguf.py --model HF_FOLDER --out FILE.gguf

It needs a Python with gguf, safetensors, torch and numpy (find_python() looks for one among the conda environments,
never installs). The tokenizer is the folder's byte-level BPE (tokenizer.json: vocabulary, added tokens, merges) with
the chat template of tokenizer_config.json, the metadata the folder's config.json; the native context
(max_position_embeddings) is written as it is, never changed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

NEEDS = "import gguf, safetensors, torch, numpy"
F32_SUFFIXES = ("norm.weight",)                       # the RMS norms stay F32, as llama.cpp's own converter keeps them


def find_python(candidates: list[str] | None = None, run=subprocess.run) -> str:
    """The first Python here with gguf, safetensors, torch and numpy ('' when none: nothing is installed)."""
    found = candidates if candidates is not None else [
        sys.executable, str(Path.home() / "miniforge3" / "bin" / "python"),
        *sorted(str(path) for path in (Path.home() / "miniforge3" / "envs").glob("*/bin/python"))]
    for python in found:
        try:
            if Path(python).exists() and run([python, "-c", NEEDS], capture_output=True, timeout=120).returncode == 0:
                return python
        except (OSError, subprocess.SubprocessError):
            continue
    return ""


def tokenizer_parts(folder: Path, vocab_size: int) -> tuple[list[str], list[int]]:
    """(tokens, token types) in id order, padded to the model's vocabulary size."""
    import gguf

    data = json.loads((folder / "tokenizer.json").read_text(encoding="utf-8"))
    by_id = {int(index): token for token, index in data["model"]["vocab"].items()}
    kinds = {index: gguf.TokenType.NORMAL for index in by_id}
    for added in data.get("added_tokens") or []:
        by_id[int(added["id"])] = added["content"]
        kinds[int(added["id"])] = gguf.TokenType.CONTROL if added.get("special") else gguf.TokenType.USER_DEFINED
    size = max(vocab_size, max(by_id) + 1)
    tokens = [by_id.get(index, f"[PAD{index}]") for index in range(size)]
    types = [int(kinds.get(index, gguf.TokenType.UNUSED)) for index in range(size)]
    return tokens, types


def convert(folder: Path, out: Path, log=print) -> Path:
    import gguf
    import numpy as np
    import torch
    from safetensors import safe_open

    config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    if config.get("model_type") != "qwen3" or config.get("rope_scaling"):
        raise ValueError(f"{folder}: a dense qwen3 model without rope scaling is needed "
                         f"(model_type {config.get('model_type')}, rope_scaling {config.get('rope_scaling')})")
    blocks = int(config["num_hidden_layers"])
    names = gguf.get_tensor_name_map(gguf.MODEL_ARCH.QWEN3, blocks)
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_suffix(".partial")
    writer = gguf.GGUFWriter(str(partial), "qwen3")
    writer.add_name(folder.name)
    writer.add_context_length(int(config["max_position_embeddings"]))
    writer.add_embedding_length(int(config["hidden_size"]))
    writer.add_block_count(blocks)
    writer.add_feed_forward_length(int(config["intermediate_size"]))
    writer.add_head_count(int(config["num_attention_heads"]))
    writer.add_head_count_kv(int(config["num_key_value_heads"]))
    writer.add_key_length(int(config["head_dim"]))
    writer.add_value_length(int(config["head_dim"]))
    writer.add_rope_freq_base(float(config["rope_theta"]))
    writer.add_layer_norm_rms_eps(float(config["rms_norm_eps"]))
    writer.add_file_type(gguf.LlamaFileType.MOSTLY_Q8_0)
    tokens, types = tokenizer_parts(folder, int(config["vocab_size"]))
    writer.add_tokenizer_model("gpt2")
    writer.add_tokenizer_pre("qwen2")
    writer.add_token_list(tokens)
    writer.add_token_types(types)
    gguf.SpecialVocab(folder, load_merges=True, n_vocab=len(tokens)).add_to_gguf(writer)
    files = sorted(folder.glob("*.safetensors"))
    for file in files:
        with safe_open(str(file), framework="pt") as handle:
            for key in handle.keys():
                if key == "lm_head.weight" and config.get("tie_word_embeddings"):
                    continue                                    # tied: llama.cpp reads token_embd
                name = names.get_name(key, try_suffixes=(".weight", ".bias"))
                if name is None:
                    raise ValueError(f"{file.name}: no GGUF name for {key}")
                data = handle.get_tensor(key).to(torch.float32).numpy()
                if key.endswith(F32_SUFFIXES) or data.ndim < 2:
                    writer.add_tensor(name, data.astype(np.float32))
                else:
                    writer.add_tensor(name, gguf.quants.quantize(data, gguf.GGMLQuantizationType.Q8_0),
                                      raw_dtype=gguf.GGMLQuantizationType.Q8_0)
        log(f"{file.name}: read")
    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    partial.replace(out)                                        # a stopped conversion never leaves a usable name
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--model", type=Path, required=True, help="the Hugging Face folder (read only)")
    parser.add_argument("--out", type=Path, required=True, help="the GGUF to write (its folder is created)")
    args = parser.parse_args(argv)
    if args.out.is_file():
        print(f"{args.out} already here")
        return 0
    print(f"written: {convert(args.model.expanduser(), args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
