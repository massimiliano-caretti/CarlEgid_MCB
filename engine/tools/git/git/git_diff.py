"""The GitDiffTool tool."""

from __future__ import annotations


import os

from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import (as_result, each_repository, git, open_repositories, repository,
                                         repository_of_path)


class GitDiffTool(Tool):
    name = "git_diff"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_DIFF

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        args = ["diff", "--stat", "--patch"] + (["--cached"] if arguments.get("staged") else [])
        target = os.path.expanduser(str(arguments.get("path") or ""))
        if target:
            args += ["--", target]
        repos = [] if target else open_repositories(arguments, context)      # several repositories open: all of them
        if repos:
            code, output = await each_repository(repos, *args)
        else:
            # An absolute path inside another open repository (an added folder) picks that repository
            repo = repository_of_path(arguments, context) or repository(arguments.get("repo"), context)
            code, output = await git(repo, *args)
        return as_result(code, output, context, "no differences")
