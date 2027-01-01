"""The GitCommitChangesTool tool."""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import (as_result, forge_config, git, git_card, outside_project, repo_for,
                                         staged_secret_refusal)


MAX_COMMITS = 8


class GitCommitChangesTool(Tool):
    name = "git_commit_changes"
    path_scope = "file_write"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_COMMIT_CHANGES

    def permission_summary(self, arguments: dict) -> str:
        plan = []
        for number, commit in enumerate(arguments.get("commits") or [], 1):
            if isinstance(commit, dict):
                files = commit.get("files") or []
                plan.append(f"{number}. {commit.get('message', '')}\n   " + ", ".join(str(f) for f in files[:15])
                            + (f" (+{len(files) - 15})" if len(files) > 15 else ""))
        return msg("Create these commits in {repo}:\n\n{plan}", repo=arguments.get("repo") or ".", plan="\n".join(plan))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.integrations.forge import verified, workflow

        repo = await asyncio.to_thread(repo_for, arguments, context)
        commits = [c for c in arguments.get("commits") or [] if isinstance(c, dict)]
        if not commits:
            return ToolResult.failure("no commits given: use git_commit_plan first")
        if len(commits) > MAX_COMMITS:
            return ToolResult.failure(f"at most {MAX_COMMITS} commits per call")
        changed = {c.path: c for c in await asyncio.to_thread(workflow.changed_files, repo)}
        problems, seen = [], set()
        planned: list[list[str]] = []              # per commit, the repository-relative files that will be staged
        for number, commit in enumerate(commits, 1):
            message = str(commit.get("message") or "").strip()
            if not workflow.is_conventional(message):
                problems.append(f"commit {number}: '{message[:80]}' is not a conventional message 'type(scope): subject' "
                                f"(types: {', '.join(workflow.COMMIT_TYPES)})")
            files = [str(f).strip() for f in commit.get("files") or [] if str(f).strip()]
            if not files:
                problems.append(f"commit {number}: no files")
            planned.append([])
            for name in files:
                target = (repo / name).resolve() if not os.path.isabs(name) else Path(name).resolve()
                try:
                    relative = target.relative_to(repo).as_posix()
                except ValueError:
                    problems.append(f"{name}: outside the repository")
                    continue
                if outside_project(target, context):
                    problems.append(f"{name}: outside the open project")
                elif relative in seen:
                    problems.append(f"{name}: in more than one commit")
                elif relative not in changed:
                    problems.append(f"{name}: " + ("ignored by git (never committed)" if await asyncio.to_thread(
                        workflow.is_ignored, repo, relative) else "has no changes to commit"))
                seen.add(relative)
                planned[-1].append(relative)
        code, staged = await git(repo, "diff", "--cached", "--name-only", "-z")   # -z: names never quoted
        extra = [f for f in staged.split("\0") if f.strip() and f not in seen] if code == 0 else []
        if extra:
            problems.append("already staged but not in the plan (the user staged them?): " + ", ".join(extra[:10]))
        if problems:
            return ToolResult.failure("nothing was committed:\n- " + "\n- ".join(problems[:20]))
        refusal, note = await asyncio.to_thread(verified.commit_check, context, repo, sorted(seen),
                                                str(forge_config(context).get("verified_commits") or "off"))
        if refusal:
            return ToolResult.failure(refusal)
        results = []
        for commit, files in zip(commits, planned):
            # exactly the checked files (an empty name would have become "." = every change of the repository)
            code, output = await git(repo, "add", "-A", "--", *files)
            if code != 0:
                return as_result(code, self._done(results) + output, context)
            refusal = await staged_secret_refusal(repo)
            if refusal:
                await git(repo, "reset", "-q", "--", *files)
                return ToolResult.failure(self._done(results) + refusal)
            args = ["commit", "-m", str(commit["message"]).strip()]
            if str(commit.get("body") or "").strip():
                args += ["-m", str(commit["body"]).strip()]
            code, output = await git(repo, *args)
            if code != 0:
                await git(repo, "reset", "-q", "--", *files)
                return as_result(code, self._done(results) + output, context)
            _, sha = await git(repo, "rev-parse", "--short", "HEAD")
            results.append({"sha": sha.strip(), "message": str(commit["message"]).strip(), "files": files})
        branch = await asyncio.to_thread(workflow.current_branch, repo)
        text = self._done(results) + (note + "\n" if note else "") + \
            f"On branch {branch}. Next: git_push (asks the user), then forge_pr."
        return ToolResult(text, cards=[git_card("commit", repo, branch=branch, commits=results)])

    @staticmethod
    def _done(results: list[dict]) -> str:
        if not results:
            return ""
        return "Committed:\n" + "\n".join(f"- {r['sha']} {r['message']} ({len(r['files'])} files)" for r in results) + "\n"
