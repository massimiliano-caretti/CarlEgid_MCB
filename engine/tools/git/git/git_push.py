"""The GitPushTool tool."""

from __future__ import annotations

import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import git_pushed
from engine.tools.git import git_schemas as schemas
from engine.sandbox.git_safety import git_argv_async

from engine.tools.git.git.common import as_result, forge_config, git, git_card, repo_for
from engine.tools.git.git import common as _common_module   # patched names: read at call time


def branch_secret_hits(repo: Path, base: str, branch: str) -> list:
    """Secrets ADDED by the commits base..branch (workflow.range_secret_hits for a branch that is not checked out)."""
    from engine.coding.verification.security_gate import scan_secrets
    from engine.integrations.forge import workflow

    code, out = workflow.git(repo, "diff", "--no-color", "--no-ext-diff", "-U0", f"{base}..refs/heads/{branch}")
    if code != 0:
        return []
    hits, current, buffer = [], "", []
    for line in [*out.splitlines(), "+++ "]:                    # the sentinel flushes the last file
        if line.startswith("+++ "):
            if current and buffer:
                hits.extend(scan_secrets("\n".join(buffer), current))
            current, buffer = (line[6:] if line.startswith("+++ b/") else ""), []
        elif line.startswith("+"):
            buffer.append(line[1:])
    return hits


def head_branch(folder: Path) -> str:
    """
    The branch checked out in the repository holding `folder`, from its HEAD file ("" when detached or unreadable).
    A linked worktree's .git is a file naming its git folder.
    """
    for candidate in (folder, *folder.parents):
        marker = candidate / ".git"
        try:
            if marker.is_file():
                line = marker.read_text(encoding="utf-8").strip()
                if not line.startswith("gitdir:"):
                    return ""
                marker = (candidate / line[len("gitdir:"):].strip()).resolve()
            elif not marker.is_dir():
                continue
            head = (marker / "HEAD").read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        return head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else ""
    return ""


PUSH_TIMEOUT_S = 300


