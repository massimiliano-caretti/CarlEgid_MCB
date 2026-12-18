"""
Model catalogue and first-run model guide: which local models fit THIS machine, for which use.

The catalogue is static data (CATALOGUE below): per model the Ollama tag, the download size of its default
quantization, parameters (and active parameters of the mixture-of-experts models), native context, licence,
intended uses, capabilities and the attention layout (layers, KV heads, head size, sliding-window / hybrid
layers). Sizes and contexts come from the ollama.com library listings and the model cards; they are ROUNDED
and marked approximate (`ollama show <model>` gives the exact numbers once a model is installed).

The fit is computed by the memory planner's own pure math (engine/llm/context_plan.plan_context with the KV
cache layout of engine/llm/kv_cache.kv_layout), for the hardware detected now (nvidia-smi and /proc/meminfo),
as if the model had the GPU to itself (the VRAM reserve of the planner is kept free):

    gpu      every layer on the GPU, with the context the planner would choose (num_ctx)
    split    only some layers fit on the GPU: works, slower (n of N layers on the GPU)
    cpu      no usable GPU: runs from the RAM; the context is limited by the RAM and the CPU prefill speed
    too_big  the weights do not fit in VRAM + RAM

CarlEgid NEVER downloads a model: the guide shows the `ollama pull` command for the user to run.

Proposals per use: the highest-quality entry of the use (catalogue order) that fits whole on the GPU with at
least the use's minimum context; otherwise the best that runs split; on a machine without a GPU the best that
reaches the minimum context within the CPU speed limit; otherwise the smallest of the use, with a note.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from engine.core.service_views import ModelAccess
from engine.llm.context.context_plan import CONTEXT_STEP, MB, plan_context, quality_cap, round_context_down
from engine.llm.context.kv_cache import kv_layout

GB = 1000 ** 3                       # the library lists decimal gigabytes

# Uses shown by the guide: the minimum context each needs to be useful and the models in quality order (best first)
USES: dict[str, dict[str, Any]] = {
    "chat": {"min_context": 8192,            # fast chat, questions, single actions
             "order": ("qwen3.5:4b", "qwen3:8b", "gemma3:12b", "gpt-oss:20b", "qwen3:4b", "gemma3:4b", "llama3.2:3b",
                       "qwen3:1.7b")},
    "coding": {"min_context": 32768,         # multi-step coding: tool schemas + files + history
               "order": ("qwen3-coder:30b", "devstral:24b", "gpt-oss:20b", "qwen2.5-coder:14b", "qwen2.5-coder:7b",
                         "qwen2.5-coder:1.5b")},
    "vision": {"min_context": 8192,          # images in the chat
               "order": ("qwen3-vl:8b", "gemma3:12b", "llama3.2-vision:11b", "qwen3.5:4b", "qwen2.5vl:7b", "gemma3:4b",
                         "qwen2.5vl:3b")},
    "documents": {"min_context": 0,          # embeddings for documents, memory and skills (no chat context)
                  "order": ("bge-m3", "qwen3-embedding:0.6b", "nomic-embed-text")},
    "media": {"min_context": 8192,           # describing images, screenshots, video frames, OCR
              "order": ("qwen3-vl:8b", "qwen2.5vl:7b", "qwen3.5:4b", "qwen2.5vl:3b")},
}


@dataclass(frozen=True)
class CatalogueModel:
    name: str                          # Ollama tag
    uses: tuple[str, ...]              # the uses it serves (its rank inside each use: USES[use]["order"])
    size_gb: float                    # download size of the default quantization (approximate)
    params_b: float                    # parameters, billions
    context: int                       # native context of the model (tokens)
    licence: str
    layers: int
    heads: int = 0
    kv_heads: int = 0
    head_dim: int = 0
    active_b: float = 0.0              # active parameters per token (MoE); 0 = dense
    sliding_window: int = 0            # tokens kept by the sliding-window layers
    global_every: int = 0              # one global-attention layer every N (sliding-window models)
    attention_every: int = 0           # hybrid models: one attention layer every N (the others are recurrent)
    capabilities: tuple[str, ...] = ("completion",)
    embedding: bool = False
    note: str = ""
    extra: dict = field(default_factory=dict)

    def model_info(self) -> dict[str, Any]:
        """The /api/show model_info fields the KV cache layout reads (engine/llm/context/kv_cache.py)."""
        arch = "catalogue"
        info: dict[str, Any] = {"general.architecture": arch, f"{arch}.block_count": self.layers,
                                f"{arch}.attention.head_count": self.heads, f"{arch}.attention.head_count_kv": self.kv_heads,
                                f"{arch}.attention.key_length": self.head_dim, f"{arch}.attention.value_length": self.head_dim}
        if self.sliding_window and self.global_every:
            info[f"{arch}.attention.sliding_window"] = self.sliding_window
            info[f"{arch}.attention.sliding_window_pattern"] = self.global_every
        if self.attention_every:
            info[f"{arch}.full_attention_interval"] = self.attention_every
        return info


# Sizes: ollama.com library (default tag, mostly Q4_K_M), rounded. Layouts: the model configs / GGUF metadata.
CATALOGUE: tuple[CatalogueModel, ...] = (
    # --- chat (fast) ---------------------------------------------------------------------------------------------
    CatalogueModel("qwen3.5:4b", ("chat", "vision", "media"), 3.4, 4.7, 262144, "Apache-2.0", 32, 16, 4, 256,
                   attention_every=4, capabilities=("completion", "vision", "tools", "thinking"),
                   note="CarlEgid's default: multimodal, tools and thinking in 4B (hybrid attention)"),
    CatalogueModel("qwen3:8b", ("chat",), 5.2, 8.2, 40960, "Apache-2.0", 36, 32, 8, 128,
                   capabilities=("completion", "tools", "thinking")),
    CatalogueModel("qwen3:4b", ("chat",), 2.5, 4.0, 262144, "Apache-2.0", 36, 32, 8, 128,
                   capabilities=("completion", "tools", "thinking")),
    CatalogueModel("gemma3:4b", ("chat", "vision"), 3.3, 4.3, 131072, "Gemma Terms of Use", 34, 8, 4, 256,
                   sliding_window=1024, global_every=6, capabilities=("completion", "vision")),
    CatalogueModel("llama3.2:3b", ("chat",), 2.0, 3.2, 131072, "Llama 3.2 Community License", 28, 24, 8, 128,
                   capabilities=("completion", "tools")),
    CatalogueModel("qwen3:1.7b", ("chat",), 1.4, 2.0, 40960, "Apache-2.0", 28, 16, 8, 128,
                   capabilities=("completion", "tools", "thinking")),
    # --- coding -------------------------------------------------------------------------------------------------
    CatalogueModel("qwen3-coder:30b", ("coding",), 19.0, 30.5, 262144, "Apache-2.0", 48, 32, 4, 128, active_b=3.3,
                   capabilities=("completion", "tools"), note="mixture of experts: fast even when split with the CPU"),
    CatalogueModel("devstral:24b", ("coding",), 14.0, 23.6, 131072, "Apache-2.0", 40, 32, 8, 128,
                   capabilities=("completion", "tools")),
    CatalogueModel("gpt-oss:20b", ("coding", "chat"), 14.0, 20.9, 131072, "Apache-2.0", 24, 64, 8, 64, active_b=3.6,
                   sliding_window=128, global_every=2, capabilities=("completion", "tools", "thinking")),
    CatalogueModel("qwen2.5-coder:14b", ("coding",), 9.0, 14.8, 32768, "Apache-2.0", 48, 40, 8, 128,
                   capabilities=("completion", "tools")),
    CatalogueModel("qwen2.5-coder:7b", ("coding",), 4.7, 7.6, 32768, "Apache-2.0", 28, 28, 4, 128,
                   capabilities=("completion", "tools")),
    CatalogueModel("qwen2.5-coder:1.5b", ("coding",), 1.0, 1.5, 32768, "Apache-2.0", 28, 12, 2, 128,
                   capabilities=("completion", "tools"), note="also good as the apply model of fast edits"),
    # --- vision / media ---------------------------------------------------------------------------------------------
    CatalogueModel("qwen3-vl:8b", ("vision", "media"), 6.1, 8.8, 262144, "Apache-2.0", 36, 32, 8, 128,
                   capabilities=("completion", "vision", "tools", "thinking"), note="accurate OCR and screenshots"),
    CatalogueModel("qwen2.5vl:7b", ("media", "vision"), 6.0, 8.3, 128000, "Apache-2.0", 28, 28, 4, 128,
                   capabilities=("completion", "vision")),
    CatalogueModel("gemma3:12b", ("vision", "chat"), 8.1, 12.2, 131072, "Gemma Terms of Use", 48, 16, 8, 256,
                   sliding_window=1024, global_every=6, capabilities=("completion", "vision")),
    CatalogueModel("llama3.2-vision:11b", ("vision",), 7.8, 10.7, 131072, "Llama 3.2 Community License", 40, 32, 8, 128,
                   capabilities=("completion", "vision")),
    CatalogueModel("qwen2.5vl:3b", ("media", "vision"), 3.2, 3.8, 128000, "Qwen Research License", 36, 16, 2, 128,
                   capabilities=("completion", "vision")),
    # --- documents (embeddings) -------------------------------------------------------------------------------------
    CatalogueModel("bge-m3", ("documents",), 1.2, 0.567, 8192, "MIT", 24, embedding=True,
                   capabilities=("embedding",), note="multilingual: CarlEgid's default for memory and documents"),
    CatalogueModel("qwen3-embedding:0.6b", ("documents",), 0.64, 0.6, 32768, "Apache-2.0", 28, embedding=True,
                   capabilities=("embedding",)),
    CatalogueModel("nomic-embed-text", ("documents",), 0.27, 0.137, 2048, "Apache-2.0", 12, embedding=True,
                   capabilities=("embedding",), note="English-centred, very small"),
)


def _installed(name: str, installed: set[str]) -> bool:
    return name in installed or f"{name}:latest" in installed


@dataclass
class Machine:
    gpu_total_mb: int = 0
    gpu_available: bool = False
    gpu_names: list[str] = field(default_factory=list)
    ram_total_mb: int = 0
    cpus: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"gpu": {"available": self.gpu_available, "total_mb": self.gpu_total_mb, "names": self.gpu_names},
                "ram_total_mb": self.ram_total_mb, "cpus": self.cpus}


async def gpu_names() -> list[str]:
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick

    code, output = await run_quick([nvidia_smi(), "--query-gpu=name", "--format=csv,noheader"], timeout=10)
    return [line.strip() for line in output.splitlines() if line.strip()] if code == 0 else []


def fit(model: CatalogueModel, machine: Machine, *, vram_reserve_mb: float, ram_reserve_mb: float, floor: int,
        cache_type: str = "f16", quality_caps=None, cpu_max_reread_s: float = 90.0,
        prefill_tokens_per_s_per_b: float = 400.0) -> dict[str, Any]:
    """Where the model would run on `machine` and with which context (see the module docstring)."""
    weights_mb = model.size_gb * GB / MB
    ram_budget = max(0.0, machine.ram_total_mb - ram_reserve_mb) if machine.ram_total_mb else None
    # A GPU smaller than the reserve gives nothing (a negative budget would also shrink the RAM in the check below)
    gpu_budget = max(0.0, machine.gpu_total_mb - vram_reserve_mb) if machine.gpu_available else None
    if (gpu_budget or 0) + (ram_budget if ram_budget is not None else float("inf")) < weights_mb:
        return {"verdict": "too_big", "num_ctx": 0, "gpu_layers": 0, "total_layers": model.layers + 1,
                "weights_mb": int(weights_mb), "kv_mb": 0, "limit": "ram"}
    if model.embedding:
        on_gpu = bool(gpu_budget and weights_mb + 256 <= gpu_budget)
        return {"verdict": "gpu" if on_gpu else ("split" if gpu_budget and gpu_budget > 0 else "cpu"),
                "num_ctx": model.context, "gpu_layers": model.layers + 1 if on_gpu else 0,
                "total_layers": model.layers + 1, "weights_mb": int(weights_mb), "kv_mb": 0, "limit": "native"}
    kv = kv_layout(model.model_info(), cache_type)
    prefill = prefill_tokens_per_s_per_b / max(model.active_b or model.params_b, 0.1)
    cap = quality_cap(model.params_b, quality_caps) if quality_caps else quality_cap(model.params_b)
    plan = plan_context(weights_mb=weights_mb, kv=kv, native=model.context, cap=cap, floor=floor,
                        gpu_budget_mb=gpu_budget, ram_budget_mb=ram_budget, prefill_tps=prefill,
                        max_reread_s=cpu_max_reread_s, billions=model.params_b)
    total = plan.total_layers
    usable_ctx = plan.memory_ctx
    if plan.gpu_layers is None or plan.gpu_layers == 0:
        verdict = "cpu"
        if cpu_max_reread_s > 0:            # the planner's speed limit, without its floor: what reads in time on a CPU
            usable_ctx = min(usable_ctx, round_context_down(prefill * cpu_max_reread_s))
    elif plan.gpu_layers >= total:
        verdict = "gpu"
    else:
        verdict = "split"
    return {"verdict": verdict, "num_ctx": plan.num_ctx, "memory_ctx": plan.memory_ctx, "usable_ctx": usable_ctx,
            "gpu_layers": plan.gpu_layers or 0, "total_layers": total, "weights_mb": int(weights_mb), "kv_mb": plan.kv_mb,
            "limit": plan.limit}


def _entry(model: CatalogueModel, result: dict, installed: set[str]) -> dict[str, Any]:
    return {"name": model.name, "uses": list(model.uses), "size_gb": model.size_gb, "params_b": model.params_b,
            "active_b": model.active_b or None, "context": model.context, "licence": model.licence,
            "capabilities": list(model.capabilities), "note": model.note, "approximate": True,
            "installed": _installed(model.name, installed), "command": f"ollama pull {model.name}", "fit": result}


def _usable(entry: dict, use: str) -> bool:
    result = entry["fit"]
    return result["verdict"] != "too_big" and result.get("usable_ctx", result["num_ctx"]) >= USES[use]["min_context"]


def propose(entries: list[dict]) -> dict[str, dict[str, Any]]:
    """
    The model proposed for each use (see the module docstring), with the reason. A mixture-of-experts model split
    between GPU and CPU counts as a GPU fit: only its few active parameters are read per token, so it stays fast.
    """
    by_name = {entry["name"]: entry for entry in entries}
    proposals: dict[str, dict[str, Any]] = {}
    for use, spec in USES.items():
        candidates = [by_name[name] for name in spec["order"] if name in by_name]
        if not candidates:
            continue
        chosen, reason = None, ""
        tiers = (("fits_gpu", lambda e: e["fit"]["verdict"] == "gpu" or (e["fit"]["verdict"] == "split" and e["active_b"])),
                 ("split", lambda e: e["fit"]["verdict"] == "split"),
                 ("cpu", lambda e: e["fit"]["verdict"] == "cpu"))
        for why, accepted in tiers:
            chosen = next((e for e in candidates if accepted(e) and _usable(e, use)), None)
            if chosen:
                reason = why
                break
        if chosen is None:
            runnable = [e for e in candidates if e["fit"]["verdict"] != "too_big"]
            chosen = min(runnable or candidates, key=lambda e: e["size_gb"])
            reason = "smallest" if runnable else "none_fits"
        proposals[use] = {"model": chosen["name"], "reason": reason, "installed": chosen["installed"],
                          "command": chosen["command"]}
    return proposals


async def catalogue_report(services: ModelAccess) -> dict[str, Any]:
    """Machine, catalogue with the fit of every model, proposals per use and the installed models."""
    from engine.llm.residency.gpu_memory import query_ram_memory
    from engine.llm.residency.memory_planner import (
        AUTO_VRAM_RESERVE_RATIO, CPU_PREFILL_TOKENS_PER_S_PER_B, FIT_MARGIN_MB, RAM_RESERVE_MB, RAM_RESERVE_RATIO,
        minimum_context, ollama_kv_cache_type,
    )

    planner = services.memory_planner
    gpu = await planner.gpu(fresh=True)
    ram = query_ram_memory()
    machine = Machine(gpu_total_mb=gpu.total_mb, gpu_available=gpu.available,
                      gpu_names=await gpu_names() if gpu.available else [], ram_total_mb=ram.get("total_mb", 0),
                      cpus=os.cpu_count() or 0)
    policy = planner.policy
    vram_reserve = policy.vram_reserve_mb or (FIT_MARGIN_MB + gpu.total_mb * AUTO_VRAM_RESERVE_RATIO)
    ram_reserve = max(RAM_RESERVE_MB, machine.ram_total_mb * RAM_RESERVE_RATIO)
    try:
        listed = await services.ollama.list_models()
        installed = {str(m.get("name") or m.get("model")) for m in listed}
        sizes = {str(m.get("name") or m.get("model")): int(m["size"] / MB) for m in listed
                 if isinstance(m.get("size"), (int, float))}
        ollama_ok = True
    except Exception:                                    # noqa: BLE001 - Ollama not running: the guide still works
        installed, sizes, ollama_ok = set(), {}, False
    cache_type = ollama_kv_cache_type()
    entries = []
    for model in CATALOGUE:
        result = fit(model, machine, vram_reserve_mb=vram_reserve, ram_reserve_mb=ram_reserve, floor=minimum_context(),
                     cache_type=cache_type, quality_caps=policy.quality_caps, cpu_max_reread_s=policy.cpu_max_reread_s,
                     prefill_tokens_per_s_per_b=CPU_PREFILL_TOKENS_PER_S_PER_B)
        entries.append(_entry(model, result, installed))
    chat_models = [name for name in installed if "embed" not in name and name.split(":")[0] not in ("bge-m3",)]
    return {"machine": machine.to_dict(), "kv_cache": cache_type, "ollama": ollama_ok,
            "installed": sorted(installed), "has_chat_model": bool(chat_models),
            "installed_sizes_mb": sizes, "reserves_mb": {"vram": int(vram_reserve), "ram": int(ram_reserve)},
            "uses": {use: dict(spec) for use, spec in USES.items()}, "context_step": CONTEXT_STEP,
            "models": entries, "proposals": propose(entries),
            "source": "ollama.com library listings and model cards (sizes rounded, approximate)"}
