"""The GitCommitTool tool."""

from __future__ import annotations

import asyncio
import re

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import git_committed
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import as_result, forge_config, git, repository, staged_secret_refusal

COMMITTED = re.compile(r"^\[[^\]\n]*?\s([0-9a-f]{7,40})\]", re.MULTILINE)     # "[main 1a2b3c4] message"


class GitCommitTool(Tool):
    name = "git_commit"
    path_scope = "file_write"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_COMMIT

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("add_all"):
            return msg("Commit in the repository {repo} (with git add -A):\n\n{message}",
                       repo=arguments.get("repo") or ".", message=arguments.get("message"))
        return msg("Commit in the repository {repo}:\n\n{message}", repo=arguments.get("repo") or ".",
                   message=arguments.get("message"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repo = repository(arguments.get("repo"), context)
        message = str(arguments.get("message", "")).strip()
        if not message:
            return ToolResult.failure("empty commit message")
        from engine.integrations.forge import verified, workflow

        top = await asyncio.to_thread(workflow.repo_root, repo) or repo       # git names files from the top folder
        left_out: list[str] = []
        if arguments.get("add_all"):
            # stray untracked files (logs, caches, backups) are never swept in by add_all
            left_out = verified.stray_files(await asyncio.to_thread(workflow.changed_files, top))
            code, output = await git(repo, "add", "-A", "--", ":/", *[f":(top,exclude,literal){f}" for f in left_out])
            if code != 0:
                return as_result(code, output, context)
        refusal, note = await staged_secret_refusal(top), ""
        if not refusal:
            code, staged = await git(repo, "diff", "--cached", "--name-only", "-z")
            refusal, note = await asyncio.to_thread(
                verified.commit_check, context, top, [f for f in staged.split("\0") if f] if code == 0 else [],
                str(forge_config(context).get("verified_commits") or "off"))
        if refusal:
            return ToolResult.failure(refusal)
        code, output = await git(repo, "commit", "-m", message)
        extra = ([note] if note else []) + ([f"Left out (stray files): {', '.join(left_out[:10])}"] if left_out else [])
        result = as_result(code, "\n".join([output.strip(), *extra]) if code == 0 else output, context)
        if code == 0 and (made := COMMITTED.search(output)):
            result.receipts = [git_committed(repo, made.group(1))]     # HEAD is the commit it names (SG-2)
        return result
