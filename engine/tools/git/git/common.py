"""Helpers shared by the tools."""

from __future__ import annotations

import os
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.code.execution import run_process
from engine.sandbox.git_safety import git_argv_async
from engine.core.service_views import SettingsView


GIT_TIMEOUT_S = 120


def _added_folder(text: str, context: ToolContext | None) -> Path | None:
    """An added folder of the chat (/add-dir) named by its folder name: repo="libfoo" when libfoo is open beside."""
    for root in getattr(context, "extra_roots", None) or ():
        if Path(root).name == text:
            return Path(root).resolve()
    return None


def repository(raw: str | None, context: ToolContext | None = None) -> Path:
    """
    The folder of a git call: a relative path (and ".") starts from the open project or the working folder, like
    repo_for and every other path of the tools (not from the engine's own folder, which is CarlEgid's repository);
    a name that is no folder there can be the name of an added folder of the chat.
    """
    text = os.path.expanduser(str(raw or ".").strip() or ".")
    base = context.code_root if context is not None else Path.cwd()
    path = (Path(text) if os.path.isabs(text) else base / text).resolve()
    if not path.is_dir():
        path = _added_folder(text, context) or path
    if not path.is_dir():
        raise ValueError(f"folder not found: {path}")
    return path


def open_repositories(arguments: dict, context: ToolContext) -> list[Path]:
    """
    The repositories a call without `repo` covers (an explicit "." is the project alone): every git repository of
    the open project and of the added folders when there are several, or the added folder's one when the project is
    no repository (T47); else [] (the call works on its one folder as before).
    """
    from engine.coding.workspace.repo_changes import git_root, open_repositories as repositories

    if str(arguments.get("repo") or "").strip() or not getattr(context, "extra_roots", None):
        return []
    repos = repositories(context.code_root, context.extra_roots)
    return repos if len(repos) > 1 or (repos and git_root(context.code_root) is None) else []


def repository_of_path(arguments: dict, context: ToolContext) -> Path | None:
    """The open repository (project or added folder) holding an absolute `path` given without `repo`, else None."""
    from engine.coding.workspace.repo_changes import git_root, open_repositories as repositories

    target = os.path.expanduser(str(arguments.get("path") or ""))
    if arguments.get("repo") or not os.path.isabs(target):
        return None
    root = git_root(target)
    return root if root in repositories(context.code_root, getattr(context, "extra_roots", None) or ()) else None


async def each_repository(repos: list[Path], *args: str) -> tuple[int, str]:
    """One git command run in every repository, each output under a "=== <repository> ===" heading."""
    code, parts = 0, []
    for repo in repos:
        status, output = await git(repo, *args)
        code = code or status
        parts.append(f"=== {repo} ===\n{output.strip() or '(nothing)'}")
    return code, "\n\n".join(parts)


async def git(repo: Path, *args: str, timeout: float = GIT_TIMEOUT_S) -> tuple[int, str]:
    # The repository's own config never runs programs (fsmonitor, hooks, filters, textconv...): git_safety.py
    return await run_process(await git_argv_async(repo, *args), repo, timeout, extra_env={"GIT_TERMINAL_PROMPT": "0"})


def as_result(code: int, output: str, context: ToolContext, empty: str = "(no output)") -> ToolResult:
    services: SettingsView = context.services
    text = truncate(output.strip() or empty, services.settings.agent.max_tool_output_chars)
    return ToolResult(text, ok=(code == 0))


# --------------------------------------------------------------------------- #
# Issue -> branch -> commits -> push (the local half of the PR flow; forge_tools.py has the forge half)
# --------------------------------------------------------------------------- #

FORGE_DEFAULTS = {"provider": "auto", "branch_template": "", "draft": True, "max_ci_rounds": 3,
                  "ci_wait_timeout_s": 1200, "ci_poll_initial_s": 15, "ci_poll_max_s": 60, "merge_method": "squash",
                  "verified_commits": "off", "pr_evidence": True, "ci_fix_loop": False, "ci_fix_attempts": 2}


def forge_config(context: ToolContext) -> dict:
    """integrations.forge over the defaults."""
    from engine.integrations.forge.detect import forge_settings

    return {**FORGE_DEFAULTS, **forge_settings(context.services)}


def branch_template(repo: Path, context: ToolContext) -> str:
    """The branch naming convention: `git config carlegid.branchTemplate` of the repository, then the settings."""
    from engine.integrations.forge.detect import git_config
    from engine.integrations.forge.workflow import DEFAULT_BRANCH_TEMPLATE

    return git_config(repo, "carlegid.branchTemplate") or str(forge_config(context).get("branch_template") or "") \
        or DEFAULT_BRANCH_TEMPLATE


def git_card(action: str, repo: Path, **data) -> dict:
    """File-less chat card of kind "git" (interface/js/components/git_card.js)."""
    from engine.core.ids import new_id

    return {"id": f"git-{new_id()}", "kind": "git", "name": "git", "action": action, "repo": str(repo),
            "repo_name": Path(repo).name, **data}


def repo_for(arguments: dict, context: ToolContext) -> Path:
    """Top folder of the repository of the call (relative paths start from the open project / working folder)."""
    from engine.integrations.forge.workflow import repo_root

    raw = os.path.expanduser(str(arguments.get("repo") or ".").strip() or ".")
    path = Path(raw) if os.path.isabs(raw) else context.code_root / raw
    path = path.resolve()
    if not path.is_dir():
        path = _added_folder(raw, context) or path
    if not path.is_dir():
        raise ValueError(f"folder not found: {path}")
    root = repo_root(path)
    if root is None:
        raise ValueError(f"{path} is not inside a git repository")
    return root


def outside_project(path: Path, context: ToolContext) -> bool:
    root = context.project_root
    if root is None:
        return False
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return False
    except ValueError:
        return True


async def staged_secret_refusal(repo: Path) -> str:
    """A refusal when the staged changes ADD secrets (values masked); "" when the commit may go on."""
    import asyncio

    from engine.integrations.forge.workflow import git as sync_git, secret_hits

    code, out = await asyncio.to_thread(sync_git, repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    files = [f for f in out.split("\0") if f] if code == 0 else []
    hits = await asyncio.to_thread(secret_hits, repo, files, True) if files else []
    if not hits:
        return ""
    shown = "\n".join(f"- {hit.text()}" for hit in hits[:8])
    return ("COMMIT BLOCKED: the staged changes add secret values (masked):\n" + shown +
            "\nRead them from the environment or a git-ignored file instead, then commit again. Nothing was committed.")
