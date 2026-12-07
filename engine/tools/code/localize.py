"""
localize: hierarchical fault localization on demand (engine/coding/analysis/localization/).

files (stack frames, failing tests, names in the question, repository index callers / callees / co-change)
-> suspicious functions / classes -> line ranges. Read-only. The model steps use a short standalone question to the
resident model (same context size as the turn, so it is not reloaded); without a model answer the deterministic picks
are returned.
"""

from __future__ import annotations

import logging

from engine.coding.workspace.paths import display_path, resolve_code_path
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

TASK_PREFIX = "Task to localize:\n{question}\n\n"


class LocalizeTool(Tool):
    name = "localize"
    group = "code"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    default_path = "."
    description = (
        "Fault localization: for a bug, traceback, failing test or feature request, ranks the files, functions and "
        "lines most likely to need a change, with reasons. When you do not know where to start; a known name: "
        "code_navigation."
    )
    annotations = ToolAnnotations(idempotent_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "Bug/task with traceback (omitted: the last one)"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
    }

    def permission_summary(self, arguments: dict) -> str:
        return f"localize: {str(arguments.get('question') or '')[:200]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.analysis import localization

        question = str(arguments.get("question") or "").strip()
        root = resolve_code_path(str(arguments.get("path") or "."), context)
        if not root.is_dir():
            return ToolResult.failure(f"folder not found: {root}")
        if not question:
            latest = localization.latest_for(context)
            if latest is not None and not latest.empty:
                return ToolResult(latest.note(), cards=[latest.card()])
            return ToolResult.failure("empty question: describe the bug or the task (with the traceback if any)")
        settings = getattr(getattr(context.services, "settings", None), "agent", None)
        ask = _model_ask(context, question) if getattr(settings, "localization_model_picks", True) else None
        result = await localization.localize(root, question, ask=ask,
                                             max_s=float(getattr(settings, "localization_max_s", 45) or 45),
                                             spectrum_runner=localization.spectrum_runner(context.services, context))
        if result.empty:
            return ToolResult(f"No candidate location found in {display_path(root, context)} for this question: name a "
                              "function, a file or paste the traceback, or use search_code.")
        localization.remember(context.services, context.conversation_id, result)
        return ToolResult(result.note(), cards=[result.card()])


def _model_ask(context: ToolContext, question: str):
    """Standalone side question to the resident model (no tools, low temperature, the turn's context size)."""
    async def ask(request: str, max_tokens: int) -> str:
        services: ModelAccess = context.services
        options: dict = {}
        try:
            model = await services.models.get(context.model_name)
            if model is not None:
                options = dict(await services.memory_planner.options_for(model, services.context_builder.context_window(model)))
        except Exception as exc:
            logger.debug("Planned options not available for localize: %s", exc)
        options.update({"temperature": 0.1, "num_predict": max_tokens})
        reply = await services.ollama.chat(context.model_name,
                                           [{"role": "user", "content": TASK_PREFIX.format(question=question[:3000]) + request}],
                                           think=False, options=options)
        return (reply.get("content") if isinstance(reply, dict) else str(reply or "")) or ""
    return ask
