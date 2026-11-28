"""The GitBranchTool tool."""

from __future__ import annotations

import re

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import as_result, git, repository


BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")


class GitBranchTool(Tool):
    name = "git_branch"
    path_scope = "file_write"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_BRANCH

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("create"):
            return msg("Create and switch to the branch '{name}' in {repo}",
                       name=arguments.get("name"), repo=arguments.get("repo") or ".")
        return msg("Switch to the branch '{name}' in {repo}", name=arguments.get("name"), repo=arguments.get("repo") or ".")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repo = repository(arguments.get("repo"), context)
        name = str(arguments.get("name", "")).strip()
        if not BRANCH_PATTERN.match(name) or name.startswith("-"):
            return ToolResult.failure("invalid branch name")
        args = ["switch", "-c", name] if arguments.get("create") else ["switch", name]
        code, output = await git(repo, *args)
        return as_result(code, output, context)
