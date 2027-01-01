"""
check_app tool: runs the user's web app and looks at it in the headless browser (engine/coding/verification/app_check/).

The app is detected (CarlEgid.md `verification: {app: ...}`, package.json dev/start scripts, Flask / FastAPI /
Django, a static index.html), started in the chat's sandbox on a free port, rendered (no clicks, no typing),
and stopped. The model gets the uncaught JavaScript errors, the console errors, the failed same-origin requests,
whether the page is blank, and the screenshot (attached to the chat). With `url` an app that is already running
is only opened. The result also goes into the verification card of the turn.

Not available to network users or without computer access (it runs code of the project).
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from engine.coding.verification.app_check import (AppSpec, detect_app, run_app_check, sandboxed_launcher,
                                                  static_file_spec)
from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

TOOL_BUDGET_S = 120.0


class CheckAppTool(Tool):
    name = "check_app"
    group = "code"
    path_scope = "shell"
    default_path = "."
    description = (
        "Starts the project's web app in the sandbox, renders its page in a headless browser, then stops it: returns "
        "JavaScript and console errors, failed requests, a blank page and a screenshot. After changing a web UI "
        "(unit tests: run_tests)."
    )
    annotations = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "A running app's URL (nothing started)"},
            "path": {"type": "string", "default": ".", "description": "App folder or .html"},
        },
    }

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("url"):
            return msg("Open {url} in a headless browser and report its errors", url=arguments["url"])
        return msg("Start the web app in {path}, look at it in a headless browser, then stop it",
                   path=arguments.get("path") or ".")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if context.restricted or not context.computer_access:
            return ToolResult.failure("check_app is not available here: it runs the project's code (computer access "
                                      "is needed and network users cannot use it)")
        from engine.coding.workspace.paths import resolve_code_path
        from engine.coding.verification.loop_hooks import session_for

        url = str(arguments.get("url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            return ToolResult.failure("url must start with http:// or https://")
        target = resolve_code_path(str(arguments.get("path") or "."), context)
        spec: AppSpec | None = None
        root = target if target.is_dir() else target.parent
        services: ConversationStorage = context.services
        if not url:
            if target.is_file() and target.suffix.lower() in (".html", ".htm"):
                spec = static_file_spec(target)
            elif not target.is_dir():
                return ToolResult.failure(f"folder not found: {target}")
            else:
                spec = detect_app(root, str(services.settings.agent.python_executable))
                if spec is None:
                    return ToolResult.failure(
                        "no web app recognised in this folder (package.json dev/start script with a web framework, "
                        "Flask/FastAPI/Django, index.html). Configure it in CarlEgid.md front matter: "
                        "verification: {app: {command: '... {port}', url: 'http://127.0.0.1:{port}/'}}, or pass url.")
        session = session_for(context)
        shot = context.workspace / "outputs" / f"app_check_{time.strftime('%Y%m%d_%H%M%S')}.png"
        await context.status(msg("Starting the app and opening it in a headless browser"))
        writable = [root] + ([context.project_root] if context.project_root else [])
        result = await run_app_check(
            root, python=str(services.settings.agent.python_executable), screenshot_path=shot,
            budget_s=TOOL_BUDGET_S, launcher=sandboxed_launcher(context, writable), spec=spec, url=url,
            log_dir=context.workspace / "logs")
        if result.screenshot is not None:
            try:
                result.screenshot_file = services.files.register(context.conversation_id, result.screenshot,
                                                                         origin="generated")
            except Exception as exc:
                logger.info("Screenshot not registered: %s", exc)
        if session is not None and (session.root == root.resolve() or url):
            session.note_app_check(result)                       # shown in the verification card of the turn
        blocking = [f for f in result.findings() if f.blocking]
        files = [result.screenshot] if result.screenshot is not None and Path(result.screenshot).exists() else []
        ok = not result.not_run and not result.failure
        output = result.text_for_model()
        if blocking:
            output += "\nFix these problems: " + "; ".join(str(f.message) for f in blocking)
        return ToolResult(output, ok=ok, files=files)
