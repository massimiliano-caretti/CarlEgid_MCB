"""
probe_function tool: run one Python function on generated edge-case inputs in the sandbox, measure how its running
time grows with the input size and compare it with its version before this turn (engine/coding/assist/probes).

The model gets facts (crash on [] at line 4, ~O(n^2) growth, "clamp(-1, 0, 10): 0 -> -1") instead of simulating the
code in its head. The same probes run automatically on the functions changed in a turn (probe_changes).
"""

from __future__ import annotations

import asyncio
import logging

from engine.tools.framework.base import PATH_SCOPE_SHELL, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

MODES = ("edge", "complexity", "differential")


class ProbeFunctionTool(Tool):
    name = "probe_function"
    group = "code"
    path_scope = PATH_SCOPE_SHELL
    path_arguments = ("path",)
    default_path = "."
    description = (
        "Runs a Python function on generated edge-case inputs in the sandbox, estimates its growth and compares it "
        "with the version before this turn, instead of reasoning about them."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "'file.py:function'"},
            "modes": {"type": "array", "items": {"type": "string"}, "default": list(MODES),
                      "description": "Unknown ones ignored"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
        "required": ["target"],
    }

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """It runs the project's code: without an isolated sandbox it would run on the host, so the user decides."""
        from engine.coding.assist.api_cards import sandbox_isolated
        return not sandbox_isolated(context)

    def permission_summary(self, arguments: dict) -> str:
        from engine.sandbox.core import isolation_available
        where = ("in the chat's sandbox, no network (not isolated if the sandbox is off in Settings)" if isolation_available()
                 else "on this computer WITHOUT isolation (no bubblewrap or container isolation available)")
        return f"probe_function ({where}): {str(arguments.get('target') or '')[:300]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.assist.probes import ProbeOptions, probe_function
        from engine.coding.workspace.paths import resolve_code_path

        target = str(arguments.get("target") or "").strip()
        if not target:
            return ToolResult.failure("target is required: 'path/to/file.py:function_name'")
        modes = arguments.get("modes") or list(MODES)
        if isinstance(modes, str):
            modes = [modes]
        modes = [m for m in modes if m in MODES] or list(MODES)
        try:
            root = resolve_code_path(str(arguments.get("path") or "."), context).resolve()
            if not root.is_dir():
                return ToolResult.failure(f"folder not found: {root}")
            services: SettingsView = context.services
            options = ProbeOptions.from_settings(services.settings.agent)
            report = await probe_function(context, root, target, modes, options=options)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("probe_function failed: %s", exc, exc_info=True)
            return ToolResult.failure(f"probe_function failed: {type(exc).__name__}: {exc}")
        if not report.probed:
            return ToolResult.failure(report.note(options.note_chars, verbose=True)
                                      or f"nothing probed: {report.not_run or 'unknown reason'}")
        result = ToolResult(report.note(max(options.note_chars, 2500), verbose=True))
        result.probe_report = report.to_dict()                  # card data for the caller (optional)
        return result
