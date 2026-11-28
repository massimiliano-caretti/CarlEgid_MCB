"""
Where a temporary chat keeps what it makes while it lives: <data>/TEMPORARY_CHAT/<chat id>/ and nothing else.

    files/        uploads and generated files registered to the chat (FileStore)
    workspace/    the chat's working folder (scripts, outputs, downloads, logs of its runs)
    checkpoints/  the restore points of its edits
    prompt_state/ its stable prompt and window decisions
    tmp/          the process's and its programs' temporary files while one of its turns runs
    .carlegid/    CarlEgid's own record of what it made outside this folder (manifest.py): its turn cannot write it

The whole TEMPORARY_CHAT folder holds nothing else: emptying it by hand (with CarlEgid stopped, or with no temporary
chat open) loses nothing but the temporary chats themselves.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from engine.core.ids import safe_child

FOLDER_NAME = "TEMPORARY_CHAT"


def container(data_dir: Path | str) -> Path:
    """The folder of every temporary chat (created on first use)."""
    return Path(data_dir) / FOLDER_NAME


@dataclass(frozen=True)
class Layout:
    """The folders of one temporary chat; each is created when it is asked for."""

    root: Path
    conversation_id: str

    def _part(self, name: str) -> Path:
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    @property
    def files_dir(self) -> Path:
        return self._part("files")

    @property
    def workspace_dir(self) -> Path:
        return self._part("workspace")

    @property
    def checkpoints_dir(self) -> Path:
        return self._part("checkpoints")

    @property
    def prompt_state_dir(self) -> Path:
        return self._part("prompt_state")

    @property
    def tmp_dir(self) -> Path:
        return self._part("tmp")


def of(data_dir: Path | str, conversation_id: str) -> Layout:
    """The layout of one chat (the id is checked: never a path outside the container)."""
    return Layout(safe_child(container(data_dir), conversation_id), conversation_id)
