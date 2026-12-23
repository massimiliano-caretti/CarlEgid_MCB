"""
The fixed base of a project (PC-8 A2): every worker of a project, and the checks of its integrated patch, start from
the SAME effective snapshot, whatever happens to the folder meanwhile (a branch switch, a commit, an edit, a restart).

  pin(folder, project_id)   at the project's start, in a git repository: HEAD plus the local changes git sees
                            (modified, deleted, untracked and not ignored, by the rules a worker's copy used:
                            worktrees._overlay_uncommitted) written as ONE commit object through a temporary index
                            file. The folder's files, its index, its branches and its stash are never touched; the
                            ref refs/carlegid/projects/<id> keeps the commit alive (git gc never drops it).
                            {"kind": "git", "commit", "head", "local": [paths included], "skipped": [paths left out:
                            larger than a copy takes, or cache folders], "at"}
                            Not a git repository (or no commit yet, or git failed): {"kind": "folder", "tree":
                            "files:<hash>", "note"}: each worker copies the folder as it finds it, and a folder
                            different from the one at the start is a base change in the log (ensure)
  start(project)            the keywords WorktreeManager.create gets: {"start": commit} = a git worktree at exactly
                            that commit, nothing overlaid from the folder
  ensure(store, project)    before a worker or the checks start: the commit is still there (else pinned again from
                            the folder now, logged as a base change, with why); a folder base whose tree changed is
                            logged once per new tree
  release(folder, id)       the ref removed (the project is deleted)
  describe(base)            one line: "commit 1a2b3c4 + 2 local changes (a.py, notes.txt)"
  unchanged(project)        read only: "" when the folder and the base are still as recorded, else why not

Where it is kept: project.integration["base"] (the project's JSON column: no new table or column, so a previous
version reads the project as before and ignores the key). A project made before this has no base: its workers start
as they always did (HEAD plus the folder's local changes when each one starts). agent.project_fixed_base: false = no
pin for new projects (as before).
"""

from __future__ import annotations

import logging
import os
import subprocess
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.projects.model import Project
from engine.core.ids import utc_now_iso
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.agents.projects.store import ProjectStore

logger = logging.getLogger(__name__)

GIT, FOLDER = "git", "folder"
REF_PREFIX = "refs/carlegid/projects/"
GIT_TIMEOUT_S = 60
MAX_SHOWN = 40
IDENTITY = {"GIT_AUTHOR_NAME": "CarlEgid", "GIT_AUTHOR_EMAIL": "carlegid@localhost",
            "GIT_COMMITTER_NAME": "CarlEgid", "GIT_COMMITTER_EMAIL": "carlegid@localhost"}


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "project_fixed_base", True))


class _Git:
    """git in the folder with the repository's own programs turned off (engine/sandbox/git_safety.py)."""

    def __init__(self, folder: Path):
        from engine.sandbox.git_safety import safe_git_args

        self.folder = folder
        self.prefix = ["git", *safe_git_args(folder), "-C", str(folder)]

    def __call__(self, *args: str, env: dict | None = None, stdin: bytes | None = None) -> tuple[int, bytes]:
        from engine.sandbox.git_safety import with_diff_flags

        try:
            done = subprocess.run([*self.prefix, *with_diff_flags(args)], input=stdin, capture_output=True,
                                  timeout=GIT_TIMEOUT_S, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
                                                              **(env or {})})
        except (OSError, subprocess.SubprocessError) as exc:
            return -1, str(exc).encode()
        return done.returncode, done.stdout if done.returncode == 0 else done.stderr

    def text(self, *args: str) -> str:
        code, out = self(*args)
        return out.decode("utf-8", "replace").strip() if code == 0 else ""


def _names(raw: bytes) -> list[str]:
    return sorted({name for name in raw.decode("utf-8", "surrogateescape").split("\0") if name.strip()})


