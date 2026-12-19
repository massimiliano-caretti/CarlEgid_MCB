"""
The scratch copy a play-test runs on: the original project is never started, changed or written.

    find_godot(configured) -> path | ""      the Godot 4 program (settings, the PATH, ~/.local/bin)
    godot_version(godot) -> "4.8.stable..."  its --version line ("" when it does not answer)
    project_size(project) -> bytes           what a copy would take (symbolic links not followed)
    prepare(project, folder, whitelist)      the copy: the files, the bridge add-on (ours replaces any other copy),
                                             the autoload FIRST in project.godot, stdout flushed on print, and the
                                             owner's declaration when the game has none
    physics_fps(project_godot) -> int        the game's physics ticks per second (the runner's --fixed-fps)
    needs_import(copy) -> bool               assets present but never imported (a first import pass is needed)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from engine.integrations.games.whitelist import FILE as WHITELIST_FILE

ADDON = Path(__file__).resolve().parent / "godot_addon" / "carlegid_bridge"
AUTOLOAD_LINE = 'CarlEgidBridge="*res://addons/carlegid_bridge/bridge.gd"'
SKIPPED = {".git", ".hg", ".svn", "__pycache__", ".import_cache"}
VERSION_TIMEOUT_S = 15


# --------------------------------------------------------------------------------------------------------------- #
# The Godot program
# --------------------------------------------------------------------------------------------------------------- #

def find_godot(configured: str = "") -> str:
    """The Godot program: the configured one, else `godot` / `godot4` on the PATH or in ~/.local/bin."""
    if configured:
        path = os.path.expanduser(configured)
        return path if os.path.isfile(path) and os.access(path, os.X_OK) else ""
    for name in ("godot", "godot4"):
        found = shutil.which(name) or shutil.which(name, path=os.path.expanduser("~/.local/bin"))
        if found:
            return found
    return ""


def godot_version(godot: str) -> str:
    try:
        done = subprocess.run([godot, "--headless", "--version"], capture_output=True, text=True,
                              timeout=VERSION_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


# --------------------------------------------------------------------------------------------------------------- #
# The copy
# --------------------------------------------------------------------------------------------------------------- #

def _ignored(folder: str, names: list[str]) -> set[str]:
    """Version-control folders and every symbolic link (a link may point anywhere: never followed, never copied)."""
    return {name for name in names if name in SKIPPED or os.path.islink(os.path.join(folder, name))}


def project_size(project: Path) -> int:
    total = 0
    for root, folders, files in os.walk(project):
        folders[:] = [name for name in folders if name not in SKIPPED and not os.path.islink(os.path.join(root, name))]
        for name in files:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                total += os.path.getsize(path)
    return total


def patch_project_godot(text: str) -> str:
    """project.godot with the bridge as the first autoload and stdout flushed on every print (the bridge's answers)."""
    lines = [line for line in text.splitlines() if not line.strip().startswith("CarlEgidBridge=")]
    lines = [line for line in lines if not line.strip().startswith("run/flush_stdout_on_print")]

    def insert_after(section: str, entry: str) -> None:
        if section in (line.strip() for line in lines):
            at = next(i for i, line in enumerate(lines) if line.strip() == section)
            lines.insert(at + 1, entry)
        else:
            lines.extend(["", section, "", entry])

    insert_after("[autoload]", AUTOLOAD_LINE)
    insert_after("[application]", "run/flush_stdout_on_print=true")
    return "\n".join(lines) + "\n"


def prepare(project: Path, folder: Path, declaration: dict | None = None) -> Path:
    """The scratch copy of `project` in `folder` (which must not exist yet), ready for the bridge."""
    project, folder = Path(project), Path(folder)
    if not (project / "project.godot").is_file():
        raise ValueError(f"{project} is not a Godot project (no project.godot)")
    shutil.copytree(project, folder, ignore=_ignored, symlinks=False)
    addons = folder / "addons"
    addons.mkdir(exist_ok=True)
    shutil.rmtree(addons / ADDON.name, ignore_errors=True)
    shutil.copytree(ADDON, addons / ADDON.name)
    settings = folder / "project.godot"
    settings.write_text(patch_project_godot(settings.read_text(encoding="utf-8")), encoding="utf-8")
    if declaration is not None:
        (folder / WHITELIST_FILE).write_text(json.dumps(declaration, indent=1), encoding="utf-8")
    return folder


def physics_fps(project_godot: str) -> int:
    for line in project_godot.splitlines():
        if line.strip().startswith("common/physics_ticks_per_second="):
            try:
                return max(1, min(1000, int(line.split("=", 1)[1].strip())))
            except ValueError:
                break
    return 60


def needs_import(copy: Path) -> bool:
    """True when the copy has imported assets (*.import files) but no import cache (.godot/imported)."""
    if (copy / ".godot" / "imported").is_dir():
        return False
    return any(path.suffix == ".import" for path in copy.rglob("*.import"))
