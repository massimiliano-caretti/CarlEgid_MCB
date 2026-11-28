"""
The repositories a chat works in and what a turn changed in each of them (T47 multi-repo diffs).

A chat has its open project and the folders added with /add-dir (engine/coding/workspace/added_folders.py); each can
be (inside) a different git repository. The turn's delivery report (engine/agents/review/delivery.py), the review
on demand (engine/coding/strategies/review_on_demand.py) and the git tools (engine/tools/git/git/) show one section
per repository instead of mixing the files of several:

  {"root", "name", "git": bool, "project": bool, "branch", "status": {"staged", "modified", "untracked"} | None,
   "prefix", "files": [diff path], "added", "removed", "diff", "truncated"}

Diff paths are relative to the open project for the project's repository (prefix "") and relative to the repository
for the others (prefix = the repository folder + "/"): prefix + path is the path the agent understands, the one an
inline review comment names (interface/js/components/review_comments.js). Files outside every git repository are
grouped by the working folder that holds them ("git": false, no branch). With one repository nothing changes.
"""

from __future__ import annotations

import os
from pathlib import Path

MAX_REPO_DIFF_CHARS = 60_000         # one repository's diff in the card (the files list stays complete)
MAX_REPOS = 8
GIT_TIMEOUT_S = 10


# --------------------------------------------------------------------------- #
# Repositories: where they are, their branch and status
# --------------------------------------------------------------------------- #

def git_root(path: Path | str | None) -> Path | None:
    """The folder holding `.git` at or above `path` (a file or a folder); None outside every repository."""
    if not path:
        return None
    current = Path(os.path.realpath(path))
    if not current.is_dir():
        current = current.parent
    while True:
        if (current / ".git").exists():
            return current
        if current.parent == current:
            return None
        current = current.parent


def open_repositories(project_root: Path | None, extra_roots=()) -> list[Path]:
    """The git repositories of the open project and of the added folders, the project's first, without repeats."""
    repos: list[Path] = []
    for folder in (project_root, *(extra_roots or ())):
        root = git_root(folder) if folder else None
        if root is not None and root not in repos:
            repos.append(root)
    return repos[:MAX_REPOS]


def repo_state(root: Path) -> tuple[str, dict | None]:
    """(branch, {"staged", "modified", "untracked"} counts) of a repository; ("", None) when git cannot tell."""
    from engine.integrations.forge.workflow import current_branch, git

    code, out = git(root, "status", "--porcelain=v1", timeout=GIT_TIMEOUT_S)
    if code != 0:
        return "", None
    status = {"staged": 0, "modified": 0, "untracked": 0}
    for line in out.splitlines():
        if line.startswith("??"):
            status["untracked"] += 1
            continue
        if line[:1].strip():
            status["staged"] += 1
        if line[1:2].strip():
            status["modified"] += 1
    return current_branch(root) or "HEAD", status


# --------------------------------------------------------------------------- #
# The turn's changes grouped by repository
# --------------------------------------------------------------------------- #

def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def _section_of(path: Path, project_root: Path | None, roots: list[Path]) -> tuple[Path, bool]:
    """(the folder that groups the file, whether it is a git repository)."""
    root = git_root(path)
    if root is not None:
        return root, True
    holder = next((folder for folder in roots if _inside(path, folder)), None)
    return holder or path.parent, False


def repo_sections(changes: list[tuple[Path, str | None]], project_root: Path | None, extra_roots=()) -> list[dict]:
    """
    One section per repository (or working folder outside git) the turn changed, the project's first, each with the
    unified diff of the turn's changes (restore point originals -> the files now).
    """
    from engine.agents.runs.task_store import count_changes, unified_diff

    project = Path(os.path.realpath(project_root)) if project_root else None
    roots = [folder for folder in (project, *(Path(os.path.realpath(r)) for r in extra_roots or ())) if folder]
    project_repo = git_root(project) if project else None
    groups: dict[Path, dict] = {}
    for raw, original in changes:
        path = Path(os.path.realpath(raw))
        try:
            current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
        except OSError:
            current = None
        if original == current:
            continue                                              # changed and changed back
        root, is_git = _section_of(path, project, roots)
        own = project is not None and _inside(path, project) and (root == project_repo or not is_git)
        base = project if own else root
        group = groups.setdefault(root, {"root": str(root), "name": root.name, "git": is_git,
                                         "project": project is not None and (root == project_repo or root == project),
                                         "prefix": "" if own else f"{root}/", "files": [], "parts": []})
        name = os.path.relpath(path, base) if base else str(path)
        group["files"].append(name)
        group["parts"].append(unified_diff(name, original, current))
    sections = sorted(groups.values(), key=lambda g: (not g["project"], g["root"]))[:MAX_REPOS]
    for section in sections:
        diff = "\n".join(part for part in section.pop("parts") if part)
        section["added"], section["removed"] = count_changes(diff)
        section["truncated"] = len(diff) > MAX_REPO_DIFF_CHARS
        section["diff"] = diff[:MAX_REPO_DIFF_CHARS]
        section["branch"], section["status"] = repo_state(Path(section["root"])) if section["git"] else ("", None)
    return sections
