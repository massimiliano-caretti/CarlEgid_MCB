"""
Switching CarlEgid's kernels on in a Hugging Face causal LM (PEFT-wrapped or not), for the model families whose
modules have the numerics the kernels reproduce (Llama, Qwen2, Qwen3, Mistral); any other family is left as it is
and the list of kernels applied comes back empty.

  rmsnorm  each *RMSNorm module's forward;
  rope     the family module's apply_rotary_pos_emb (unusual shapes fall back to the original inside);
  swiglu   each MLP whose activation is SiLU: down(silu(gate(x)) * up(x)) through the fused activation;
  qlora_linear   each peft LoRA layer around a 4-bit Linear: one autograd step for base + adapter (qlora_linear.py);
  qlora_mlp      each SiLU MLP whose three projections are such layers: gate and up in one GEMM, the activation
           and the down projection in the same autograd step (qlora_mlp.py);
  qlora_qkv      each attention whose q / k / v are such layers: the three in one GEMM (qlora_qkv.py);
  qk_norm_rope   each attention with per-head q / k RMSNorms (Qwen3): the norms and the rotary embedding in one
           pass each way (qk_norm_rope.py), inside qlora_qkv's step or, without it, in the family's own forward;
  varlen   the attention implementation "carlegid_varlen": causal_lm_loss packs right-padded batches into their
           real tokens and attention runs per example (varlen.py);
  fp32_residual  the embedding output in fp32, so the residual stream and its gradient are fp32 as in peft's QLoRA
           preparation, while the embeddings and norms stay stored in bf16 (the precision of the plain path at
           the memory of the bf16 one);
  dequant_cache  nothing patched: the fused QLoRA steps keep the 16-bit copies of the 4-bit base weights that fit
           in the VRAM the step leaves idle (dequant_cache.py; CUDA only, measured room, dropped on OOM);
  offload  nothing patched: causal_lm_loss keeps the step's large saved activations in pinned CPU memory between
           the forward and the backward (offload.py);
  cross_entropy  nothing patched: the worker's loss goes through causal_lm_loss below;
  fp32_logits    nothing patched: with cross_entropy, the head's logits stay in fp32 out of the GEMM
           (cross_entropy.py `wide`).
"""

from __future__ import annotations

import sys
import types
from typing import Any

FAMILIES = ("llama", "qwen2", "qwen3", "mistral")


def _family(base: Any) -> str:
    config = getattr(base, "config", None)
    text = getattr(config, "text_config", None) or config
    return str(getattr(text, "model_type", "") or "")


def _rms_forward(self, hidden_states):
    from carlegid_kernels.rmsnorm import rms_norm
    return rms_norm(hidden_states, self.weight, self.variance_epsilon)


def _mlp_forward(self, x):
    from carlegid_kernels.swiglu import silu_mul
    return self.down_proj(silu_mul(self.gate_proj(x), self.up_proj(x), reuse_inputs=True))


def _rotary(original):
    from carlegid_kernels.rope import apply_rotary

    def rotary(q, k, cos, sin, position_ids=None, unsqueeze_dim=1):
        return apply_rotary(q, k, cos, sin, unsqueeze_dim)
    rotary.carlegid_original = original
    return rotary


def _patch_rmsnorm(base: Any) -> int:
    count = 0
    for module in base.modules():
        if type(module).__name__.endswith("RMSNorm") and hasattr(module, "variance_epsilon") and \
                getattr(module, "weight", None) is not None:
            module.forward = types.MethodType(_rms_forward, module)
            count += 1
    return count


SILU = ("SiLU", "SiLUActivation")                 # torch's module, transformers' own (ACT2FN["silu"])


def _patch_swiglu(base: Any) -> int:
    count = 0
    for module in base.modules():
        if all(hasattr(module, name) for name in ("gate_proj", "up_proj", "down_proj", "act_fn")) and \
                type(module.act_fn).__name__ in SILU:
            module.forward = types.MethodType(_mlp_forward, module)
            count += 1
    return count


def _patch_rope(base: Any) -> int:
    modules = {sys.modules[type(m).__module__] for m in base.modules() if type(m).__name__.endswith("Attention")}
    count = 0
    for module in modules:
        current = getattr(module, "apply_rotary_pos_emb", None)
        if current is not None and not hasattr(current, "carlegid_original"):
            module.apply_rotary_pos_emb = _rotary(current)
            count += 1
    return count


def _patch_qlora(model: Any) -> int:
    from carlegid_kernels.qlora_linear import fast_forward, is_qlora_layer
    count = 0
    for module in model.modules():
        if is_qlora_layer(module) and not hasattr(module, "carlegid_original_forward"):
            module.carlegid_original_forward = module.forward
            module.forward = types.MethodType(fast_forward, module)
            count += 1
    return count


def _patch_qlora_qkv(base: Any) -> int:
    from carlegid_kernels.qlora_qkv import NAMES, attention_forward
    count = 0
    for module in base.modules():
        if type(module).__name__.endswith("Attention") and all(name in module._modules for name in NAMES) and \
                "o_proj" in module._modules and "carlegid_attention_fallback" not in module.__dict__:
            module.carlegid_attention_fallback = module.forward
            module.forward = types.MethodType(attention_forward, module)
            count += 1
    return count


def _patch_qlora_mlp(base: Any) -> int:
    from carlegid_kernels.qlora_mlp import PROJECTIONS, fused_forward
    count = 0
    for module in base.modules():
        if all(name in module._modules for name in PROJECTIONS) and "act_fn" in module._modules and \
                "carlegid_mlp_fallback" not in module.__dict__:      # own children: wrappers forward attributes
            module.carlegid_mlp_fallback = module.forward
            module.forward = types.MethodType(fused_forward, module)
            count += 1
    for layer in base.modules():                                 # the stock decoder layer: mlp, then the residual
        if type(layer).__name__.endswith("DecoderLayer") and "mlp" in layer._modules and \
                "forward" not in layer.__dict__:
            layer.mlp.carlegid_last_saver = True
    return count


