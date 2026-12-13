"""
trace_execution tool: runtime values of the code, block by block, for debugging (engine/coding/runtime_trace).

Runs a pytest test id, a script with arguments or a module:function(args) expression in the sandbox under a tracer
restricted to the project's files, and returns a compact table per function call: the local variables that changed
in each block, the branches taken, loop iterations (middle iterations collapsed), return values and exceptions with
the locals of their frame. JavaScript/TypeScript: best effort (exported functions only); other languages: "not
supported" with the alternative.

The result carries `trace_outcome` / `trace_failed` (read by the debugging protocol, engine/agents/modes/debug_mode.py).
"""

from __future__ import annotations

import asyncio
import logging

from engine.tools.framework.base import PATH_SCOPE_SHELL, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)


class TraceExecutionTool(Tool):
    name = "trace_execution"
    group = "code"
    path_scope = PATH_SCOPE_SHELL
    path_arguments = ("path",)
    default_path = "."
    description = (
        "Debugging: runs a failing test, script or call under a tracer and shows the RUNTIME VALUES block by block "
        "(changed locals, branches, loops, returns, exceptions) instead of adding prints. Python; JavaScript best "
        "effort. Sandboxed."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string",
                       "description": "pytest id, 'script.py args' or 'module:function(\"literal args\")'"},
            "focus": {"type": "array", "items": {"type": "string"},
                      "description": "Functions or files to trace (omitted: this turn's changes, the failure)"},
            "max_events": {"type": "integer", "default": 400, "description": "Blocks recorded, clamped 10-5000"},
            "path": {"type": "string", "default": ".", "description": "Project folder (files to watch go in focus)"},
        },
        "required": ["target"],
    }
    annotations = ToolAnnotations(open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """It runs the project's code: without an isolated sandbox it would run on the host, so the user decides."""
        from engine.coding.assist.api_cards import sandbox_isolated
        return not sandbox_isolated(context)

    def permission_summary(self, arguments: dict) -> str:
        from engine.sandbox.core import isolation_available
        where = ("sandbox, no network (not isolated if the sandbox is off in Settings)" if isolation_available()
                 else "on this computer WITHOUT isolation (no bubblewrap or container isolation available)")
        return f"trace_execution ({where}): {str(arguments.get('target') or '')[:300]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.runtime_trace import run_trace

        target = str(arguments.get("target") or "").strip()
        if not target:
            return ToolResult.failure("target is required: a pytest test id, a script path with arguments, or "
                                      "module:function(args)")
        focus = arguments.get("focus")
        if isinstance(focus, str):
            focus = [focus]
        try:
            outcome = await run_trace(context, target, focus or None, arguments.get("max_events"),
                                      str(arguments.get("path") or "."))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("trace_execution failed: %s", exc, exc_info=True)
            return ToolResult.failure(f"trace_execution failed: {type(exc).__name__}: {exc}")
        result = ToolResult(outcome.text, ok=outcome.ok)
        result.trace_outcome = outcome.outcome               # read by the debugging protocol (agents/debug_mode.py)
        result.trace_failed = outcome.failed
        return result
