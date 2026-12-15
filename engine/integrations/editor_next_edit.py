"""
Jump to the next edit in the editor (POST /api/editor/next-edit, VS Code carlegid.completion.nextEdit, off by default).

After a public signature changes in the open file, the callers left behind are the next places to update. The work
is the signature watch's (engine/coding/assist/signature_watch/), the same analysis the coding agent gets after its
own edits; nothing else is parsed here:

  baseline   the text the signature is compared with: the one the editor sends, else the file of the last commit
             (git HEAD, so a save, an auto-save or a restart of the editor keep the change in view), else the file
             on disk (a folder without git: the change shows until the file is saved)
  changes    changed_signatures(path, baseline, text): incompatible changes only (removed, new required parameter,
             renamed / reordered parameters...)
  targets    the open file itself checked against its UNSAVED text first (scan_file), then the other source files of
             the project from disk (call_sites, bounded in files, bytes and seconds; test files skipped). Certain sites
             (resolved to the changed symbol, mismatch certain) come before the possible ones (same name, unresolved)

Deterministic, read-only, never raises for a file it cannot read (no targets). Owner only (the route requires the
owner): the files are the owner's, on the owner's own machine.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path

from engine.coding.assist.signature_watch import call_sites, changed_signatures, language_of, scan_file

logger = logging.getLogger(__name__)

MAX_CHANGES = 3                   # changed signatures followed per request (each scan is bounded by SCAN_BUDGET_S)
GIT_TIMEOUT_S = 3.0


class NextEditError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def committed_text(path: Path) -> str | None:
    """The file as in the last commit (None: not a git folder, a file never committed, git missing or slow)."""
    from engine.sandbox.git_safety import git_argv

    folder = path.parent
    try:
        # HEAD:./name is relative to the working directory: no need to know the top of the repository
        done = subprocess.run(git_argv(folder, "show", f"HEAD:./{path.name}", cwd_option=False), cwd=str(folder),
                              capture_output=True, timeout=GIT_TIMEOUT_S, env=_git_env())
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", errors="replace")


def _git_env() -> dict:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def baseline_of(path: Path, before: str | None) -> tuple[str | None, str]:
    """(text the signatures are compared with, where it comes from: editor | commit | disk | none)."""
    if before is not None:
        return before, "editor"
    committed = committed_text(path)
    if committed is not None:
        return committed, "commit"
    try:
        return path.read_text(encoding="utf-8", errors="replace"), "disk"
    except OSError:
        return None, "none"


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def next_edit_targets(root: str, path: str, text: str, before: str | None = None, limit: int = 20) -> dict:
    """
    {changes: [{symbol, line, description}], targets: [{path, rel, line, text, certain, symbol}], baseline,
    elapsed_ms}. Raises NextEditError for a folder or a file outside it; everything else gives empty lists.
    """
    started = time.monotonic()
    project = Path(root).expanduser().resolve() if root else None
    if project is None or not project.is_dir():
        raise NextEditError("Project folder not found", 404)
    file = Path(path).expanduser()
    file = (file if file.is_absolute() else project / file).resolve()
    if not file.is_relative_to(project):
        raise NextEditError("The file is not in the project folder", 400)
    result: dict = {"changes": [], "targets": [], "baseline": "none", "elapsed_ms": 0}
    if not language_of(file):
        return _done(result, started)
    baseline, source = baseline_of(file, before)
    result["baseline"] = source
    changes = changed_signatures(file, baseline, text) if baseline is not None else []
    rel = _relative(file, project)
    certain: list[dict] = []
    possible: list[dict] = []
    for change in changes[:MAX_CHANGES]:
        signature = change.new or change.old
        result["changes"].append({"symbol": change.name, "line": signature.line, "description": change.describe()})
        try:
            # the open file from its unsaved text, then the rest of the project from disk
            sites = scan_file(file, text, change, rel, project)
            sites += call_sites(project, change, exclude={file}, limit=max(1, limit - len(sites)))
        except Exception as exc:                      # a help: never an error per keystroke
            logger.info("Next-edit call sites of %s not found: %s", change.name, exc)
            continue
        for site in sites:
            row = {"path": str(site.path.resolve()), "rel": site.rel or _relative(site.path.resolve(), project),
                   "line": site.line, "text": site.text, "certain": site.certain, "symbol": change.name}
            (certain if site.certain else possible).append(row)
    seen: set[tuple[str, int]] = set()
    for row in certain + possible:
        key = (row["path"], row["line"])
        if key not in seen and len(result["targets"]) < limit:
            seen.add(key)
            result["targets"].append(row)
    return _done(result, started)


def _done(result: dict, started: float) -> dict:
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result