def _patch_qk_norm_rope(base: Any) -> int:
    from carlegid_kernels.qk_norm_rope import attention_forward, covers
    count = 0
    for module in base.modules():
        if type(module).__name__.endswith("Attention") and covers(module) and \
                all(name in module._modules for name in ("q_proj", "k_proj", "v_proj", "o_proj")):
            if "carlegid_attention_fallback" not in module.__dict__ and "forward" not in module.__dict__:
                module.forward = types.MethodType(attention_forward, module)     # not taken by qlora_qkv
            module.carlegid_qk_norm_rope = True
            count += 1
    return count


def _to_fp32(module, inputs, output):
    return output.float() if output.is_floating_point() else output


RESIDUAL_WRITERS = ("o_proj", "down_proj", "mlp")       # their output is added to the residual stream


def _patch_residual(base: Any) -> int:
    embeddings = base.get_input_embeddings()
    if embeddings is None or getattr(embeddings, "carlegid_fp32", False):
        return 0
    embeddings.register_forward_hook(_to_fp32)
    embeddings.carlegid_fp32 = True
    for name, module in base.named_modules():
        if name.rsplit(".", 1)[-1] in RESIDUAL_WRITERS:
            module.carlegid_wide_output = True                    # read by qlora_linear / qlora_mlp only
    return 1


def apply(model: Any, names: list[str] | None = None) -> list[str]:
    """Switches the named kernels on (None = the kept ones, registry.py); returns those applied."""
    from carlegid_kernels.registry import kept
    from lora_loss import supports_chunked_loss, unwrap
    names = kept() if names is None else list(names)
    base = unwrap(model)
    if _family(base) not in FAMILIES:
        return []
    applied = []
    if "rmsnorm" in names and _patch_rmsnorm(base):
        applied.append("rmsnorm")
    if "rope" in names and _patch_rope(base):
        applied.append("rope")
    if "swiglu" in names and _patch_swiglu(base):
        applied.append("swiglu")
    if "qlora_linear" in names and _patch_qlora(model):
        applied.append("qlora_linear")
    if "qlora_mlp" in names and any(type(getattr(m, "base_layer", None)).__name__ == "Linear4bit"
                                    for m in model.modules()) and _patch_qlora_mlp(base):
        applied.append("qlora_mlp")
    if "qlora_qkv" in names and any(type(getattr(m, "base_layer", None)).__name__ == "Linear4bit"
                                    for m in model.modules()) and _patch_qlora_qkv(base):
        applied.append("qlora_qkv")
    if "qk_norm_rope" in names and _patch_qk_norm_rope(base):
        applied.append("qk_norm_rope")
    if "fp32_residual" in names and _patch_residual(base):
        applied.append("fp32_residual")
    if "cross_entropy" in names and supports_chunked_loss(model)[0]:
        applied.append("cross_entropy")
        if "fp32_logits" in names:
            applied.append("fp32_logits")
    if "varlen" in names and supports_chunked_loss(model)[0]:
        from carlegid_kernels.varlen import register
        if register(base):
            applied.append("varlen")
    if "offload" in names:
        import torch
        if torch.cuda.is_available():
            applied.append("offload")
    if "dequant_cache" in names and {"qlora_linear", "qlora_mlp", "qlora_qkv"} & set(applied):
        import torch
        if torch.cuda.is_available():
            from carlegid_kernels.dequant_cache import enable
            enable()
            applied.append("dequant_cache")
    base.carlegid_kernels = list(applied)
    return applied


def causal_lm_loss(model: Any, inputs: dict, num_items_in_batch=None):
    """The loss `model(**inputs).loss` would give, through the fused head (cross_entropy.py) when it is on, over
    the packed real tokens when varlen is on and the batch is right-padded, its large saved activations in
    pinned CPU memory when offload is on."""
    from lora_loss import unwrap
    base = unwrap(model)
    applied = getattr(base, "carlegid_kernels", ["cross_entropy"])
    if "cross_entropy" in applied:
        from carlegid_kernels.cross_entropy import linear_cross_entropy
        if "fp32_logits" in applied:
            import functools
            linear_cross_entropy = functools.partial(linear_cross_entropy, wide=True)
    else:
        from lora_loss import linear_cross_entropy
    if "offload" in applied:
        from carlegid_kernels.offload import offloaded
        with offloaded():
            return _loss(base, inputs, applied, linear_cross_entropy, num_items_in_batch)
    return _loss(base, inputs, applied, linear_cross_entropy, num_items_in_batch)


def _loss(base: Any, inputs: dict, applied: list[str], linear_cross_entropy, num_items_in_batch):
    from lora_loss import decoder_of, shifted_labels
    decoder, head = decoder_of(base), base.get_output_embeddings()
    labels = shifted_labels(inputs["labels"])
    packed = None
    if "varlen" in applied:
        from carlegid_kernels.varlen import pack
        packed = pack(inputs, labels)
    if packed is not None:
        from carlegid_kernels.varlen import packed_forward
        arguments, labels = packed
        with packed_forward():
            hidden = decoder(**arguments, use_cache=False).last_hidden_state
    else:
        arguments = {k: v for k, v in inputs.items() if k in ("input_ids", "attention_mask", "position_ids",
                                                              "inputs_embeds") and v is not None}
        hidden = decoder(**arguments, use_cache=False).last_hidden_state
    return linear_cross_entropy(hidden, head.weight, labels, head.bias, num_items_in_batch=num_items_in_batch)
