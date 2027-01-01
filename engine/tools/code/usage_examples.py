"""
usage_examples: real code that uses a library symbol (the project's own calls, the docstring's doctests, the
installed package's examples / tests / README), for libraries the model barely knows.

Read-only. It imports the module in the project's interpreter to read its docstring, inside the chat's sandbox
(network off, project read-only; without an isolated sandbox only the standard library and packages installed
outside the project are imported), hence group "code": only with access to the computer. The search itself lives
in engine/coding/assist/usage_examples.py.
"""

from __future__ import annotations

import asyncio
import re

from engine.coding.assist.usage_examples import find_usage_examples, render_examples
from engine.coding.workspace.paths import resolve_code_path
from engine.coding.strategies.test_runner import project_python
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

MAX_EXAMPLES = 3
BUDGET_CHARS = 1800
VALID_NAME = re.compile(r"@?[A-Za-z_$][\w$.\-]*(?:/[\w$.\-]+)*")


class UsageExamplesTool(Tool):
    name = "usage_examples"
    read_only = True
    group = "code"
    path_scope = PATH_SCOPE_READ
    default_path = "."
    description = (
        "Real usage examples (max 3) of a library function/class from the project, doctests and the installed "
        "package's tests and README, for unfamiliar APIs; signatures: lookup_api."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Dotted name, e.g. 'httpx.AsyncClient.get'"},
            "path": {"type": "string", "default": ".", "description": "Project folder"},
        },
        "required": ["name"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("name", "")).strip()
        if not VALID_NAME.fullmatch(name):
            return ToolResult.failure("invalid name: use the form package.Class.method")
        root = resolve_code_path(str(arguments.get("path") or "."), context)
        if root.is_file():
            root = root.parent
        if not root.is_dir():
            return ToolResult.failure(f"folder not found: {root}")
        services: SettingsView = context.services
        python = project_python(context.code_root, str(services.settings.agent.python_executable))
        examples = await asyncio.to_thread(find_usage_examples, root, name, python, MAX_EXAMPLES, BUDGET_CHARS,
                                           context=context)
        text = render_examples(name, examples, BUDGET_CHARS)
        if not text:
            return ToolResult(f"No usage examples of {name} found (project code, docstring, installed package). "
                              "Use lookup_api for its real signature.")
        return ToolResult(text)
