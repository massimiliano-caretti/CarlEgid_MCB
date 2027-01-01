"""The JuliaSessionTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.domains.computing.julia.session import manager
from engine.domains.computing.julia import tool_schemas as defs
from engine.security.guards.deletion_runtime import settle_into
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.computing.julia.tools.common import _no_julia, run_in_session, session_text
from engine.core.service_views import SettingsView


def _outputs_snapshot(context: ToolContext) -> dict[str, float]:
    folder = context.workspace / "outputs"
    try:
        return {str(p): p.stat().st_mtime for p in folder.iterdir() if p.is_file()}
    except OSError:
        return {}


def _new_outputs(before: dict[str, float], context: ToolContext) -> list[Path]:
    after = _outputs_snapshot(context)
    return [Path(p) for p, mtime in sorted(after.items()) if before.get(p) != mtime]


# --------------------------------------------------------------------------- #
# julia_session
# --------------------------------------------------------------------------- #

class JuliaSessionTool(DomainTool):
    name = "julia_session"
    group = "code"
    keyword_only = True                        # offered only by the Julia pack / agent, never as a semantic extra
    description = defs.SESSION_DESCRIPTION
    input_schema = defs.SESSION_SCHEMA
    operations, operation_key = defs.SESSION_OPERATIONS, "action"
    path_scope = "shell"
    path_arguments = ()
    default_path = "."

    def permission_summary(self, arguments: dict) -> str:
        if (arguments.get("action") or "run") != "run":
            return msg("Julia session: {action}", action=arguments.get("action"))
        return msg("Run in the Julia session of the chat:\n\n{code}", code=arguments.get("code", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "run")
        if action == "reset":
            stopped = await manager().reset(context.conversation_id)
            return ToolResult("Julia session restarted (variables cleared)." if stopped else "No Julia session was running.")
        if action == "status":
            status = manager().status(context.conversation_id)
            if not status.get("running"):
                return ToolResult("No Julia session is running in this chat (the next call starts one).")
            return ToolResult(f"Julia session running for {status['since_s']} s (pid {status['pid']}); project "
                              f"{status['project'] or 'default environment'}; network {status['network'] or 'off'}; "
                              f"GPU {'on' if status['gpu'] else 'off'}.")
        code = str(arguments.get("code") or "")
        if not code.strip():
            return ToolResult.failure("empty code")
        missing = _no_julia(context)
        if missing:
            return missing
        before = _outputs_snapshot(context)
        reply, refusal, net = await run_in_session(self, arguments, context, code)
        if refusal is not None:
            return refusal
        files = _new_outputs(before, context)
        text = session_text(reply)
        if files:
            text += "\n--- files ---\n" + "\n".join(str(p) for p in files)
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        return await settle_into(net, ToolResult(truncate(text, limit), ok=bool(reply.get("ok")), files=files))