class GitPushTool(Tool):
    name = "git_push"
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    outward = True            # always asks (permission_manager always_ask): full access / "always allow" do not apply
    description, input_schema, annotations = schemas.GIT_PUSH

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("allow_default_branch"):
            return msg("PUSH the DEFAULT branch {branch} to the remote {remote} (visible to everyone with access)",
                       branch=arguments.get("branch") or "(current)", remote=arguments.get("remote") or "origin")
        return msg("Push the branch {branch} to the remote {remote} (visible to everyone with access to the repository)",
                   branch=arguments.get("branch") or "(current)", remote=arguments.get("remote") or "origin")

    def idempotency_arguments(self, arguments: dict, context: ToolContext) -> dict:
        """
        The push the run makes whatever the spelling (task_store action_key): its remote and branch named. The current
        branch is read from the HEAD file (no git process: the key is taken for every push, in the event loop).
        """
        branch = str(arguments.get("branch") or "").strip()
        if not branch:
            folders = self.target_paths(arguments, context)
            branch = head_branch(folders[0]) if folders else ""
        return {**arguments, "remote": str(arguments.get("remote") or "origin").strip(), "branch": branch,
                "allow_default_branch": bool(arguments.get("allow_default_branch"))}

    def call_impact(self, arguments: dict, context: ToolContext):
        """What the permission dialog shows (impact.py): a git remote operation."""
        from engine.security.permissions.impact import Impact, _git_remote_host

        try:
            repo = repo_for(arguments, context)
        except ValueError:
            return None
        remote = str(arguments.get("remote") or "origin")
        host = _git_remote_host(repo, remote)
        return Impact(cwd=repo, git_remote=[f"push {remote}" + (f" ({host})" if host else "")], rule_writes=[repo])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.integrations.forge import workflow
        from engine.integrations.forge.ci import CI_ROUNDS

        if context.restricted or not context.computer_access:
            return ToolResult.failure("pushing needs the owner's access to this computer")
        repo = await asyncio.to_thread(repo_for, arguments, context)
        remote = str(arguments.get("remote") or "origin").strip()
        if not re.match(r"^[\w.-]{1,60}$", remote) or remote.startswith("-"):
            return ToolResult.failure("invalid remote name")
        code, url = await git(repo, "remote", "get-url", remote)
        if code != 0 or not url.strip():
            return ToolResult.failure(f"the repository has no remote '{remote}'")
        current = await asyncio.to_thread(workflow.current_branch, repo)
        branch = str(arguments.get("branch") or current).strip()
        if not branch:
            return ToolResult.failure("detached HEAD: switch to a branch first")
        if not workflow.valid_branch(branch) or not await asyncio.to_thread(workflow.ref_exists, repo, f"refs/heads/{branch}"):
            return ToolResult.failure(f"no local branch '{branch}'")
        default = await asyncio.to_thread(workflow.default_branch, repo, remote)
        if branch == default and not arguments.get("allow_default_branch"):
            return ToolResult.failure(f"'{branch}' is the default branch: CarlEgid pushes only work branches. Start one with "
                                      "git_start_branch (or the user pushes it themselves).")
        config = forge_config(context)
        from engine.integrations.forge.ci_compare import round_limit
        limit = round_limit(config)                 # max_ci_rounds, lowered by ci_fix_attempts when ci_fix_loop is on
        rounds = CI_ROUNDS.rounds(CI_ROUNDS.key(context.conversation_id, repo, branch))
        if rounds >= limit:
            return ToolResult.failure(f"CI failed {rounds} times on this branch (limit {limit}): no more fix-and-push "
                                      "rounds. Report the remaining failures to the user and let them decide.")
        base = f"{remote}/{branch}" if await asyncio.to_thread(workflow.ref_exists, repo, f"refs/remotes/{remote}/{branch}") else ""
        if not base:
            for candidate in (f"{remote}/{default}", default):
                if await asyncio.to_thread(workflow.ref_exists, repo, candidate):
                    code, out = await git(repo, "merge-base", candidate, branch)
                    base = out.strip() if code == 0 else ""
                    break
        if base:
            # The commits of the PUSHED branch (not necessarily the checked-out one) are scanned
            hits = await asyncio.to_thread(workflow.range_secret_hits, repo, base) if branch == current else \
                await asyncio.to_thread(branch_secret_hits, repo, base, branch)
            if hits:
                shown = "\n".join(f"- {hit.text()}" for hit in hits[:8])
                return ToolResult.failure("PUSH BLOCKED: the commits to push add secret values (masked):\n" + shown +
                                          "\nRemove them from the history before pushing (ask the user).")
            _, ahead = await git(repo, "rev-list", "--count", f"{base}..{branch}")
        else:
            ahead = ""
        await context.status(msg("Pushing {branch} to {remote}", branch=branch, remote=remote))
        code, output = await _common_module.run_process(await git_argv_async(repo, "push", "--porcelain", "-u", remote,
                                                              f"refs/heads/{branch}:refs/heads/{branch}"), repo, PUSH_TIMEOUT_S,
                                         extra_env={"GIT_TERMINAL_PROMPT": "0"})
        if code != 0:
            return as_result(code, output, context)
        count = ahead.strip() if ahead.strip().isdigit() else "?"
        card = git_card("push", repo, branch=branch, remote=remote, commits_pushed=count)
        code, sha = await git(repo, "rev-parse", f"refs/heads/{branch}")    # the remote must point at it (SG-2)
        return ToolResult(f"Pushed {branch} to {remote} ({count} new commit(s)).\n{output.strip()[-600:]}\n"
                          "Next: forge_pr action=create (draft) if there is no PR yet, or forge_ci action=wait.", cards=[card],
                          receipts=[git_pushed(repo, remote, branch, sha.strip())] if code == 0 and sha.strip() else None)
