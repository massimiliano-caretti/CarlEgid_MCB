"""
Architecture arithmetic of a model DESCRIPTION (JSON / YAML / a dict), computed layer by layer — no framework needed:
output shapes, parameters, multiply-accumulates and FLOPs (2 x MACs), activation elements (the budget of
engine/domains/science/mlresearch/budget.py uses them), the receptive field of convolution / pooling stacks, and the complexity in
the sequence length (the FLOPs evaluated at several lengths and the exponent fitted, plus the per-layer terms).

Description:
  {"input": [3, 224, 224]           channels-first image / [features] / {"seq_len": 1024, "dim": 512}
   "layers": [{"type": "conv2d", "out": 64, "kernel": 7, "stride": 2, "padding": 3}, {"type": "relu"}, ...,
              {"type": "repeat", "times": 12, "layers": [{"type": "transformer_block", "heads": 8}]}]}
Layer types: linear (out, bias), conv1d / conv2d (out, kernel, stride, padding, dilation, groups, bias), maxpool /
avgpool 1d / 2d (kernel, stride, padding), global_avgpool, flatten, batchnorm, layernorm, rmsnorm, relu / gelu / silu
/ tanh / sigmoid / softmax / dropout / identity, embedding (vocab, dim), attention (heads, kv_heads, flash, causal),
linear_attention (heads), mlp (hidden or ratio, gated), transformer_block (heads, kv_heads, hidden or ratio, gated,
flash), ssm (state: a selective state-space / Mamba-like layer, expand), lstm / gru (hidden, layers), lm_head
(vocab), residual (layers: the inner layers, output added to the input), repeat (times, layers).

complexity_fit() fits measured costs (time, memory) against sizes on log-log axes: the exponent with its confidence
interval, so a claimed property ("linear in the sequence length") is checked on a small synthetic benchmark before
the large run.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from engine.domains.science.chemistry.stats import t_ppf

MAX_LAYERS = 20_000


class ArchitectureError(ValueError):
    """The description is invalid (the message names the layer)."""


@dataclass
class LayerRow:
    index: str
    type: str
    output: list[int]
    params: int = 0
    macs: float = 0.0
    activations: float = 0.0
    complexity: str = ""

    def to_dict(self) -> dict:
        return {"layer": self.index, "type": self.type, "output": self.output, "params": self.params,
                "macs": self.macs, "flops": 2 * self.macs, "activation_elements": self.activations,
                **({"complexity_in_n": self.complexity} if self.complexity else {})}


@dataclass
class _State:
    shape: list[int]                         # [C, H, W] / [C, L] / [F] / [n, d]
    sequence: bool = False                   # [n, d] token sequence
    rf: list[float] = field(default_factory=lambda: [1.0, 1.0])     # receptive field (per spatial axis)
    jump: list[float] = field(default_factory=lambda: [1.0, 1.0])   # input pixels between neighbouring outputs
    rows: list[LayerRow] = field(default_factory=list)
    count: int = 0


def _int(spec: dict, key: str, default: int | None = None) -> int:
    value = spec.get(key, default)
    if value is None:
        raise ArchitectureError(f"layer {spec.get('type')}: '{key}' is required")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ArchitectureError(f"layer {spec.get('type')}: '{key}' must be an integer") from None
    if number < 0:
        raise ArchitectureError(f"layer {spec.get('type')}: '{key}' must not be negative")
    return number


def _pair(spec: dict, key: str, default: int) -> tuple[int, int]:
    value = spec.get(key, default)
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise ArchitectureError(f"layer {spec.get('type')}: '{key}' needs two values")
        return int(value[0]), int(value[1])
    return int(value), int(value)


def _conv_out(size: int, kernel: int, stride: int, padding: int, dilation: int = 1) -> int:
    out = (size + 2 * padding - dilation * (kernel - 1) - 1) // stride + 1
    if out < 1:
        raise ArchitectureError(f"the input ({size}) is too small for kernel {kernel} / stride {stride}")
    return out


def _add(state: _State, index: str, kind: str, shape: list[int], params: float = 0, macs: float = 0,
         complexity: str = "") -> None:
    state.count += 1
    if state.count > MAX_LAYERS:
        raise ArchitectureError(f"more than {MAX_LAYERS} layers: check the repeat counts")
    state.shape = shape
    state.rows.append(LayerRow(index, kind, list(shape), int(params), float(macs), float(math.prod(shape)),
                               complexity))


def _layer(state: _State, spec: dict, index: str) -> None:
    if not isinstance(spec, dict) or not spec.get("type"):
        raise ArchitectureError(f"layer {index}: an object with a 'type' is needed")
    kind = str(spec["type"]).lower()
    shape = state.shape
    if kind == "repeat":
        times = _int(spec, "times", 1)
        for t in range(times):
            for j, inner in enumerate(spec.get("layers") or []):
                _layer(state, inner, f"{index}.{t}.{j}")
        return
    if kind == "residual":
        before = list(shape)
        for j, inner in enumerate(spec.get("layers") or []):
            _layer(state, inner, f"{index}.{j}")
        if state.shape != before:
            raise ArchitectureError(f"residual {index}: the inner layers change the shape {before} -> {state.shape}")
        _add(state, index, "residual add", list(before), 0, math.prod(before) / 2)
        return
    if kind in ("linear", "dense"):
        features = shape[-1]
        out = _int(spec, "out")
        bias = bool(spec.get("bias", True))
        rows = math.prod(shape[:-1]) if len(shape) > 1 else 1
        n_term = "O(n·d²)" if state.sequence else ""
        _add(state, index, "linear", [*shape[:-1], out], features * out + (out if bias else 0),
             rows * features * out, n_term)
        return
    if kind in ("conv1d", "conv2d"):
        dims = 1 if kind == "conv1d" else 2
        if len(shape) != dims + 1:
            raise ArchitectureError(f"{kind} {index}: the input must be [C, {'L' if dims == 1 else 'H, W'}], "
                                    f"got {shape}")
        channels, out = shape[0], _int(spec, "out")
        groups = _int(spec, "groups", 1) or 1
        if channels % groups or out % groups:
            raise ArchitectureError(f"{kind} {index}: channels {channels} / {out} not divisible by groups {groups}")
        kernel = _pair(spec, "kernel", 3)[:dims]
        stride = _pair(spec, "stride", 1)[:dims]
        padding = _pair(spec, "padding", 0)[:dims]
        dilation = _pair(spec, "dilation", 1)[:dims]
        sizes = [_conv_out(shape[1 + a], kernel[a], stride[a], padding[a], dilation[a]) for a in range(dims)]
        for a in range(dims):
            state.rf[a] += (kernel[a] - 1) * dilation[a] * state.jump[a]
            state.jump[a] *= stride[a]
        bias = bool(spec.get("bias", True))
        weights = out * (channels // groups) * math.prod(kernel)
        _add(state, index, kind, [out, *sizes], weights + (out if bias else 0),
             math.prod(sizes) * weights)
        return
    if kind in ("maxpool", "avgpool", "maxpool1d", "avgpool1d", "maxpool2d", "avgpool2d"):
        dims = len(shape) - 1
        if dims not in (1, 2):
            raise ArchitectureError(f"{kind} {index}: needs a [C, L] or [C, H, W] input, got {shape}")
        kernel = _pair(spec, "kernel", 2)[:dims]
        stride = _pair(spec, "stride", kernel[0])[:dims]
        padding = _pair(spec, "padding", 0)[:dims]
        sizes = [_conv_out(shape[1 + a], kernel[a], stride[a], padding[a]) for a in range(dims)]
        for a in range(dims):
            state.rf[a] += (kernel[a] - 1) * state.jump[a]
            state.jump[a] *= stride[a]
        _add(state, index, kind, [shape[0], *sizes], 0, shape[0] * math.prod(sizes) * math.prod(kernel) / 2)
        return
    if kind == "global_avgpool":
        _add(state, index, kind, [shape[0]], 0, math.prod(shape) / 2)
        return
    if kind == "flatten":
        _add(state, index, kind, [math.prod(shape)])
        return
    if kind in ("batchnorm", "layernorm", "rmsnorm"):
        width = shape[0] if kind == "batchnorm" and not state.sequence else shape[-1]
        params = width if kind == "rmsnorm" else 2 * width
        _add(state, index, kind, list(shape), params, math.prod(shape) * 2)
        return
    if kind in ("relu", "gelu", "silu", "tanh", "sigmoid", "softmax", "dropout", "identity", "leakyrelu"):
        _add(state, index, kind, list(shape), 0, math.prod(shape) / 2 if kind != "identity" else 0)
        return
    if kind == "embedding":
        vocab, dim = _int(spec, "vocab"), _int(spec, "dim")
        n = shape[0] if state.sequence else (shape[0] if len(shape) == 1 else math.prod(shape))
        state.sequence = True
        _add(state, index, kind, [n, dim], vocab * dim, 0, "O(n·d)")
        return
    if not state.sequence or len(shape) != 2:
        raise ArchitectureError(f"{kind} {index}: needs a token sequence [n, d] (input {{seq_len, dim}} or an "
                                f"embedding first), got {shape}")
    n, d = shape
    if kind in ("attention", "linear_attention"):
        heads = _int(spec, "heads", 8) or 1
        kv_heads = _int(spec, "kv_heads", heads) or heads
        head_dim = d // heads
        projections = d * d * 2 + 2 * d * kv_heads * head_dim
        bias = bool(spec.get("bias", False))
        params = projections + ((2 * d + 2 * kv_heads * head_dim) if bias else 0)
        if kind == "attention":
            mixing = 2 * n * n * d * (0.5 if spec.get("causal") else 1.0)    # QK^T and AV (causal: half)
            label = "O(n²·d)"
        else:
            mixing = 2 * n * d * head_dim                                     # kernelised: KV state then Q·state
            label = "O(n·d²/h)"
        _add(state, index, kind, [n, d], params, n * projections + mixing, label)
        return
    if kind == "mlp":
        hidden = _int(spec, "hidden", int(d * float(spec.get("ratio", 4))))
        gated = bool(spec.get("gated"))
        params = (3 if gated else 2) * d * hidden + (0 if gated else hidden + d)
        _add(state, index, kind, [n, d], params, n * (3 if gated else 2) * d * hidden, "O(n·d·hidden)")
        return
    if kind == "transformer_block":
        heads = _int(spec, "heads", 8) or 1
        for j, inner in enumerate((
                {"type": "rmsnorm" if spec.get("gated") else "layernorm"},
                {"type": "attention", "heads": heads, "kv_heads": spec.get("kv_heads", heads),
                 "causal": spec.get("causal", True)},
                {"type": "rmsnorm" if spec.get("gated") else "layernorm"},
                {"type": "mlp", "hidden": spec.get("hidden"), "ratio": spec.get("ratio", 4),
                 "gated": spec.get("gated", False)})):
            if inner.get("hidden") is None:
                inner.pop("hidden", None)
            _layer(state, inner, f"{index}.{j}")
        return
    if kind == "ssm":
        expand = _int(spec, "expand", 2) or 2
        state_size = _int(spec, "state", 16)
        inner = expand * d
        params = d * inner * 2 + inner * d + inner * (2 * state_size + 1) + inner * 4 + inner * state_size
        macs = n * (d * inner * 3 + inner * state_size * 3 + inner * 4)
        _add(state, index, kind, [n, d], params, macs, "O(n·d·state)")
        return
    if kind in ("lstm", "gru"):
        hidden = _int(spec, "hidden")
        gates = 4 if kind == "lstm" else 3
        layers = _int(spec, "layers", 1) or 1
        params = 0
        width = d
        for _ in range(layers):
            params += gates * (width * hidden + hidden * hidden + 2 * hidden)
            width = hidden
        _add(state, index, kind, [n, hidden], params, n * params, "O(n·h²) sequential")
        return
    if kind == "lm_head":
        vocab = _int(spec, "vocab")
        tied = bool(spec.get("tied", False))
        _add(state, index, kind, [n, vocab], 0 if tied else d * vocab, n * d * vocab, "O(n·d·vocab)")
        return
    raise ArchitectureError(f"layer {index}: unknown type {kind!r}")


def _initial(description: dict, seq_len: int | None = None) -> _State:
    value = description.get("input")
    if isinstance(value, dict):
        n = int(seq_len or value.get("seq_len") or 0)
        if n <= 0:
            raise ArchitectureError("input.seq_len is required for a sequence input")
        dim = int(value.get("dim") or 0)
        if dim > 0:
            return _State([n, dim], sequence=True)
        return _State([n], sequence=False)                    # token ids: an embedding comes next
    if not isinstance(value, (list, tuple)) or not value:
        raise ArchitectureError("give 'input': a shape list such as [3, 224, 224] or {seq_len, dim}")
    try:
        shape = [int(v) for v in value]
    except (TypeError, ValueError):
        raise ArchitectureError("input: integers only") from None
    if any(v <= 0 for v in shape):
        raise ArchitectureError("input: positive sizes only")
    return _State(shape)


def analyse(description: dict, seq_len: int | None = None, max_rows: int = 80) -> dict:
    """Layer table and totals of a description (seq_len overrides input.seq_len)."""
    if not isinstance(description, dict) or not isinstance(description.get("layers"), list):
        raise ArchitectureError("the description needs 'input' and a 'layers' list")
    state = _initial(description, seq_len)
    for i, spec in enumerate(description["layers"]):
        _layer(state, spec, str(i))
    params = sum(r.params for r in state.rows)
    macs = sum(r.macs for r in state.rows)
    activations = sum(r.activations for r in state.rows)
    result: dict[str, Any] = {
        "output": state.shape, "params": params, "macs": macs, "flops": 2 * macs,
        "activation_elements_per_sample": activations, "layers_counted": len(state.rows),
        "weights_mb": {"fp32": round(params * 4 / 2**20, 2), "bf16": round(params * 2 / 2**20, 2)},
        "layers": [r.to_dict() for r in state.rows[:max_rows]],
    }
    if len(state.rows) > max_rows:
        result["layers_omitted"] = len(state.rows) - max_rows
    convs = [r for r in state.rows if r.type.startswith(("conv", "max", "avg"))]
    if convs:
        result["receptive_field"] = [int(v) for v in state.rf[:len(convs[-1].output) - 1]]
        result["output_stride"] = [int(v) for v in state.jump[:len(convs[-1].output) - 1]]
    terms = sorted({r.complexity for r in state.rows if r.complexity})
    if terms:
        result["complexity_terms"] = terms
    return result


def sequence_scaling(description: dict, lengths: Sequence[int] = ()) -> dict:
    """FLOPs and activation elements at several sequence lengths and the fitted exponents."""
    if not isinstance(description.get("input"), dict):
        raise ArchitectureError("sequence scaling needs a sequence input {seq_len, dim}")
    base = int(description["input"].get("seq_len") or 1024)
    lengths = [int(n) for n in lengths] or [max(16, base // 4), base // 2 or 1, base, base * 2, base * 4]
    rows = []
    for n in lengths:
        found = analyse(description, n, max_rows=0)
        rows.append({"seq_len": n, "flops": found["flops"], "activation_elements": found["activation_elements_per_sample"]})
    n_values = [r["seq_len"] for r in rows]
    result = {"rows": rows,
              "flops_exponent": complexity_fit(n_values, [r["flops"] for r in rows])["exponent"],
              "activation_exponent": complexity_fit(n_values, [r["activation_elements"] for r in rows])["exponent"],
              "complexity_terms": analyse(description, base, max_rows=0).get("complexity_terms", [])}
    # local exponent between the two largest lengths (the asymptotic regime)
    a, b = rows[-2], rows[-1]
    result["local_flops_exponent_at_largest"] = math.log(b["flops"] / a["flops"]) / math.log(b["seq_len"] / a["seq_len"])
    return result


def complexity_fit(sizes: Sequence[float], costs: Sequence[float], confidence: float = 0.95,
                   claimed: float | None = None) -> dict:
    """cost ~ c * size^k fitted on log-log axes: k with its confidence interval (t), R^2, the claim checked."""
    x = np.asarray([float(v) for v in sizes], dtype=float)
    y = np.asarray([float(v) for v in costs], dtype=float)
    if x.size != y.size or x.size < 3:
        raise ArchitectureError("give at least three (size, cost) pairs of the same length")
    if np.any(x <= 0) or np.any(y <= 0):
        raise ArchitectureError("sizes and costs must be positive (log-log fit)")
    lx, ly = np.log(x), np.log(y)
    A = np.vstack([lx, np.ones_like(lx)]).T
    (k, c), *_ = np.linalg.lstsq(A, ly, rcond=None)
    residuals = ly - (k * lx + c)
    n = x.size
    dof = n - 2
    ss_res = float(residuals @ residuals)
    ss_tot = float(((ly - ly.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 1.0
    result: dict[str, Any] = {"exponent": float(k), "points": n, "r_squared": r2, "prefactor": float(math.exp(c))}
    if dof > 0 and ss_res > 0:
        se = math.sqrt(ss_res / dof / float(((lx - lx.mean()) ** 2).sum()))
        half = t_ppf(1 - (1 - confidence) / 2, dof) * se
        result["ci"] = [float(k - half), float(k + half)]
    else:
        result["ci"] = [float(k), float(k)]
    if claimed is not None:
        inside = result["ci"][0] - 1e-9 <= claimed <= result["ci"][1] + 1e-9
        result["claimed_exponent"] = claimed
        result["claim"] = ("consistent with the measurements" if inside else
                           f"NOT supported: the fitted exponent is {k:.3f} "
                           f"(CI {result['ci'][0]:.3f}..{result['ci'][1]:.3f})")
    return result
