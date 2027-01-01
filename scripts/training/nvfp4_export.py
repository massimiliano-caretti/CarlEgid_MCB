"""
FEAT-16: a merged or fully fine-tuned model folder (safetensors) into an NVFP4 folder for vLLM (and the runtimes that
read the same checkpoints), on the CPU, tensor by tensor. Run in the TRAINING Python (torch + safetensors); no
quantization library is needed (compressed-tensors, llm-compressor, ModelOpt are not used, nor required).

    python nvfp4_export.py --model MERGED_DIR --out NVFP4_DIR [--shard-mb 1024]

The format: compressed-tensors "nvfp4-pack-quantized", scheme NVFP4A16 (4-bit weights, 16-bit activations), the
checkpoint layout vLLM loads with quant_method "compressed-tensors". Written from the public sources of the format:
  - compressed-tensors (github.com/vllm-project/compressed-tensors): compressors/nvfp4/base.py (the tensor names),
    compressors/nvfp4/helpers.py (two FP4 values per byte, the even element in the low nibble),
    quantization/utils/helpers.py (generate_gparam: global scale = 448 * 6 / amax; calculate_qparams: block scale =
    global scale x block amax / 6, rounded to FP8 E4M3), quantization/lifecycle/forward_helpers.py (dequantized =
    fp4 x block scale / global scale), quantization/utils/fp4_utils.py (round to the nearest E2M1 value, ties to
    even), quantization/quant_scheme.py (the NVFP4A16 preset);
  - vLLM (github.com/vllm-project/vllm): model_executor/layers/quantization/compressed_tensors/compressed_tensors.py
    (_is_nvfp4_format: input_activations null -> NVFP4A16) and schemes/compressed_tensors_w4a4_nvfp4.py (use_a16,
    minimum compute capability 7.5 through its FP4 kernels; ONE global scale per fused layer: q/k/v, gate/up).
NVIDIA ModelOpt's own NVFP4 layout (weight_scale_2 = the reciprocal of the global scale, hf_quant_config.json) is
the other one vLLM and TensorRT-LLM read; compressed-tensors was chosen because vLLM loads it from config.json
alone, its weight-only scheme needs no calibration, and it runs on GPUs before Blackwell too (Marlin FP4 kernels
on Ampere: an RTX 30x0 can serve it with vLLM; Blackwell runs FP4 natively).

Per quantized Linear module <m> (weight [out, in], in a multiple of 16):
  <m>.weight_packed        uint8 [out, in / 2]: E2M1 codes (bit 3 the sign, bits 0-2 the index of 0, 0.5, 1, 1.5,
                           2, 3, 4, 6); element 2j in the low nibble, element 2j + 1 in the high nibble
  <m>.weight_scale         float8_e4m3fn [out, in / 16]: one scale per block of 16 along the input dimension, already
                           multiplied by the global scale (it uses the whole E4M3 range)
  <m>.weight_global_scale  float32 [1]: a DIVISOR, 448 x 6 / amax (amax: the largest |w| of the module, or of its
                           fused siblings: q_proj / k_proj / v_proj, gate_proj / up_proj, w1 / w3 share it)
  w ~= fp4 x weight_scale / weight_global_scale

Weight-only: NVFP4 activations (W4A4, the input_global_scale of each Linear) need calibration text run through the
model to measure the activations' range, a GPU pass this CPU export does not make; vLLM computes in 16 bit with the
4-bit weights unpacked by its kernels (memory and bandwidth: about 3.6x less than bfloat16 for the quantized
weights). FP8 training is not offered at all: it needs FP8 tensor cores (Hopper / Ada / Blackwell), and the RTX 3070
(Ampere) this was built on has none.

Kept in 16 bit (bfloat16 when the source is float32, else its own dtype), never quantized: embeddings, norms, biases,
lm_head, every tensor that is not a 2-D ".weight", the MoE routers (".gate", ".router"), the vision / audio towers
and projectors, and any Linear whose input dimension is not a multiple of 16. The Linear modules among them are
listed in quantization_config.ignore (with lm_head always), and a fused group is quantized whole or not at all
(vLLM refuses a fused layer half quantized). GPT-2-style Conv1D checkpoints (weights stored [in, out]) are refused.

Streaming: a first pass reads each weight once for its amax (the global scales), the second quantizes tensor by
tensor and writes the output in shards of --shard-mb: the peak RAM is about one output shard + one tensor in float32
and its working copies, whatever the model's size. Other top-level files (tokenizer, chat template, generation
config) are copied; config.json gets the quantization_config; nvfp4_export.json reports the counts, the relative
error of the quantized weights (||w - dequantized|| / ||w||, per tensor) and the sizes. The source is never written.
"""

