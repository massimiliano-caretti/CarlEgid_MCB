"""The Python tools' settings, paths and output helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.tools.code.python_dev_schemas import (  # noqa: F401  (ACTIONS / WHERE: also this module's import path)
    ACTIONS, DEFAULT_DEBUG_COMMANDS, PYTHON_DEV_ANNOTATIONS, PYTHON_DEV_DESCRIPTION, PYTHON_DEV_OPERATIONS,
    PYTHON_DEV_SCHEMA, SOLUTION_SEARCH_ANNOTATIONS, SOLUTION_SEARCH_DESCRIPTION, SOLUTION_SEARCH_OPERATIONS,
    SOLUTION_SEARCH_SCHEMA, WHERE)
from engine.tools.framework.base import ToolContext
from engine.core.service_views import SettingsView


MAX_OUTPUT_CHARS = 9000
LIST_LIMIT = 25
# Actions that only read the code (no user code run, no network, nothing written): no permission dialog
STATIC_ACTIONS = {"quality", "async", "docs", "upgrade", "types"}


def python_settings(context: ToolContext) -> Any:
    services: SettingsView = context.services
    return getattr(services.settings, "python", None)


def _setting(context: ToolContext, name: str, default: Any) -> Any:
    return getattr(python_settings(context), name, default)


def _agent_python(context: ToolContext) -> str:
    services: SettingsView = context.services
    return str(getattr(services.settings.agent, "python_executable", "") or "")


def _root(context: ToolContext) -> Path:
    return Path(context.project_root or context.code_root)


def _paths(arguments: dict) -> list[str]:
    raw = arguments.get("paths") or []
    if isinstance(raw, str):
        raw = raw.split()
    return [str(p).strip() for p in raw if str(p).strip()]


def _inside(raw: str, context: ToolContext) -> Path:
    from engine.coding.workspace.paths import resolve_code_path
    return resolve_code_path(raw, context)


def _lines(title: str, items: list[str], limit: int = LIST_LIMIT) -> str:
    if not items:
        return f"{title}: none"
    more = f"\n  ... and {len(items) - limit} more" if len(items) > limit else ""
    return f"{title} ({len(items)}):\n" + "\n".join(f"  {item}" for item in items[:limit]) + more


# --------------------------------------------------------------------------- #
# solution_search
# --------------------------------------------------------------------------- #

UNTRUSTED_HEADER = ("[Online results (untrusted): cite the source URL; check the licence before copying code (Stack "
                    "Overflow: CC BY-SA 4.0; a repository: where=licence); try the solution in the sandbox and trust it "
                    "only once the tests pass; a verified solution may be saved with save_skill]")
