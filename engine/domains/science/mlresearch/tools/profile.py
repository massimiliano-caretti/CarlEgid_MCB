"""The MlProfileTool tool."""

from __future__ import annotations

from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.mlresearch.tools.common import (
    _existing,
    _helper_failure,
    _nested,
    _require,
    _result,
    measured_vram,
)


# --------------------------------------------------------------------------- #
# ml_profile
# --------------------------------------------------------------------------- #

class MlProfileTool(DomainTool):
    name = "ml_profile"
    group = "science"
    read_only = False
    path_scope = "file_read"
    path_arguments = ("script",)
    description = (
        "Runs a training / inference script once under torch.profiler in the training Python (sandboxed, network "
        "off, GPU allowed; needs PyTorch, availability: doctor / capability discovery) and reports the measured "
        "top operators by CPU and, with a CUDA GPU, CUDA time, peak CUDA memory, time shares (data loading, "
        "host-device copies, optimizer, GPU idle) and the bottleneck named by CarlEgid's rules. Writes a Chrome "
        "trace (and with memory_snapshot a CUDA memory snapshot) as NEW files in the chat's outputs folder; the "
        "script itself may write in its own folder (covered by the deletion snapshot when enabled). Keep the run short (few "
        "steps). Memory estimates without running: ml_budget.")
    input_schema = {"type": "object", "properties": {
        "script": {"type": "string", "description": "The Python script to profile (run in its own folder)"},
        "argv": {"type": "array", "items": {"type": "string"}, "default": [],
                 "description": "Command-line arguments of the script"},
        "memory_snapshot": {"type": "boolean", "default": False,
                            "description": "Also record a CUDA memory snapshot (.pickle, CUDA GPUs only)"}},
        "required": ["script"]}
    annotations = ToolAnnotations(idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("script",))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Profile the script {script} with torch.profiler", script=str(arguments.get("script") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import MlHelperError, run_helper
        from engine.security.guards.deletion_runtime import net_guard, open_net
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for

        problem = _require(context, ["torch"])
        if problem:
            return ToolResult.failure(problem)
        try:
            script = _existing(arguments.get("script"), context, "script")
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        vram = await measured_vram(context)
        if vram["measured"] and vram["free_mb"] < 1024 and vram["ollama_models"]:
            return ToolResult.failure(f"only {vram['free_mb']} MB of VRAM free and Ollama holds "
                                      f"{vram['ollama_vram_mb']} MB: ask the user whether to free it (ml_free_vram)")
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, cwd=script.parent, network=False, gpu=True)
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return refusal
        await context.status(msg("Profiling {script}", script=script.name))
        try:
            async with net_guard(net):                       # deletion snapshot around the user's code
                answer = await run_helper(context, "profile", {"script": str(script),
                                                               "argv": arguments.get("argv") or [],
                                                               "memory_snapshot": bool(arguments.get("memory_snapshot"))},
                                          readable=[script.parent], writable=[script.parent], gpu=True,
                                          cwd=script.parent)
        except MlHelperError as exc:
            return ToolResult.failure(str(exc))
        note = await net.settle() if net is not None else ""
        if not answer.get("ok"):
            return _helper_failure(answer, context)
        result = _result("ml_profile (measured)", answer.get("result"), [Path(f) for f in answer.get("files") or []])
        if note:
            result.output += f"\n{note}"
        return result
