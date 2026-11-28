"""The MlFreeVramTool tool."""

from __future__ import annotations



from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.mlresearch.tools.common import measured_vram
from engine.core.service_views import ModelAccess


class MlFreeVramTool(DomainTool):
    name = "ml_free_vram"
    group = "science"
    read_only = False
    description = (
        "Unloads models from the local Ollama server to free GPU memory (VRAM) for a training or profiling run. The "
        "user confirms every call (it cannot be auto-approved), so the chat model is never evicted silently; "
        "propose it only when ml_budget / ml_train report that Ollama holds the VRAM a run needs. Stops at the first "
        "model that fails to unload. Measure again with ml_budget gpu afterwards. Nothing on disk changes: Ollama "
        "loads the model again when it is next used.")
    input_schema = {"type": "object", "properties": {
        "models": {"type": "array", "items": {"type": "string"},
                   "description": "Ollama model names to unload (absent or empty: every model Ollama has loaded)"},
        "reason": {"type": "string", "description": "Why the VRAM is needed (shown to the user)"}}}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def permission_summary(self, arguments: dict) -> str:
        names = ", ".join(str(m) for m in arguments.get("models") or []) or msg("every loaded model")
        return msg("Unload these Ollama models from the GPU: {models}\nReason: {reason}", models=names,
                   reason=str(arguments.get("reason") or "-"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        before = await measured_vram(context)
        wanted = [str(m) for m in arguments.get("models") or []] or [m["model"] for m in before["ollama_models"]]
        if not wanted:
            return ToolResult("No Ollama model is loaded: nothing to unload.")
        unloaded = []
        for name in wanted:
            try:
                services: ModelAccess = context.services
                await services.ollama.unload_model(name)
                unloaded.append(name)
            except Exception as exc:                                  # stops here; the ones before stay unloaded
                done = f" (already unloaded: {', '.join(unloaded)})" if unloaded else ""
                return ToolResult.failure(f"{name} could not be unloaded: {exc}{done}")
        free = f"{before['free_mb']} MB free" if before["measured"] else "not measured (no nvidia-smi)"
        return ToolResult(f"Unloaded: {', '.join(unloaded)}. VRAM before: {free}; Ollama frees it within seconds "
                          "(ml_budget gpu measures it again).")
