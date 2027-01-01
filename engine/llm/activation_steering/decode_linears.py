"""
INF-7 / INF-8: the linear layers of the own decode loop (decode_loop.py), each turned once into a plain callable.

  nn.Linear            F.linear on its weight and bias (what its forward does)
  bitsandbytes 4-bit   INF-7, "the 4-bit GEMV called directly": for one token, bitsandbytes' gemv_4bit op with the
                       double-quantised scales decoded ONCE at build time (bnb.matmul_4bit decodes them on every
                       call, and the newer releases route one token through their GEMM); checked once against
                       bnb.matmul_4bit on a random row, else matmul_4bit is kept. Several tokens (the prompt):
                       the module itself
  peft LoRA            the base layer's callable + B(A(x)) * scaling per active adapter, as peft computes it (eval:
                       no dropout); DoRA or a merged layer of another kind raises Unsupported
  INT4 (INF-8)         a decoder linear of a 4-bit model re-quantised to int4_gemv's format from the model folder's
                       16-bit safetensors (else from the dequantised NF4 weight); one token through int4_gemv.gemv,
                       several through the original layer
Anything else is called as a module (correct, perhaps not capturable in a CUDA graph: the capture then fails and the
loop falls back, logged once).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import torch
import torch.nn.functional as F

from engine.llm.activation_steering import int4_gemv

Linear = Callable[[torch.Tensor], torch.Tensor]
BNB_CLASSES = ("Linear4bit", "LinearNF4", "LinearFP4")
DECODER_LINEARS = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")


class Unsupported(RuntimeError):
    """A model or a layer the own decode loop does not cover: the current path answers instead."""


def one_row(x: torch.Tensor) -> bool:
    return x.numel() == x.shape[-1]


def dense(module: torch.nn.Linear) -> Linear:
    weight, bias = module.weight, module.bias
    return lambda x: F.linear(x, weight, bias)


def nf4(module) -> Linear:
    """A bitsandbytes 4-bit layer: one token through gemv_4bit with the scales decoded once."""
    import bitsandbytes as bnb
    weight = module.weight
    state = weight.quant_state
    op = getattr(getattr(torch.ops, "bitsandbytes", None), "gemv_4bit", None)
    compute = getattr(module, "compute_dtype", None)
    bias = module.bias

    def through_module(x: torch.Tensor) -> torch.Tensor:
        return module(x)

    if op is None or state is None or len(getattr(state, "shape", ())) != 2 or not weight.is_cuda:
        return through_module
    absmax = state.absmax
    if state.nested:
        absmax = bnb.functional.dequantize_blockwise(state.absmax, state.state2) + state.offset
    shape, code, blocksize = list(state.shape), state.code, state.blocksize
    packed = weight.data

    def direct(x: torch.Tensor) -> torch.Tensor:
        if not one_row(x):
            return module(x)
        source = x.dtype
        if compute is not None and x.dtype != compute:
            x = x.to(compute)
        y = op.default(x, packed, shape, absmax, code, blocksize)
        if bias is not None:
            y = y + bias.to(y.dtype)
        return y.to(source)

    probe = torch.randn((1, 1, int(shape[1])), dtype=compute or torch.bfloat16, device=weight.device)
    expected = bnb.matmul_4bit(probe, weight.t(), quant_state=state, bias=bias)
    got = direct(probe)
    error = float((got.float() - expected.float()).norm() / expected.float().norm().clamp_min(1e-6))
    return direct if error < 2e-2 else through_module


def lora(module, base: Linear) -> Linear:
    """peft's LoRA layer: base(x) + sum of B(A(x)) * scaling over the active adapters, in the adapters' dtype."""
    if getattr(module, "disable_adapters", False) or getattr(module, "merged", False):
        return base
    terms = []
    for name in module.active_adapters:
        if name not in module.lora_A:
            continue
        if (getattr(module, "use_dora", {}) or {}).get(name):
            raise Unsupported("a DoRA adapter")
        a, b = module.lora_A[name], module.lora_B[name]
        terms.append((a.weight, a.bias, b.weight, b.bias, float(module.scaling[name])))

    def forward(x: torch.Tensor) -> torch.Tensor:
        y = base(x)
        result_dtype = y.dtype
        for a_weight, a_bias, b_weight, b_bias, scaling in terms:
            low = F.linear(x.to(a_weight.dtype), a_weight, a_bias)
            y = y + F.linear(low, b_weight, b_bias) * scaling
        return y.to(result_dtype)
    return forward


def int4(module, weight: torch.Tensor, prefill: Linear) -> Linear:
    """INF-8: the layer's 16-bit weight re-quantised to INT4; one token through int4_gemv.gemv."""
    device = module.weight.device
    bias = module.bias.detach() if getattr(module, "bias", None) is not None else None
    packed = int4_gemv.quantize(weight.to(device), bias=bias)

    def forward(x: torch.Tensor) -> torch.Tensor:
        return int4_gemv.gemv(x, packed) if one_row(x) else prefill(x)
    forward.int4 = packed                                       # the bench reads its bytes
    return forward


