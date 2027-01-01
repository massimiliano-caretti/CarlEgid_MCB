"""The MlBudgetTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import (
    ERRORS,
    _args,
    _existing,
    _helper_failure,
    _nested,
    _require,
    _result,
    _settings,
    measured_vram,
)


def _shape(args: dict, context: ToolContext):
    from engine.domains.science.mlresearch import architecture, budget, formats

    if args.get("model_folder"):
        return budget.shape_from_folder(_existing(args["model_folder"], context, "model folder"))
    if args.get("gguf"):
        info = formats.read_gguf(_existing(args["gguf"], context, "GGUF file"))
        shape = budget.shape_from_gguf(info)
        args.setdefault("weights_mb", round(info["size_bytes"] / 2**20, 1))
        return shape
    if args.get("architecture"):
        found = architecture.analyse(args["architecture"], max_rows=0)
        return budget.ModelShape(params=float(found["params"]), kind="generic",
                                 activation_elements=float(found["activation_elements_per_sample"]))
    keys = ("params", "layers", "hidden", "heads", "kv_heads", "vocab", "intermediate", "gated_mlp", "kind",
            "activation_elements", "name")
    values = {k: args[k] for k in keys if k in args}
    if "params" not in values and values.get("layers") and values.get("hidden"):
        values["params"] = budget.transformer_params(int(values["layers"]), int(values["hidden"]),
                                                     int(values.get("heads") or 1), int(values.get("kv_heads") or 0),
                                                     int(values.get("vocab") or 0),
                                                     int(values.get("intermediate") or 4 * int(values["hidden"])),
                                                     bool(values.get("gated_mlp")))
    if "params" not in values:
        raise ValueError("describe the model: model_folder, gguf, architecture, or params (+ layers, hidden, "
                         "heads, vocab for transformers)")
    values["params"] = float(values["params"])
    return budget.ModelShape(**values)


def _setup(args: dict, context: ToolContext):
    from engine.domains.science.mlresearch import budget

    fields = {f: args[f] for f in ("mode", "dtype", "mixed_precision", "optimizer", "batch", "seq_len",
                                   "checkpointing", "flash_attention", "lora_rank", "trainable_share",
                                   "language_model", "weights_mb") if f in args}
    fields.setdefault("overhead_mb", float(args.get("overhead_mb", _settings(context).overhead_mb)))
    return budget.Setup(**fields)


class MlBudgetTool(DomainTool):
    name = "ml_budget"
    group = "science"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("model_folder", "gguf")
    description = (
        "GPU memory of a training / inference run estimated by CarlEgid's code before running it (analytic "
        "formulas: weights, gradients, optimizer states, activations, logits, KV cache, a configurable overhead) "
        "against the free VRAM measured now with nvidia-smi (NVIDIA GPUs; where it is not available give "
        "budget_mb). Operations: gpu (free / total VRAM, the Ollama models holding it), estimate (breakdown in MB), "
        "fit_batch (largest micro-batch within the budget + gradient accumulation), savings (mixed precision, bf16, "
        "checkpointing, 8-bit Adam, accumulation, LoRA / QLoRA vs plain fp32), measure (a toy MLP trained a few "
        "steps on the CUDA GPU in the training Python, sandboxed: measured peak memory; needs PyTorch, "
        "availability: doctor / capability discovery). The model: a Hugging Face folder, a .gguf file, an ml_arch "
        "description, or params / layers / hidden / heads / vocab. Each operation's arguments: find_tools "
        "'ml_budget <operation>'. Never unloads a model (ml_free_vram asks the user).")
    operations = specs.BUDGET_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_budget")
    annotations = ToolAnnotations(idempotent_hint=True)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("model_folder", "gguf"))

    def permission_summary(self, arguments: dict) -> str:
        return msg("GPU memory budget: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import budget

        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        await context.status(msg("ML budget: {operation}", operation=operation))
        try:
            if operation == "gpu":
                return _result("ml_budget gpu (measured)", await measured_vram(context))
            if operation == "measure":
                return await self._measure(args, context)
            model = await asyncio.to_thread(_shape, args, context)
            setup = _setup(args, context)
            if operation == "estimate":
                data = budget.estimate(model, setup)
            elif operation == "savings":
                data = {"rows": budget.savings(model, setup), "batch": setup.batch, "seq_len": setup.seq_len}
            elif operation == "fit_batch":
                vram = None
                budget_mb = float(args.get("budget_mb") or 0)
                if not budget_mb:
                    vram = await measured_vram(context)
                    if not vram["measured"]:
                        return ToolResult.failure("the free VRAM could not be measured (no nvidia-smi: no NVIDIA "
                                                  "GPU, or another vendor): give budget_mb")
                    budget_mb = vram["free_mb"] * float(_settings(context).vram_usable_share)
                data = budget.fit_batch(model, setup, budget_mb, int(args.get("effective_batch") or 0))
                if vram is not None:
                    data["vram"] = vram
                    if vram["ollama_vram_mb"]:
                        data["note"] = (f"Ollama models hold {vram['ollama_vram_mb']} MB of VRAM: they are unloaded "
                                        "ONLY if the user agrees (ml_free_vram asks)")
            else:
                return ToolResult.failure("operation: gpu, estimate, fit_batch, savings or measure")
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"ml_budget {operation}", data)

    async def _measure(self, args: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import MlHelperError, run_helper

        problem = _require(context, ["torch"])
        if problem:
            return ToolResult.failure(problem)
        vram = await measured_vram(context)
        if vram["measured"] and vram["free_mb"] < 1024:
            return ToolResult.failure(f"only {vram['free_mb']} MB of VRAM free: nothing measured (the chat model is "
                                      "never evicted without the user's OK: ml_free_vram asks)")
        try:
            answer = await run_helper(context, "measure", {"sizes": args.get("sizes"), "batch": args.get("batch"),
                                                           "steps": args.get("steps")}, gpu=True)
        except MlHelperError as exc:
            return ToolResult.failure(str(exc))
        if not answer.get("ok"):
            return _helper_failure(answer, context)
        return _result("ml_budget measure (measured on this GPU)", answer.get("result"))
