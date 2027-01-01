"""
Data model of the destructive command guard (security/destructive_guard.py).

The preview limits, severities and section titles (msg templates translated by the interface), the
evaluation environment (GuardEnv: the folders a command is resolved against), the Finding of one
candidate and the Assessment of a whole action (its preview for the confirmation dialog), plus the small
file-system and git helpers the evaluators share (git runs with git_safety.git_argv: the repository's
own configuration never runs programs).
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from engine.core.i18n import localization_fields, mark, msg

PREVIEW_PATHS = 8                   # paths listed in the preview
WALK_LIMIT = 200_000                # entries counted at most when measuring a delete
WALK_SECONDS = 3.0
GIT_TIMEOUT_S = 10
SEVERITY_FULL, SEVERITY_LIGHT = "full", "light"

# Titles of the preview sections (msg templates: the interface translates them)
T_DELETE = mark("Files and folders that would be deleted: {count} ({size})")
T_DELETE_LIGHT = mark("Will delete {count} files in {folder} ({size})")
T_DELETE_UNKNOWN = mark("Delete of paths that cannot be known in advance: {command}")
T_UNCOMMITTED = mark("Uncommitted changes that would be lost: {count} files")
T_COMMITS_RESET = mark("Commits that would no longer be on the branch: {count}")
T_PUSH = mark("Remote commits that the force push would overwrite: {count}")
T_PUSH_UNKNOWN = mark("Force push to {remote}: the remote commits it would overwrite are not known (not fetched)")
T_BRANCH = mark("Unmerged commits of the branch {branch} that would be lost: {count}")
T_CLEAN = mark("Untracked files that git clean would delete: {count}")
T_STASH = mark("Stashed changes that would be dropped: {count}")
T_SQL = mark("Database statements that cannot be undone: {count}")
T_UNINSTALL = mark("Packages that would be uninstalled: {packages}")
T_KILL = mark("Processes not started by CarlEgid that would be stopped: {count}")
T_TRUNCATE = mark("Existing file that would be emptied or overwritten: {path} ({size})")
T_DISK = mark("Disk or file-system operation: {command}")
T_CHMOD = mark("Recursive permission or owner change outside the project: {count} paths")
T_POWER = mark("System action with a wide impact: {command}")
T_GENERIC = mark("Action that cannot be undone: {command}")
T_DYNAMIC = mark("Command whose program is known only when it runs: {command}")
T_INLINE = mark("Inline {language} code that can run programs or change files: {command}")
T_WRITE_UNKNOWN = mark("Write to a file that cannot be known in advance: {command}")
T_WRITE_OUTSIDE = mark("Write through a variable to a file outside the project: {path}")
T_MOVE_AWAY = mark("Your files that would be moved into a temporary or CarlEgid folder (lost later): {count}")
T_UNPROTECTED = mark("Deletions in these folders could not be protected ({reason}): {folders}")
T_TOOL_DELETE = mark("{tool} would delete, move or overwrite: {targets}")
WARNING_FULL = mark("⚠ Destructive action: it cannot be undone and it is never approved automatically. "
                    "Check what would be lost before confirming.")
WARNING_LIGHT = mark("This deletes build or temporary files: confirm that it is what you want.")


# ---------------------------------------------------------------------------
# Evaluation against the real files: preview of what would be lost
# ---------------------------------------------------------------------------

# $NAME and ${NAME} (not $1, $@, ${X:-y}...: those stay unknown)
VARIABLE_REFERENCE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def expand_variables(raw: str, variables: Mapping[str, str | None]) -> str | None:
    """
    `raw` with a leading ~ and the $NAME / ${NAME} references replaced; None when anything stays unknown: a variable
    that is not set (or maps to None: rebound in the command line), positional and special parameters, ${X:-y}
    forms, command substitutions.
    """
    if "$(...)" in raw:
        return None
    text = os.path.expanduser(raw)
    unknown = False

    def replace(match: re.Match) -> str:
        nonlocal unknown
        value = variables.get(match.group(1) or match.group(2))
        if value is None:
            unknown = True
            return ""
        return value

    text = VARIABLE_REFERENCE.sub(replace, text)
    return None if unknown or "$" in text else text


@dataclass
class GuardEnv:
    cwd: Path
    workspace: Path | None = None
    project_root: Path | None = None
    conversation_id: str = ""
    services: Any = None
    # Variables the commands see that the engine's own environment does not hold (CARLEGID_SCRATCH), or holds with
    # another value (None = unknown, e.g. PWD/OLDPWD: the folder of the command, not the engine's)
    variables: dict[str, str | None] = field(default_factory=dict)
    # safety.deletion_guard: every delete of a USER file asks (security/user_files.py decides what is CarlEgid's own);
    # off = the earlier rules (free deletes in the project, the working folder and the temp folder)
    deletion_guard: bool = True

    def owned(self, path: Path) -> bool:
        """CarlEgid's own path (the chat's scratch / scripts / logs, the data folder's caches and logs, made this turn)."""
        from engine.security.guards.user_files import carlegid_owned

        try:
            return carlegid_owned(path, services=self.services, workspace=self.workspace,
                                  conversation_id=self.conversation_id)
        except Exception:
            return False

    def lookup(self, assigned: Mapping[str, str | None] | None = None, cwd_shift: str | None = None) -> dict[str, str | None]:
        """The variables a command would expand: environment, then the guard's own, then the command line's."""
        table: dict[str, str | None] = {**os.environ, "PWD": None, "OLDPWD": None, **self.variables}
        if cwd_shift is None:
            table["PWD"] = str(self.cwd)
        table.update(assigned or {})
        return table

    def resolve(self, raw: str, base: Path | None = None) -> Path:
        text = os.path.expandvars(os.path.expanduser(raw))
        path = Path(text)
        if not path.is_absolute():
            path = (base or self.cwd) / path
        try:
            return path.resolve()
        except (OSError, RuntimeError):
            return Path(os.path.abspath(path))


