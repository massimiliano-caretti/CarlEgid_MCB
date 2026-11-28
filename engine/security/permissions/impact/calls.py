"""The impact of a tool call and the agent's policies per category."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.security.permissions.impact.model import (
    DEFAULT_POLICIES,
    IMPACT_TOOLS,
    POLICY_ASK,
    POLICY_AUTO,
    POLICY_DENY,
)
from engine.security.permissions.impact.commands import python_impact, shell_impact
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.security.permissions.impact.model import Impact


# ---------------------------------------------------------------------------
# Tool calls
# ---------------------------------------------------------------------------

def call_cwd(tool_name: str, arguments: dict, context: "ToolContext") -> Path:
    if tool_name == "run_shell":
        from engine.tools.code.execution import shell_cwd      # local import: code_tools imports the sandbox, which imports this
        return Path(os.path.realpath(shell_cwd(str(arguments.get("cwd") or ""), context)))
    if tool_name == "shell_session":
        from engine.security.guards.destructive_guard import session_cwd
        return Path(os.path.realpath(session_cwd(context)))
    return Path(os.path.realpath(context.code_root))


def impact_for_call(tool_name: str, arguments: dict, context: "ToolContext") -> Impact | None:
    """Impact of a call of an impact-aware tool (None for the others, or when there is nothing to run)."""
    if tool_name not in IMPACT_TOOLS:
        # Tools that declare their own impact (e.g. git_push: a git remote operation; forge_pr: the forge host)
        registry = getattr(getattr(context, "services", None), "tools", None)
        tool = registry.get(tool_name) if registry is not None and hasattr(registry, "get") else None
        hook = getattr(tool, "call_impact", None)
        return hook(arguments, context) if callable(hook) else None
    if tool_name == "shell_session" and arguments.get("action") not in ("run", "start"):
        return None
    cwd = call_cwd(tool_name, arguments, context)
    if tool_name == "run_python":
        impact = python_impact(str(arguments.get("code") or ""), cwd)
    else:
        impact = shell_impact(str(arguments.get("command") or ""), cwd)
    # A reason for the network given without network=true asks for it too, unless network says no (live 2026-11-20,
    # qwen3.5:9b: every run_shell / run_python carried network_reason and never network=true, so a download failed
    # with the network off and the model gave the step up)
    reason = str(arguments.get("network_reason") or "").strip()
    if arguments.get("network") in (True, "true", "yes", 1) or (reason and arguments.get("network") in (None, "")):
        impact.network = True
        impact.network_reason = str(arguments.get("network_reason") or arguments.get("reason") or "")[:300] or \
            "requested by the agent"
    return impact


def policies(agent: Any) -> dict[str, str]:
    """Policy of every category: the settings over the defaults (unknown values = ask)."""
    configured = dict(getattr(agent, "impact_policies", None) or {})
    result = dict(DEFAULT_POLICIES)
    for category, value in configured.items():
        if category in result:
            text = str(value).strip().lower()
            result[category] = text if text in (POLICY_AUTO, POLICY_ASK, POLICY_DENY) else POLICY_ASK
    return result
