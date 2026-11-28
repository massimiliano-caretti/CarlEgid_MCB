"""
minimize_failure tool: delta debugging of a failing input (engine/coding/assist/minimize.py).

Given an input file that makes a command fail, removes chunks of a COPY of it (lines, or characters) while the
SAME failure persists, and returns the smallest failing input. The command runs in the sandbox (purpose "tests",
network off) like trace_execution; the user's file is never modified. The command is chosen by the model: when the
sandbox does not isolate (no bubblewrap, or the sandbox is off) it would run on the host, so the call then needs
the user's confirmation, and the permission summary says so.
"""

from __future__ import annotations

import asyncio
import logging

from engine.tools.framework.base import PATH_SCOPE_SHELL, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_S = 120.0
DEFAULT_MAX_TESTS = 200


class MinimizeFailureTool(Tool):
    name = "minimize_failure"
    group = "code"
    path_scope = PATH_SCOPE_SHELL
    path_arguments = ("path", "input_path")
    default_path = "."
    description = (
        "Delta debugging: shrinks an input file that makes a command fail to the smallest one with the SAME failure, "
        "on a copy. The command runs sandboxed, repeatedly, with {input}, e.g. 'python parse.py {input}'."
    )
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "input_path": {"type": "string", "description": "Failing input file"},
            "command": {"type": "string", "description": "Failing command with {input}"},
            "granularity": {"type": "string", "default": "lines", "description": "lines, chars; others: lines"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
        "required": ["input_path", "command"],
    }

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.coding.assist.api_cards import sandbox_isolated
        return not sandbox_isolated(context)

    def permission_summary(self, arguments: dict) -> str:
        from engine.sandbox.core import isolation_available
        where = ("in the chat's sandbox, no network (not isolated if the sandbox is off in Settings)" if isolation_available()
                 else "on this computer WITHOUT isolation (no bubblewrap or container isolation available)")
        return (f"minimize_failure (runs the command repeatedly {where}): {str(arguments.get('command') or '')[:240]} "
                f"on {str(arguments.get('input_path') or '')[:120]}")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.assist.minimize import PLACEHOLDER, minimize_failure

        input_path = str(arguments.get("input_path") or "").strip()
        command = str(arguments.get("command") or "").strip()
        if not input_path or not command:
            return ToolResult.failure("input_path and command are required")
        if PLACEHOLDER not in command:
            return ToolResult.failure("command must contain {input} where the input file path goes, "
                                      "e.g. 'python parse.py {input}'")
        services: SettingsView = context.services
        agent = services.settings.agent
        budget = _number(getattr(agent, "minimize_budget_s", DEFAULT_BUDGET_S), DEFAULT_BUDGET_S)
        max_tests = int(_number(getattr(agent, "minimize_max_tests", DEFAULT_MAX_TESTS), DEFAULT_MAX_TESTS))
        try:
            # the same resolution as target_paths(), which the permission checks saw
            root = self.target_paths({"path": str(arguments.get("path") or ".")}, context)[0]
            if not root.is_dir():
                return ToolResult.failure(f"folder not found: {root}")
            source = self.target_paths({"input_path": input_path}, context)[0]
            outcome = await minimize_failure(context, root, str(source), command,
                                             str(arguments.get("granularity") or "lines"), budget, max_tests)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("minimize_failure failed: %s", exc, exc_info=True)
            return ToolResult.failure(f"minimize_failure failed: {type(exc).__name__}: {exc}")
        if not outcome.ok:
            return ToolResult.failure(outcome.text)
        return ToolResult(outcome.text)


def _number(value, default: float) -> float:
    try:
        number = float(value)
        return number if number > 0 else default
    except (TypeError, ValueError):
        return default
