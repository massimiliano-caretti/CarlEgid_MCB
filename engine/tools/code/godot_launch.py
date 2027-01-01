"""
A Godot command that would never end, answered before it runs (run_shell).

Godot opens its project manager in a folder without a project.godot, the editor with -e, and otherwise runs the game
until its window is closed. None of them ends by itself, and --headless only hides the window (trial 2026-12-31: a turn
lost 9 minutes 42 seconds to one such command). The general guard (engine/sandbox/core/idle.py) would stop the first two after 90
seconds, and a running game not at all; here the model reads at once which option is missing.

    refusal(command, cwd)     "" = run it
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from engine.tools.code.server_launch import BACKGROUND, COMMAND_START

GODOT = re.compile(COMMAND_START + r"(?P<line>godot(?:4|3)?(?=\s|$)[^;&|\n]*)", re.IGNORECASE)
# With one of these Godot does its job and ends (a script run with -s ends when it calls quit(): the user's business)
ENDS = ("--version", "--help", "-h", "--quit", "--quit-after", "--check-only", "--script", "-s", "--import", "--export",
        "--build-solutions", "--convert", "--validate", "--doctool", "--dump", "--write-movie", "--test", "--benchmark")
CD = re.compile(r"(?:^|[;&]\s*)cd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)")
NO_PROJECT = ("Not run: there is no project.godot in {folder}, so Godot would open its project manager and wait for ever. "
              "Write project.godot first (config_version=5, [application], run/main_scene=\"res://main.tscn\"), then the "
              "scene and its script. To know the version: godot --version.")
NEVER_ENDS = ("Not run: this line starts {what}, which runs until someone closes it. To check the project: godot --headless "
              "--path {folder} --quit-after 120. To check one script: godot --headless --path {folder} --check-only "
              "--script res://<file>.gd. To leave it open for the user: tell them the command, or use shell_session.")


def _folder(words: list[str], before: str, cwd: Path) -> Path | None:
    """The project's folder of the call; None = the line hides it (a variable, a pattern)."""
    named = [entry.strip("\"'") for entry in CD.findall(before)]
    for index, word in enumerate(words):
        if word == "--path" and index + 1 < len(words):
            named.append(words[index + 1])
        elif word.startswith("--path="):
            named.append(word.split("=", 1)[1])
    if any(re.search(r"[$`*?]", name) for name in named):
        return None
    folder = cwd
    for name in named:
        folder = folder / Path(name).expanduser()
    return folder


def refusal(command: str, cwd: Path | None) -> str:
    """Why this line is not run, "" when it may be."""
    if "godot" not in (command or "").lower() or cwd is None or BACKGROUND.search(command):
        return ""
    for found in GODOT.finditer(command):
        try:
            words = shlex.split(found.group("line"))[1:]
        except ValueError:
            continue
        if any(word.startswith(ENDS) if word.startswith("--") else word in ENDS for word in words):
            continue
        folder = _folder(words, command[:found.start("line")], Path(cwd))
        if folder is None:
            continue
        # project.godot named in the line: it is the file to open, or an earlier part of the line writes it
        if "project.godot" not in command and not (folder / "project.godot").is_file():
            return NO_PROJECT.format(folder=folder)
        what = "the Godot editor" if {"-e", "--editor", "-p", "--project-manager"} & set(words) else "the game"
        return NEVER_ENDS.format(what=what, folder=shlex.quote(str(folder)))
    return ""


__all__ = ["refusal"]