def _local(git: _Git) -> tuple[list[str], list[str]] | None:
    """(the local changes a worker's copy takes, the ones it leaves out), None when git cannot list them."""
    from engine.coding.workspace.worktrees import MAX_COPY_FILE_BYTES, _excluded

    code, changed = git("diff", "--name-only", "-z", "HEAD")
    code2, untracked = git("ls-files", "--others", "--exclude-standard", "-z")
    if code or code2:
        return None
    included, skipped = [], []
    for name in foreign_dirs.outside_foreign(git.folder, _names(changed + b"\0" + untracked)):   # no foreign folder
        relative = Path(name)
        path = git.folder / relative
        if relative.is_absolute() or ".." in relative.parts or _excluded(relative) or path.is_symlink() \
                or (path.is_file() and path.stat().st_size > MAX_COPY_FILE_BYTES):
            skipped.append(name)
        else:
            included.append(name)
    return included, skipped


def _tree_id(folder: Path) -> str:
    from engine.coding.verification.proof import tree_id

    try:
        return tree_id(folder)
    except Exception as exc:                    # an unreadable folder: no identity, nothing compared
        logger.debug("Tree of %s not read: %s", folder, exc)
        return ""


def _folder_base(folder: Path, note: str) -> dict:
    return {"kind": FOLDER, "tree": _tree_id(folder), "note": note, "at": utc_now_iso()}


def pin(folder: str, project_id: str) -> dict:
    """The project's base now (see the module docstring); {} without a folder."""
    if not folder:
        return {}
    root = Path(folder)
    if not (root / ".git").exists():
        return _folder_base(root, "not a git repository: each worker copies the folder as it finds it")
    git = _Git(root)
    head = git.text("rev-parse", "--verify", "HEAD^{commit}")
    local = _local(git) if head else None
    if not head or local is None:
        return _folder_base(root, "git could not give a commit and the local changes: each worker copies the folder "
                                  "as it finds it")
    included, skipped = local
    commit = head
    if included:
        commit = _snapshot(git, head, included, project_id)
        if not commit:
            return _folder_base(root, "git could not record the local changes: each worker copies the folder as it "
                                      "finds it")
    code, out = git("update-ref", "-m", "CarlEgid project base", REF_PREFIX + project_id, commit)
    if code:
        logger.warning("Project %s: its base ref was not written: %s", project_id, out[:200])
    return {"kind": GIT, "commit": commit, "head": head, "local": included[:MAX_SHOWN], "local_count": len(included),
            "skipped": skipped[:MAX_SHOWN], "at": utc_now_iso()}


def _snapshot(git: _Git, head: str, names: list[str], project_id: str) -> str:
    """HEAD + these files as the folder has them, as one commit object (a temporary index; "" when git fails)."""
    git_dir = git.text("rev-parse", "--absolute-git-dir")
    if not git_dir:
        return ""
    index = Path(git_dir) / f"carlegid-base-{uuid.uuid4().hex[:12]}.index"
    env = {"GIT_INDEX_FILE": str(index), **IDENTITY}
    try:
        if git("read-tree", head, env=env)[0]:
            return ""
        listed = "\0".join(names).encode("utf-8", "surrogateescape") + b"\0"
        if git("update-index", "--add", "--remove", "-z", "--stdin", env=env, stdin=listed)[0]:
            return ""
        code, tree = git("write-tree", env=env)
        if code:
            return ""
        code, commit = git("commit-tree", tree.decode().strip(), "-p", head, "-m",
                           f"CarlEgid project {project_id}: the base its workers start from", env=env)
        return commit.decode().strip() if code == 0 else ""
    finally:
        index.unlink(missing_ok=True)


def start(project: Project) -> dict:
    """WorktreeManager.create's keywords for a worker or the checks of this project ({} = as before)."""
    base = project.integration.get("base") or {}
    return {"start": str(base["commit"])} if base.get("kind") == GIT and base.get("commit") else {}


def commit_of(project: Project) -> str:
    return start(project).get("start", "")


def local_of(project: Project) -> list[str]:
    """The uncommitted files of the folder the fixed base includes (shown in the brief and on the board)."""
    return [str(name) for name in (project.integration.get("base") or {}).get("local") or []] if commit_of(project) \
        else []


def _present(folder: str, commit: str) -> bool:
    return bool(folder) and _Git(Path(folder))("cat-file", "-e", f"{commit}^{{commit}}")[0] == 0


