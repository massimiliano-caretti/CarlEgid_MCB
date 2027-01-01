"""The GitCommitPlanTool tool."""

from __future__ import annotations


from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import forge_config, repo_for


class GitCommitPlanTool(Tool):
    name = "git_commit_plan"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_COMMIT_PLAN

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio
        import json

        from engine.integrations.forge import verified, workflow

        repo = await asyncio.to_thread(repo_for, arguments, context)
        changes = await asyncio.to_thread(workflow.changed_files, repo)
        if not changes:
            return ToolResult("Nothing to commit: the working tree is clean.")
        stray = verified.stray_files(changes)              # proposed in no commit (named on purpose they still go in)
        changes = [c for c in changes if c.path not in stray]
        if not changes:
            return ToolResult("Nothing to commit but stray untracked files: " + ", ".join(stray[:10]))
        kind = str(arguments.get("type") or "fix").strip().lower()
        subject = str(arguments.get("subject") or "").strip()
        commits = workflow.plan_commits(changes, kind, subject, str(arguments.get("scope") or ""))
        issue = str(arguments.get("issue") or "").lstrip("#")
        if issue and commits:
            commits[0]["body"] = f"Refs #{issue}"
        hits = await asyncio.to_thread(workflow.secret_hits, repo, [c.path for c in changes if c.status != "D"])
        branch = await asyncio.to_thread(workflow.current_branch, repo)
        default = await asyncio.to_thread(workflow.default_branch, repo, str(forge_config(context).get("remote") or "origin"))
        lines = [f"Branch: {branch or '(detached HEAD)'}" + ("  - WARNING: this is the default branch; start a work "
                                                             "branch first (git_start_branch)" if branch == default else ""),
                 f"Changed files: {len(changes)} (+{sum(c.added for c in changes)} / -{sum(c.removed for c in changes)})", "",
                 f"Proposed commits ({len(commits)}):"]
        for number, commit in enumerate(commits, 1):
            lines.append(f"{number}. {commit['message']}")
            lines += [f"     {path}" for path in commit["files"]]
        if stray:
            lines += ["", "Left out (stray untracked files, add one only if the user wants it): " + ", ".join(stray[:10])]
        if hits:
            lines += ["", "BLOCKED - secret values in the added lines (fix them before committing):",
                      *[f"- {hit.text()}" for hit in hits[:8]]]
        if not subject:
            lines += ["", "Replace the generic subjects ('update ...') with what each change does."]
        lines += ["", "commits argument for git_commit_changes:", json.dumps(
            [{key: c[key] for key in ("message", "files", "body") if key in c} for c in commits], ensure_ascii=False)]
        return ToolResult("\n".join(lines))