from __future__ import annotations

import argparse
import functools
import json
import math
import shutil
import sys
import time
from pathlib import Path

GROUP = 16                                  # values per FP8 block scale (NVFP4)
FP4_MAX, FP8_MAX = 6.0, 448.0
FP8_MIN_SUBNORMAL = 2.0 ** -9               # the smallest positive E4M3 value: a block scale never rounds to 0
FP4_VALUES = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0)        # E2M1 magnitudes, by code 0..7
# The midpoints between neighbours, a tie going to the even code (0.25 -> 0, 0.75 -> 1.0, 1.25 -> 1.0, 1.75 -> 2.0,
# 2.5 -> 2.0, 3.5 -> 4.0, 5.0 -> 4.0, the same for negative values): as bucketize boundaries over the signed value (a
# value goes past a boundary strictly below it), a midpoint whose tie goes up (+0.75, +1.75, +3.5, -0.25, -1.25,
# -2.5, -5) sits on the float32 just below it; the one between -0 and +0 makes both zeros code 0. Bucket i ->
# BUCKET_CODES[i].
MIDPOINTS = (0.25, 0.75, 1.25, 1.75, 2.5, 3.5, 5.0)
BUCKET_CODES = (15, 14, 13, 12, 11, 10, 9, 8, 0, 1, 2, 3, 4, 5, 6, 7)
FORMAT = "nvfp4-pack-quantized"
SCHEME = "NVFP4A16"
FUSED = (("q_proj", "k_proj", "v_proj"), ("gate_proj", "up_proj"), ("w1", "w3"))
KEEP_PARTS = ("embed", "wte", "wpe", "norm", "ln_", "lm_head", "rotary")
TOWER_PARTS = ("visual", "vision", "mm_projector", "multi_modal_projector", "audio", "speech_tokenizer")
ROUTER_LEAVES = ("gate", "router")
CONV1D_TYPES = ("gpt2",)                     # HF Conv1D: weight [in, out], a layout vLLM transposes on load
CHUNK = 1 << 22                             # elements quantized at once (16 MB in float32)
THREADS = 4                                 # torch threads: 4 beat 1, 8 and 14 on a 20-core host (2026-12-07)
REPORT = "nvfp4_export.json"
WEIGHT_SUFFIXES = (".safetensors", ".bin", ".pt", ".pth", ".gguf")
INDEX = "model.safetensors.index.json"
SIZE_SHARE = 0.30                           # rough NVFP4 folder / 16-bit folder (4.5 bits per quantized weight)


def route_note(out: Path) -> str:
    """lora_export.py's note on the nvfp4 route (what the folder is and where it runs)."""
    return (f"NVFP4 weight-only (compressed-tensors {SCHEME}): serve it with `vllm serve {out}` (Blackwell natively, "
            "Ampere and later through vLLM's FP4 kernels); embeddings, norms and lm_head stay 16-bit, the activations "
            "too (NVFP4 activations need a calibration pass on a GPU); no Ollama model is made (Ollama and llama.cpp "
            "do not read this format)")


def _torch():
    import torch

    return torch


def fp4_codes(values):
    """float tensor (already divided by its scale) -> uint8 E2M1 codes: rounded to the nearest E2M1 value (ties to
    the even code; beyond +-6: +-6), the sign in bit 3 (-0 for a negative value that rounds to 0, 0 for both zeros)."""
    return _lookups()[1][_buckets(values)]


def _buckets(values):
    torch = _torch()
    return torch.bucketize(values.to(torch.float32), _lookups()[0])


@functools.lru_cache(maxsize=1)
def _lookups():
    """(the 15 signed boundaries, the code of each bucket, the value of each bucket), built once."""
    torch = _torch()
    positive = torch.tensor(MIDPOINTS, dtype=torch.float32)
    away = torch.arange(len(MIDPOINTS)) % 2 == 1                       # 0.75, 1.75, 3.5: the tie goes away from 0
    upper = torch.where(away, torch.nextafter(positive, torch.zeros_like(positive)), positive)
    lower = torch.where(away, -positive, torch.nextafter(-positive, torch.full_like(positive, -FP4_MAX)))
    zero = torch.nextafter(torch.zeros(1), -torch.ones(1))
    boundaries = torch.cat((lower.flip(0), zero, upper))
    codes = torch.tensor(BUCKET_CODES, dtype=torch.uint8)
    return boundaries, codes, _signed_table()[codes.long()]


