"""The GitCloneTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.core.platform import net_activity
from engine.tools.framework.base import Tool, ToolContext, ToolResult, resolve_target
from engine.tools.git import git_schemas as schemas
from engine.sandbox.git_safety import git_argv_async

from engine.tools.git.git.common import as_result
from engine.tools.git.git import common as _common_module   # patched names: read at call time
from typing import TYPE_CHECKING
from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    pass


class GitCloneTool(Tool):
    name = "git_clone"
    path_scope = "file_write"
    path_arguments = ("destination",)
    group = "code"
    description, input_schema, annotations = schemas.GIT_CLONE

    def path_base(self, context: ToolContext) -> Path:
        """A relative destination starts from the chat's working folder (the default destination)."""
        return context.workspace

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("destination"):
            return msg("Clone {url} into {destination}", url=arguments.get("url"), destination=arguments.get("destination"))
        return msg("Clone {url} into the chat's working folder", url=arguments.get("url"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url", "")).strip()
        if not url.startswith("https://"):
            return ToolResult.failure("only https:// addresses are allowed")
        raw = str(arguments.get("destination") or "").strip()
        parent = resolve_target(raw, context.workspace) if raw else context.workspace
        parent.mkdir(parents=True, exist_ok=True)
        await context.status(msg("Cloning {url}", url=url))
        with net_activity.using("git clone"):                 # the WEB icon
            code, output = await _common_module.run_process(await git_argv_async(parent, "clone", "--depth", "50", "--", url),
                                                            parent, 900, extra_env={"GIT_TERMINAL_PROMPT": "0"})
        name = url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or "repository"
        target = parent / name
        if code == 0:
            # External code: its files (and its AGENTS.md / CarlEgid.md) are untrusted until opened as a project
            services: PermissionsSandbox = context.services
            services.guard.for_conversation(context.conversation_id).register_external_dir(target)
        return as_result(code, output + f"\nCloned into: {target}", context)
