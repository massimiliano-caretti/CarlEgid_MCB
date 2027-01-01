"""
UNS-7: what a run can be exported from and with, for finetune_read checkpoints and finetune_run export.

  checkpoints   the run's checkpoints and final adapter (scripts/training/lora_checkpoints.py: step, train / eval loss
                at that step, size, time), the best by eval loss (or why there is none), and the export's options
                here: the GGUF types the installed llama-quantize lists, whether the importance matrix can be made
  offload       the importance-matrix pass's -ngl and threads from the fine-tuning's VRAM planner: the measured free
                VRAM x mlresearch.vram_usable_share, minus the chat model's room when it is not loaded
                (lease_keeper.chat_room_mb) and mlresearch.overhead_mb; the layers that fit there (0 = the CPU)
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.service_views import SettingsView
from engine.domains.science.mlresearch.tools.common import _settings, measured_vram
from engine.tools.framework.base import ToolContext, ToolResult


def _llamacpp_binary(settings) -> str:
    return getattr(getattr(settings, "llamacpp", None), "binary", "") or ""


def export_options(settings) -> dict:
    """The GGUF types and the importance matrix this computer's llama.cpp offers (read once per binary)."""
    from engine.domains.science.mlresearch import load_train_lora

    lora = load_train_lora()
    llama = lora.find_llamacpp(_llamacpp_binary(settings))
    types = list(lora.installed_types(llama.quantize))
    imatrix = lora.find_imatrix(llama.quantize)
    missing = [what for what, found in (("convert_hf_to_gguf.py", llama.convert_hf), ("llama-quantize", llama.quantize),
                                        ("llama-imatrix", imatrix)) if found is None]
    return {"routes": list(lora.ROUTES), "quantize": types or ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"],
            "quantize_listed": bool(types), "imatrix_types": [name for name in types if name in lora.IMATRIX_TYPES],
            "imatrix": not missing, "imatrix_missing": missing,
            "llama_quantize": str(llama.quantize) if llama.quantize else None}


async def checkpoints(handle: str, context: ToolContext) -> ToolResult:
    """finetune_read checkpoints: the run's export sources and the export's options (read only)."""
    from engine.domains.science.mlresearch import load_train_lora
    from engine.domains.science.mlresearch.tools import lora

    run_dir, refusal = lora.run_dir_of(handle, context)
    if run_dir is None:
        return ToolResult.failure(refusal)
    module = await asyncio.to_thread(load_train_lora)
    rows = await asyncio.to_thread(module.list_checkpoints, run_dir)
    top, reason = module.best_checkpoint(rows)
    services: SettingsView = context.services
    options = await asyncio.to_thread(export_options, services.settings)
    public = [{key: row[key] for key in ("name", "step", "train_loss", "eval_loss", "size_mb", "adapter_mb", "time")}
              for row in rows]
    lines = [f"- {row['name']}: step {row['step']}, train loss {row['train_loss']}, eval loss {row['eval_loss']}, "
             f"{row['size_mb']} MB" for row in public] or ["- none yet"]
    text = (f"Export sources of {run_dir.name}:\n" + "\n".join(lines)
            + (f"\nBest: {top['name']} (eval loss {top['eval_loss']})" if top else f"\nBest: none ({reason})")
            + f"\nGGUF types here: {', '.join(options['quantize'])}; importance matrix: "
            + ("yes" if options["imatrix"] else f"no ({', '.join(options['imatrix_missing'])} not found)"))
    return ToolResult(text, structured={"operation": "checkpoints", "handle": run_dir.name, "checkpoints": public,
                                        "best": top["name"] if top else None, "best_reason": reason,
                                        "export": options})


async def offload(context: ToolContext, base_model: Path) -> dict:
    """-ngl / threads of the importance-matrix pass, with the numbers they came from."""
    from engine.domains.science.mlresearch import load_train_lora
    from engine.domains.science.mlresearch.training.lease_keeper import chat_room_mb

    lora = await asyncio.to_thread(load_train_lora)
    ml = _settings(context)
    vram = await measured_vram(context)
    chat_model, room = await chat_room_mb(context.services)
    usable = (float(vram["free_mb"]) * float(ml.vram_usable_share) - room - float(ml.overhead_mb)
              if vram["measured"] else 0.0)
    model_mb = await asyncio.to_thread(lora.weights_mb, Path(base_model))
    layers = await asyncio.to_thread(lora.model_layers, Path(base_model))
    return {"ngl": lora.offload_layers(usable, model_mb, layers), "threads": lora.default_threads(),
            "basis": {"measured": bool(vram["measured"]), "free_mb": vram["free_mb"], "chat_model": chat_model,
                      "chat_room_mb": round(room), "usable_mb": round(max(usable, 0.0)), "model_mb": round(model_mb),
                      "layers": layers}}
