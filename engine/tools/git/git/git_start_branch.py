"""The GitStartBranchTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.git import git_schemas as schemas

from engine.tools.git.git.common import as_result, branch_template, forge_config, git, git_card, repo_for


def related_files(context: ToolContext, repo: Path) -> set[str]:
    """Files CarlEgid changed in this chat (its restore points), relative to the repository."""
    related: set[str] = set()
    store = getattr(context.services, "checkpoints", None)
    try:
        points = store.list(context.conversation_id) if store is not None else []
    except Exception:
        points = []
    for point in points:
        for name in point.get("files") or []:
            try:
                related.add(Path(name).resolve().relative_to(repo).as_posix())
            except (ValueError, OSError):
                continue
    return related


class GitStartBranchTool(Tool):
    name = "git_start_branch"
    path_scope = "file_write"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description, input_schema, annotations = schemas.GIT_START_BRANCH

    def permission_summary(self, arguments: dict) -> str:
        task = arguments.get("name") or (f"#{arguments['issue']} " if arguments.get("issue") else "") + str(arguments.get("title") or "")
        if arguments.get("stash"):
            return msg("Create a working branch for: {task}\n\nUnrelated uncommitted changes will be STASHED (git stash "
                       "push), not lost: git stash pop brings them back.", task=task)
        return msg("Create a working branch for: {task}", task=task)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.integrations.forge import workflow

        repo = await asyncio.to_thread(repo_for, arguments, context)
        explicit = str(arguments.get("name") or "").strip()
        kind = str(arguments.get("type") or "").strip().lower() or ("fix" if arguments.get("issue") else "feat")
        name = explicit or workflow.branch_name(await asyncio.to_thread(branch_template, repo, context), kind, arguments.get("issue"),
                                                str(arguments.get("title") or ""))
        if not workflow.valid_branch(name):
            return ToolResult.failure(f"invalid branch name '{name}'")
        if await asyncio.to_thread(workflow.ref_exists, repo, f"refs/heads/{name}"):
            return ToolResult.failure(f"the branch '{name}' already exists: switch to it with git_branch (create=false) "
                                      "or choose another name")
        changes = await asyncio.to_thread(workflow.changed_files, repo)
        related = related_files(context, repo)
        unrelated = [c for c in changes if c.path not in related]
        stashed = []
        if unrelated:
            listing = "\n".join(f"  {c.status} {c.path}" for c in unrelated[:40])
            if not arguments.get("stash"):
                return ToolResult(
                    "REFUSED: the working tree has uncommitted changes that CarlEgid did not make in this chat:\n"
                    f"{listing}\nThey would be carried onto the new branch. Show them to the user and ask: commit them "
                    "first, or stash them (call again with stash=true ONLY if the user explicitly agrees). Nothing was "
                    "changed.", ok=False)
            code, output = await git(repo, "stash", "push", "--include-untracked", "-m", f"carlegid: before {name}", "--",
                                     *[c.path for c in unrelated])
            if code != 0:
                return as_result(code, output, context)
            stashed = [c.path for c in unrelated]
        remote = str(forge_config(context).get("remote") or "origin")
        base = str(arguments.get("base") or "").strip() or await asyncio.to_thread(workflow.default_branch, repo, remote)
        start = base
        local, tracked = f"refs/heads/{base}", f"refs/remotes/{remote}/{base}"
        has_local = await asyncio.to_thread(workflow.ref_exists, repo, local)
        has_remote = await asyncio.to_thread(workflow.ref_exists, repo, tracked)
        if has_remote and (not has_local or (await git(repo, "merge-base", "--is-ancestor", local, tracked))[0] == 0):
            start = f"{remote}/{base}"                 # the remote copy is newer (or the only one)
        elif not has_local and not await asyncio.to_thread(workflow.ref_exists, repo, base):
            return ToolResult.failure(f"base branch '{base}' not found")
        code, output = await git(repo, "switch", "--no-track", "-c", name, start)
        if code != 0:
            return as_result(code, output + ("\nThe stashed changes are in `git stash list`." if stashed else ""), context)
        lines = [f"Created and switched to the branch '{name}' (from {start}).",
                 "The base was not fetched: it is the local copy of the remote." if start.startswith(f"{remote}/") else ""]
        carried = [c.path for c in changes if c.path in related]
        if carried:
            lines.append("Changes CarlEgid made in this chat came along: " + ", ".join(carried[:12]))
        if stashed:
            lines.append(f"Stashed {len(stashed)} unrelated change(s) (git stash list / git stash pop): " + ", ".join(stashed[:12]))
        lines.append("Next: make the change, run the tests, then git_commit_plan -> git_commit_changes.")
        card = git_card("branch", repo, branch=name, base=start, issue=str(arguments.get("issue") or ""), stashed=stashed[:20])
        return ToolResult("\n".join(line for line in lines if line), cards=[card])