def probe(project: Project) -> tuple[dict, str] | None:
    """(the new base, why) when the project's base changed, else None. Only git and the folder (run it off the
    event loop); nothing is saved."""
    base = dict(project.integration.get("base") or {})
    if not base or not project.folder:
        return None
    if base.get("kind") == GIT:
        if _present(project.folder, str(base.get("commit") or "")):
            return None
        return pin(project.folder, project.id), (f"the recorded base {str(base.get('commit'))[:10]} is no longer in "
                                                 "the repository (removed or collected)")
    tree = _tree_id(Path(project.folder))
    if tree and base.get("tree") and tree != base.get("tree"):
        return {**base, "tree": tree, "at": utc_now_iso()}, ("the folder (not a git repository) changed since the "
                                                            "project's base was recorded")
    return None


def unchanged(project: Project) -> str:
    """Read only (a long run's re-check after a restart, long_run_resume.py): "" when the project's folder and its
    fixed base are still as recorded, else why not. Nothing is pinned, saved or written."""
    if not project.folder:
        return ""
    if not Path(project.folder).is_dir():
        return f"its folder {project.folder} no longer exists"
    base = dict(project.integration.get("base") or {})
    if base.get("kind") == GIT and not _present(project.folder, str(base.get("commit") or "")):
        return f"its fixed base {str(base.get('commit'))[:10]} is no longer in the repository"
    if base.get("kind") == FOLDER and base.get("tree") and _tree_id(Path(project.folder)) != base.get("tree"):
        return "its folder (not a git repository) changed since its base was recorded"
    return ""


def settle(store: "ProjectStore", project: Project, found: tuple[dict, str] | None, task_id: str = "") -> dict:
    """probe's answer kept: a changed base saved with its history and logged. The base now."""
    if found is not None:
        _changed(store, project, found[0], task_id, found[1])
    return dict(project.integration.get("base") or {})


def ensure(store: "ProjectStore", project: Project, task_id: str = "") -> dict:
    """The base is still the one the project started from; a change is pinned and logged (see the docstring)."""
    return settle(store, project, probe(project), task_id)


async def ensure_async(store: "ProjectStore", project: Project, task_id: str = "") -> dict:
    """ensure with git and the folder read off the event loop (the database written on it)."""
    import asyncio

    return settle(store, project, await asyncio.to_thread(probe, project), task_id)


def _changed(store: "ProjectStore", project: Project, fresh: dict, task_id: str, why: str) -> None:
    history = list((project.integration.get("base") or {}).get("history") or [])[-8:]
    old = project.integration.get("base") or {}
    history.append({"at": utc_now_iso(), "from": describe(old), "why": why})
    project.integration = {**project.integration, "base": {**fresh, "history": history}}
    store.save_project(project)
    store.log(project.id, "coordinator", "base", f"base changed: {describe(fresh)}"
              + (f" (from {task_id} on)" if task_id else ""), why=why, task_id=task_id)


def record(store: "ProjectStore", project: Project, text: str, why: str = "", task_id: str = "",
           who: str = "you") -> None:
    """A change of where a task starts (a rebase on another task's changes) in the log, with the base it is on."""
    store.log(project.id, who, "base", f"{text} (base {describe(project.integration.get('base') or {})})", why=why,
              task_id=task_id)


def describe(base: dict) -> str:
    if not base:
        return "the folder as each worker finds it"
    if base.get("kind") == GIT:
        count = int(base.get("local_count") or len(base.get("local") or []))
        shown = ", ".join((base.get("local") or [])[:4]) + (", ..." if count > 4 else "")
        return f"commit {str(base.get('commit'))[:10]}" + (f" + {count} local change(s) ({shown})" if count else
                                                           " (no local changes)")
    return "the folder as each worker finds it (not pinned: " + str(base.get("note") or "no commit") + ")"


def release(folder: str, project_id: str) -> None:
    """The project's base ref removed (its project is deleted); nothing else of the repository changes."""
    if folder and (Path(folder) / ".git").exists() and project_id:
        _Git(Path(folder))("update-ref", "-d", REF_PREFIX + project_id)


__all__ = ["FOLDER", "GIT", "REF_PREFIX", "commit_of", "describe", "enabled", "ensure", "ensure_async", "local_of",
           "pin", "probe", "record", "release", "settle", "start"]
