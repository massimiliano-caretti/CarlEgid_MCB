"""The GitStatusTool tool."""

from __future__ import annotations


from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import as_result, each_repository, git, open_repositories, repository


class GitStatusTool(Tool):
    name = "git_status"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_STATUS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repos = open_repositories(arguments, context)          # several repositories open: all of them
        if repos:
            code, output = await each_repository(repos, "status", "--short", "--branch")
        else:
            code, output = await git(repository(arguments.get("repo"), context), "status", "--short", "--branch")
        return as_result(code, output, context, "clean repository")