@dataclass
class Finding:
    kind: str
    command: str
    title: str
    severity: str = SEVERITY_FULL
    lines: list[str] = field(default_factory=list)
    count: int | None = None
    size: int | None = None
    nothing_lost: bool = False
    # Every real path the action would delete (not shown: what a confirmation approves, deletion_net.Approved);
    # None = the deleted paths cannot be listed (git, rsync, unknown targets): a confirmation approves any delete
    targets: list[str] | None = None
    # Project files deleted without asking because git gives them back (reversible_deletes.py): approved and recorded
    # on the undo card before the command runs
    reversible: list[str] = field(default_factory=list)
    # For the model when the action is refused: why, and the permitted form when one exists (permitted=True: the
    # refusal does not say "do not retry in another form")
    hint: str = ""
    permitted: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "command": self.command, "title": self.title, **localization_fields(self.title),
                "severity": self.severity, "lines": self.lines[:PREVIEW_PATHS * 2], "count": self.count, "size": self.size}


@dataclass
class Assessment:
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if not f.nothing_lost]

    @property
    def requires_confirmation(self) -> bool:
        return bool(self.blocking)

    @property
    def severity(self) -> str:
        return SEVERITY_FULL if any(f.severity == SEVERITY_FULL for f in self.blocking) else SEVERITY_LIGHT

    def preview(self) -> dict[str, Any]:
        warning = msg(WARNING_FULL) if self.severity == SEVERITY_FULL else msg(WARNING_LIGHT)
        return {"severity": self.severity, "items": [f.as_dict() for f in self.blocking],
                "warning": warning, **localization_fields(warning, "warning_")}

    @property
    def reversible(self) -> list[str]:
        return list(dict.fromkeys(path for f in self.findings for path in f.reversible))

    def hint(self) -> tuple[str, bool]:
        """(why the blocking findings were not run without the confirmation, a permitted form exists)."""
        hints = [f for f in self.blocking if f.hint]
        return " ".join(dict.fromkeys(f.hint for f in hints)), any(f.permitted for f in hints)

    def describe(self) -> str:
        """Plain English for the model."""
        return "; ".join(f"{f.title} [{f.command[:120]}]" for f in self.blocking)


def human_size(size: int | None) -> str:
    if size is None:
        return "?"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _git(repo: Path, *args: str) -> tuple[int, str]:
    try:
        from engine.sandbox.git_safety import git_argv   # the repository's own config never runs programs
        completed = subprocess.run(git_argv(repo, *args), capture_output=True, text=True,
                                   timeout=GIT_TIMEOUT_S, env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                                               "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
        return completed.returncode, completed.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def git_toplevel(path: Path) -> Path | None:
    folder = path if path.is_dir() else path.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    code, out = _git(folder, "rev-parse", "--show-toplevel")
    return Path(out.strip()) if code == 0 and out.strip() else None


def _inside(path: Path, root: Path | None) -> bool:
    if root is None:
        return False
    try:
        return path == root.resolve() or path.is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


BUILD_DIR_NAMES = {"build", "dist", "target", "out", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
                   ".ruff_cache", ".tox", ".nox", ".next", ".nuxt", ".cache", "coverage", "htmlcov", ".parcel-cache",
                   ".gradle", "cmake-build-debug", "cmake-build-release", "_build", ".eggs", ".venv-build"}


def _is_build_output(path: Path, project: Path | None) -> bool:
    """Ignored, untracked output of a repository (or a typical build folder when there is no repository)."""
    repo = git_toplevel(path)
    if repo is not None and _inside(path, repo):
        relative = path.relative_to(repo.resolve())
        if not relative.parts or ".git" in relative.parts:
            return False
        code, _ = _git(repo, "check-ignore", "-q", "--", str(path) + ("/" if path.is_dir() else ""))
        if code != 0:
            return False
        _, tracked = _git(repo, "ls-files", "--", str(path))
        return not tracked.strip()
    return any(part in BUILD_DIR_NAMES or part.endswith(".egg-info") for part in
               (path.relative_to(project).parts if project and _inside(path, project) else path.parts[-1:]))


def _critical(path: Path, env: GuardEnv) -> bool:
    """The root, home, system folders, or a folder containing the project / working folder / home."""
    home = Path.home().resolve()
    system = {Path(p) for p in ("/", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/var", "/opt",
                                "/srv", "/root", "/home", "/sys", "/proc", "/dev", "/mnt", "/media", "/snap")}
    if path in system or path == home:
        return True
    for important in (home, env.project_root, env.workspace):
        if important is not None and _inside(important.resolve(), path):
            return True
    return False
