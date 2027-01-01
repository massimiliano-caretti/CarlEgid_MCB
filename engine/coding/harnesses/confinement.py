"""
Where a delegated harness may work: only inside the chat's open project (or its /add-dir folders) or the chat's own
working folder; never the owner's home itself or a folder above it, never CarlEgid's own tree unless that tree is
the open project. A pure check of paths: it returns the folder, or why the call is refused.
"""

from __future__ import annotations

import os
from pathlib import Path

CARLEGID_ROOT = Path(__file__).resolve().parents[3]


def _real(path: Path) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(path))))


def _inside(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _overlaps(a: Path, b: Path) -> bool:
    return _inside(a, b) or _inside(b, a)


def confine(requested: str | None, *, project_root: Path | None, extra_roots: tuple[Path, ...] = (),
            chat_workspace: Path, home: Path | None = None, carlegid_root: Path = CARLEGID_ROOT) -> tuple[Path | None, str]:
    """(the folder the harness runs in, "") or (None, the reason it may not run there)."""
    base = project_root or chat_workspace
    text = (requested or "").strip()
    raw = Path(os.path.expanduser(text)) if text else base
    target = _real(raw if raw.is_absolute() else base / raw)
    if not target.is_dir():
        return None, f"folder does not exist: {target}"
    chat = _real(chat_workspace)
    if _inside(target, chat):
        return target, ""                                  # the chat's own working folder: always CarlEgid's to use
    roots = [_real(root) for root in (project_root, *extra_roots) if root is not None]
    if not any(_inside(target, root) for root in roots):
        return None, f"{target} is outside the chat's open project and working folder"
    home_dir = _real(home or Path.home())
    if _inside(home_dir, target):
        return None, f"{target} is the home folder or above it: open a project folder instead"
    own = _real(carlegid_root)
    if _overlaps(target, own) and not any(_inside(root, own) for root in roots if _inside(target, root)):
        return None, f"{target} is part of CarlEgid's own tree, which is not the open project"
    return target, ""
