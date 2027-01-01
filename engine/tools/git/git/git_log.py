"""The GitLogTool tool."""

from __future__ import annotations


from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import as_result, git, repository


class GitLogTool(Tool):
    name = "git_log"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_LOG

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repo = repository(arguments.get("repo"), context)
        try:
            count = max(1, min(int(arguments.get("count") or 15), 100))
        except (TypeError, ValueError):
            count = 15
        code, log = await git(repo, "log", f"-{count}", "--date=short", "--pretty=format:%h %ad %an  %s")
        _, branches = await git(repo, "branch", "--all")
        return as_result(code, f"{log}\n\nBranches:\n{branches}", context)