def fp4_values(codes):
    """uint8 E2M1 codes -> float32 values (the inverse of fp4_codes on the grid)."""
    return _signed_table()[codes.long()]


def pack_nibbles(codes):
    """[..., n] codes (n even) -> [..., n / 2] bytes: element 2j in the low nibble, 2j + 1 in the high one."""
    return (codes[..., 0::2] & 0x0F) | (codes[..., 1::2] << 4)          # a uint8 shift drops the high bits


def unpack_nibbles(packed):
    """[..., m] bytes -> [..., 2m] codes (the inverse of pack_nibbles)."""
    torch = _torch()
    return torch.stack((packed & 0x0F, packed >> 4), dim=-1).reshape(*packed.shape[:-1], packed.shape[-1] * 2)


def global_scale(amax: float):
    """The per-tensor global scale (a divisor): FP8 max x FP4 max / amax; 1.0 for an all-zero or non-finite amax."""
    torch = _torch()
    value = torch.tensor([FP8_MAX * FP4_MAX / amax if amax > 0 and math.isfinite(amax) else 1.0], dtype=torch.float32)
    return value if bool(torch.isfinite(value).all()) else torch.ones(1, dtype=torch.float32)  # float32 overflow


def quantize_weight(weight, scale_global, error: list | None = None):
    """
    weight [out, in] (in % 16 == 0), scale_global float32 [1] -> (packed uint8 [out, in / 2], block scales
    float8_e4m3fn [out, in / 16]). The block scale is global x block amax / 6, clamped into E4M3's range and rounded
    to it; the values are divided by the rounded scale over the global one, then rounded to E2M1. error, a list:
    [||w - dequantized||^2, ||w||^2] appended (measured on the way, nothing unpacked).
    """
    torch = _torch()
    rows, cols = weight.shape
    if cols % GROUP:
        raise ValueError(f"input dimension {cols} is not a multiple of {GROUP}")
    packed = torch.empty((rows, cols // 2), dtype=torch.uint8)
    scales = torch.empty((rows, cols // GROUP), dtype=torch.float8_e4m3fn)
    step = max(1, CHUNK // cols)
    gscale = float(scale_global.reshape(-1)[0])
    _, codes_of, values_of = _lookups()
    diff = norm = 0.0
    for start in range(0, rows, step):
        block = weight[start:start + step].to(torch.float32).reshape(-1, cols // GROUP, GROUP)
        amax = block.abs().amax(dim=-1)
        scale = (amax * (gscale / FP4_MAX)).clamp_(FP8_MIN_SUBNORMAL, FP8_MAX).to(torch.float8_e4m3fn)
        divisor = (scale.to(torch.float32) / gscale).unsqueeze(-1)
        buckets = _buckets(block / divisor)
        packed[start:start + step] = pack_nibbles(codes_of[buckets].reshape(block.shape[0], cols))
        scales[start:start + step] = scale
        if error is not None:
            diff += float((block - values_of[buckets] * divisor).pow_(2).sum())
            norm += float(block.pow(2).sum())
    if error is not None:
        error += [diff, norm]
    return packed, scales


def _signed_table():
    """The 16 E2M1 values by code (bit 3 the sign)."""
    torch = _torch()
    magnitude = torch.tensor(FP4_VALUES, dtype=torch.float32)
    return torch.cat((magnitude, -magnitude))


def dequantize_weight(packed, scales, scale_global, dtype=None):
    """(weight_packed, weight_scale, weight_global_scale) -> the weight (float32 unless dtype)."""
    torch = _torch()
    rows = packed.shape[0]
    values = fp4_values(unpack_nibbles(packed)).reshape(rows, -1, GROUP)
    divisor = scales.to(torch.float32) / scale_global.to(torch.float32).reshape(-1)[0]
    weight = (values * divisor.unsqueeze(-1)).reshape(rows, -1)
    return weight.to(dtype) if dtype is not None else weight


def _fused_key(module: str) -> tuple[str, int] | None:
    parent, _, leaf = module.rpartition(".")
    for index, group in enumerate(FUSED):
        if leaf in group:
            return parent, index
    return None


def classify(name: str, shape: tuple, floating: bool = True) -> tuple[str, str]:
    """(action, reason) for one tensor: action quantize, keep (16 bit, not a Linear) or ignore (16 bit, a Linear
    listed in quantization_config.ignore)."""
    if not name.endswith(".weight") or len(shape) != 2 or not floating:
        return "keep", "not a 2-D floating weight"
    module = name[: -len(".weight")]
    lowered = module.lower()
    leaf = lowered.rpartition(".")[2]
    if "lm_head" in lowered:
        return "ignore", "lm_head stays 16-bit"
    if any(part in lowered for part in KEEP_PARTS):
        return "keep", "embedding or norm"
    if any(part in lowered for part in TOWER_PARTS):
        return "ignore", "vision / audio tower or projector"
    if leaf in ROUTER_LEAVES:
        return "ignore", "MoE router"
    if shape[1] % GROUP:
        return "ignore", f"input dimension {shape[1]} not a multiple of {GROUP}"
    return "quantize", ""


def _shards(model: Path) -> list[Path]:
    index = model / INDEX
    if index.is_file():
        weight_map = json.loads(index.read_text(encoding="utf-8")).get("weight_map") or {}
        return [model / name for name in dict.fromkeys(weight_map.values())]
    return sorted(model.glob("*.safetensors"))


def _refusal(model: Path, out: Path, config: dict, replace: bool = False) -> str:
    if not model.is_dir() or not (model / "config.json").is_file():
        return f"{model}: not a model folder (config.json missing)"
    if not _shards(model):
        return f"{model}: no safetensors weights (only safetensors folders are converted)"
    if config.get("quantization_config"):
        return f"{model}: already quantized ({config['quantization_config'].get('quant_method', '?')})"
    if str(config.get("model_type") or "") in CONV1D_TYPES:
        return f"{config['model_type']}: Conv1D weights ([in, out]) are not converted"
    if out == model or model in out.parents or out in model.parents:
        return "the output folder and the model folder must not contain each other"
    if out.exists() and any(out.iterdir()) and not (replace and _own_output(out)):
        return f"{out}: not empty" + ("" if replace else " (--replace replaces an earlier NVFP4 export)")
    return ""


def _own_output(out: Path) -> bool:
    """True when the folder holds an earlier export of this script (its report, or only its unfinished shards)."""
    return (out / REPORT).is_file() or all(path.name.startswith(".part-") for path in out.iterdir())


def plan_tensors(entries: dict[str, tuple[tuple, bool]]) -> dict[str, tuple[str, str]]:
    """{name: (shape, floating)} -> {name: (action, reason)}, a fused group quantized whole or ignored whole."""
    actions = {name: classify(name, shape, floating) for name, (shape, floating) in entries.items()}
    groups: dict[tuple, list[str]] = {}
    for name, (action, _) in actions.items():
        key = _fused_key(name[: -len(".weight")]) if action in ("quantize", "ignore") else None
        if key is not None:
            groups.setdefault(key, []).append(name)
    for names in groups.values():
        if len({actions[name][0] for name in names}) > 1:
            for name in names:
                if actions[name][0] == "quantize":
                    actions[name] = ("ignore", "a fused sibling stays 16-bit")
    return actions


def quantization_config(ignore: list[str]) -> dict:
    """config.json's quantization_config (compressed-tensors, NVFP4A16: no input_activations)."""
    weights = {"num_bits": 4, "type": "float", "symmetric": True, "group_size": GROUP, "strategy": "tensor_group",
               "block_structure": None, "dynamic": False, "actorder": None, "observer": "minmax",
               "observer_kwargs": {}}
    return {"quant_method": "compressed-tensors", "format": FORMAT, "quantization_status": "compressed",
            "config_groups": {"group_0": {"targets": ["Linear"], "weights": weights, "input_activations": None,
                                          "output_activations": None}},
            "ignore": sorted(set(ignore) | {"lm_head"}), "kv_cache_scheme": None, "global_compression_ratio": None,
            "sparsity_config": {}}


class _ShardWriter:
    """Output tensors gathered into shards of about shard_bytes, each saved as soon as it is full."""

    def __init__(self, out: Path, shard_bytes: int):
        self.out, self.limit = out, max(1, shard_bytes)
        self.buffer: dict = {}
        self.size = 0
        self.files: list[tuple[Path, list[str]]] = []

    def add(self, name: str, tensor) -> None:
        nbytes = tensor.numel() * tensor.element_size()
        if self.buffer and self.size + nbytes > self.limit:
            self.flush()
        self.buffer[name] = tensor.contiguous()
        self.size += nbytes

    def flush(self) -> None:
        from safetensors.torch import save_file

        if not self.buffer:
            return
        path = self.out / f".part-{len(self.files):05d}.safetensors"
        save_file(self.buffer, str(path), metadata={"format": "pt"})
        self.files.append((path, list(self.buffer)))
        self.buffer, self.size = {}, 0

    def finish(self) -> list[str]:
        """The shards renamed model[-0000i-of-0000n].safetensors (+ the index when more than one); their names."""
        self.flush()
        total = len(self.files)
        names, weight_map, total_size = [], {}, 0
        for index, (path, tensors) in enumerate(self.files, 1):
            name = "model.safetensors" if total == 1 else f"model-{index:05d}-of-{total:05d}.safetensors"
            total_size += path.stat().st_size
            path.replace(self.out / name)
            names.append(name)
            weight_map.update({tensor: name for tensor in tensors})
        if total > 1:
            (self.out / INDEX).write_text(json.dumps({"metadata": {"total_size": total_size},
                                                      "weight_map": dict(sorted(weight_map.items()))}, indent=2),
                                          encoding="utf-8")
        return names


def _kept(tensor):
    """A tensor written unquantized: float32 -> bfloat16, every other dtype as it is."""
    torch = _torch()
    return tensor.to(torch.bfloat16) if tensor.dtype == torch.float32 else tensor


def _scan(shards: list[Path]) -> tuple[dict, dict]:
    """({name: (shape, floating)}, {name: shard}) from the safetensors headers (no tensor read)."""
    from safetensors import safe_open

    entries, where = {}, {}
    for shard in shards:
        with safe_open(str(shard), framework="pt") as handle:
            for name in handle.keys():
                piece = handle.get_slice(name)
                dtype = str(piece.get_dtype())
                entries[name] = (tuple(piece.get_shape()), dtype.startswith(("F", "BF")))
                where[name] = shard
    return entries, where


def _amaxes(shards: list[Path], names: set[str]) -> dict[str, float]:
    """Pass 1: the largest |w| of each tensor to quantize."""
    from safetensors import safe_open

    found = {}
    for shard in shards:
        with safe_open(str(shard), framework="pt") as handle:
            for name in handle.keys():
                if name in names:
                    found[name] = float(handle.get_tensor(name).abs().max().float())
    return found


def _group_scales(actions: dict, amax: dict[str, float]) -> dict[str, object]:
    """Each quantized tensor's global scale: its own, or its fused group's (the group's largest amax)."""
    shared: dict[tuple, float] = {}
    for name, (action, _) in actions.items():
        key = _fused_key(name[: -len(".weight")])
        if action == "quantize" and key is not None:
            shared[key] = max(shared.get(key, 0.0), amax[name])
    scales = {}
    for name, (action, _) in actions.items():
        if action == "quantize":
            key = _fused_key(name[: -len(".weight")])
            scales[name] = global_scale(shared[key] if key is not None else amax[name])
    return scales


def _copy_files(model: Path, out: Path) -> tuple[list[str], list[str]]:
    """The model folder's other top-level files copied (config.json is rewritten apart); (copied, skipped folders)."""
    copied, skipped = [], []
    for path in sorted(model.iterdir()):
        if path.is_dir():
            skipped.append(path.name)
        elif path.name not in ("config.json", INDEX, REPORT) and not path.name.endswith(WEIGHT_SUFFIXES):
            shutil.copy2(path, out / path.name)
            copied.append(path.name)
    return copied, skipped


def _config_out(config: dict, ignore: list[str]) -> dict:
    out = dict(config)
    for key in ("torch_dtype", "dtype"):
        if str(out.get(key) or "").endswith("float32"):
            out[key] = "bfloat16"
    out["quantization_config"] = quantization_config(ignore)
    return out


def convert(model: Path, out: Path, shard_mb: int = 1024, progress=None, replace: bool = False) -> dict:
    """The model folder into an NVFP4 folder at out; the report (also written to out/nvfp4_export.json). Raises
    ValueError with the reason when the folder cannot be converted (nothing written). replace: an earlier export of
    this script at out is removed first (never any other folder)."""
    from safetensors import safe_open

    say = progress or (lambda text: None)
    model, out = Path(model).expanduser().resolve(), Path(out).expanduser().resolve()
    try:
        config = json.loads((model / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    refusal = _refusal(model, out, config, replace)
    if refusal:
        raise ValueError(refusal)
    if out.exists() and any(out.iterdir()):
        shutil.rmtree(out)
    started = time.time()
    shards = _shards(model)
    entries, _ = _scan(shards)
    actions = plan_tensors(entries)
    quantize = {name for name, (action, _) in actions.items() if action == "quantize"}
    if not quantize:
        raise ValueError(f"{model}: no Linear weight to quantize")
    say(f"{len(quantize)} of {len(entries)} tensors to quantize; pass 1: their ranges")
    scales = _group_scales(actions, _amaxes(shards, quantize))
    out.mkdir(parents=True, exist_ok=True)
    writer = _ShardWriter(out, int(shard_mb * 1024 * 1024))
    errors, diff_total, norm_total, done = {}, 0.0, 0.0, 0
    for shard in shards:
        with safe_open(str(shard), framework="pt") as handle:
            for name in handle.keys():
                tensor = handle.get_tensor(name)
                if name not in quantize:
                    writer.add(name, _kept(tensor))
                    continue
                module = name[: -len(".weight")]
                terms: list = []
                packed, block = quantize_weight(tensor, scales[name], terms)
                diff, norm = terms
                errors[name] = math.sqrt(diff / norm) if norm > 0 else 0.0
                diff_total, norm_total = diff_total + diff, norm_total + norm
                writer.add(f"{module}.weight_packed", packed)
                writer.add(f"{module}.weight_scale", block)
                writer.add(f"{module}.weight_global_scale", scales[name])
                done += 1
                if done % 50 == 0:
                    say(f"quantized {done} / {len(quantize)}")
    files = writer.finish()
    ignore = sorted(name[: -len(".weight")] for name, (action, _) in actions.items() if action == "ignore")
    (out / "config.json").write_text(json.dumps(_config_out(config, ignore), indent=2) + "\n", encoding="utf-8")
    copied, skipped = _copy_files(model, out)
    source_bytes = sum(path.stat().st_size for path in shards)
    out_bytes = sum((out / name).stat().st_size for name in files)
    worst = max(errors, key=errors.get)
    reasons: dict[str, int] = {}
    for action, reason in actions.values():
        if action == "ignore":
            reasons[reason] = reasons.get(reason, 0) + 1
    report = {"format": FORMAT, "scheme": SCHEME, "source": str(model), "output": str(out),
              "quantized": len(quantize), "kept_16bit": len(entries) - len(quantize), "ignored_linear": ignore,
              "ignored_reasons": reasons, "relative_error": {"overall": math.sqrt(diff_total / norm_total) if
                                                               norm_total else 0.0,
                                                               "mean": sum(errors.values()) / len(errors),
                                                               "max": errors[worst], "max_tensor": worst},
              "source_mb": round(source_bytes / 2 ** 20, 1), "output_mb": round(out_bytes / 2 ** 20, 1),
              "files": files, "copied": copied, "skipped_folders": skipped,
              "seconds": round(time.time() - started, 1),
              "load": "vllm serve <this folder> (compressed-tensors NVFP4A16; Blackwell natively, Ampere and later "
                      "through vLLM's FP4 kernels)"}
    (out / REPORT).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A safetensors model folder into an NVFP4 (compressed-tensors, "
                                                 "weight-only) folder for vLLM, on the CPU")
    parser.add_argument("--model", required=True, help="the merged / fully fine-tuned model folder (read only)")
    parser.add_argument("--out", required=True, help="the new folder (absent or empty)")
    parser.add_argument("--shard-mb", type=int, default=1024, help="output shard size, MB (bounds the peak RAM)")
    parser.add_argument("--replace", action="store_true", help="replace an earlier NVFP4 export at --out")
    parser.add_argument("--threads", type=int, default=THREADS, help=f"CPU threads (default {THREADS}: measured "
                        "fastest; the steps are memory-bound and more threads contend with the chat model)")
    args = parser.parse_args(argv)
    _torch().set_num_threads(max(1, args.threads))
    try:
        report = convert(Path(args.model), Path(args.out), args.shard_mb, lambda text: print(text, flush=True),
                         args.replace)
    except ValueError as exc:
        print(f"Not converted: {exc}", file=sys.stderr)
        return 2
    error = report["relative_error"]
    print(f"NVFP4 folder written: {report['output']} ({report['quantized']} weights quantized, "
          f"{report['output_mb']} MB from {report['source_mb']} MB, relative error {error['overall']:.4f} overall, "
          f"{error['max']:.4f} at most, {report['seconds']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
