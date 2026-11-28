"""
A path the model wrote without its leading "/" (live 2026-11-06, qwen3.5:9b: write_file got
"home/<user>/<projects>/<repo>/data/workspace/<chat>/<project>/tests/__init__.py", which would have become a folder
"home" inside the open project).

  absolute(raw, context)   "home/<user>/...", "tmp/..." -> "/home/<user>/...", "/tmp/...": a relative path whose
                           first components are an existing absolute root of this computer, and never one the project
                           holds itself (a project with its own "tmp/" keeps its relative path)
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.tools.framework.base import ToolContext

ROOTS = ("home", "tmp", "Users", "mnt", "media", "srv", "opt", "var")


def absolute(raw: str, context: ToolContext | None = None) -> str:
    """The path with its lost leading "/" given back when its first components are a root of this computer."""
    text = (raw or "").strip()
    if not text or text.startswith(("/", "~", ".")) or os.name == "nt":
        return raw
    parts = text.replace("\\", "/").split("/")
    if parts[0] not in ROOTS or not Path("/", parts[0]).is_dir():
        return raw
    if parts[0] == "home" and (len(parts) < 2 or not Path("/home", parts[1]).is_dir()):
        return raw
    root = getattr(context, "code_root", None) if context is not None else None
    if root is not None and (Path(root) / parts[0]).exists():
        return raw                                       # the project has a folder of that name: a real relative path
    return "/" + text


__all__ = ["ROOTS", "absolute"]