def is_lora(module) -> bool:
    return hasattr(module, "base_layer") and hasattr(module, "lora_A") and hasattr(module, "lora_B")


def is_nf4(module) -> bool:
    return type(module).__name__ in BNB_CLASSES and hasattr(getattr(module, "weight", None), "quant_state")


def build(module, name: str = "", source: "WeightSource | None" = None) -> Linear:
    """The callable of one linear layer (`source` given: INF-8, the decoder linears of a 4-bit model in INT4)."""
    if is_lora(module):
        return lora(module, build(module.base_layer, name + ".base_layer", source))
    if is_nf4(module):
        base = nf4(module)
    elif type(module) is torch.nn.Linear:
        base = dense(module)
    else:
        return module
    decoder = name.replace(".base_layer", "").rsplit(".", 1)[-1] in DECODER_LINEARS
    if source is not None and decoder and (is_nf4(module) or source.dense_too):
        weight = source.weight(name, module)
        if weight is not None and int4_gemv.supported(*weight.shape):
            return int4(module, weight, base)
    return base


# ---------------------------------------------------------------------------------------------------------------
# INF-8: where the 16-bit weights come from

class WeightSource:
    """The 16-bit weights of a 4-bit model's linears: the model folder's safetensors (the original weights, so INT4
    is made from them and not from NF4's rounding), else the dequantised NF4 weight. `used` counts each origin.
    dense_too: the 16-bit linears too (the CPU checks only; the worker never: a 16-bit model stays 16-bit)."""

    def __init__(self, folder: str | Path | None, dense_too: bool = False):
        self.folder = Path(folder).expanduser() if folder else None
        self.dense_too = dense_too
        self._files: dict[str, Path] | None = None
        self.used = {"safetensors": 0, "nf4": 0, "dense": 0}

    def _index(self) -> dict[str, Path]:
        if self._files is not None:
            return self._files
        self._files = {}
        if self.folder is None or not self.folder.is_dir():
            return self._files
        index = self.folder / "model.safetensors.index.json"
        try:
            if index.is_file():
                mapping = json.loads(index.read_text(encoding="utf-8")).get("weight_map") or {}
                self._files = {key: self.folder / value for key, value in mapping.items()}
            else:
                from safetensors import safe_open
                for path in sorted(self.folder.glob("*.safetensors")):
                    with safe_open(str(path), framework="pt") as handle:
                        self._files.update({key: path for key in handle.keys()})
        except (OSError, ValueError, ImportError):
            self._files = {}
        return self._files

    @staticmethod
    def key(name: str) -> str:
        """A module name of the loaded model -> its weight's name in the checkpoint (peft's wrappers taken off)."""
        for prefix in ("base_model.model.",):
            if name.startswith(prefix):
                name = name[len(prefix):]
        return name.replace(".base_layer", "") + ".weight"

    def weight(self, name: str, module) -> torch.Tensor | None:
        if not is_nf4(module):
            self.used["dense"] += 1
            return module.weight.detach()
        path = self._index().get(self.key(name))
        if path is not None:
            try:
                from safetensors import safe_open
                with safe_open(str(path), framework="pt") as handle:
                    tensor = handle.get_tensor(self.key(name))
                if tuple(tensor.shape) == tuple(module.weight.quant_state.shape):
                    self.used["safetensors"] += 1
                    return tensor.to(module.weight.device)
            except (OSError, ValueError, RuntimeError, ImportError, AttributeError):
                pass
        try:
            import bitsandbytes as bnb
            tensor = bnb.functional.dequantize_4bit(module.weight.data, module.weight.quant_state)
        except Exception:                                        # noqa: BLE001 - this layer stays NF4
            return None
        self.used["nf4"] += 1
        return tensor
