"""
What keeps a chat's prompt the same across an engine restart: its stable-prompt snapshot and its window decisions.

Both lived in memory only, so every restart rebuilt the system prompt from the live memory index, summary and
complex-task flag and planned the window from scratch: of 106 pairs of traced turns (10-25 to 10-31), 48 had a
restart in between. Ollama outlives CarlEgid, so its cached prompt was still there and the new request did not match.

    <data>/prompt_state/<chat digest>/<model digest>.snapshot.json     prompt_snapshot.Snapshot
    <data>/prompt_state/<chat digest>/<model digest>.window.json       context_builder.WindowState

The texts are the chat's own (summary, memory index), so deleting a chat deletes its folder (forget). Reading or
writing never breaks a turn: without these files the chat simply takes a new snapshot, as a new chat does.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from dataclasses import asdict, fields
from pathlib import Path

from engine.llm.context.context_builder.window import WindowState

logger = logging.getLogger(__name__)

MAX_CHATS = 256
WINDOW_SETS = ("superseded", "expired_notes", "newly_expired")     # WindowState fields JSON has no form for


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def _folder(data_dir: Path | str, conversation_id: str) -> Path:
    from engine.storage.temporary_chat import layout_of
    temporary = layout_of(conversation_id)                 # a temporary chat's: inside its TEMPORARY_CHAT folder
    return temporary.prompt_state_dir if temporary is not None else Path(data_dir) / "prompt_state" / _digest(conversation_id)


def forget(data_dir: Path | str, conversation_id: str) -> None:
    """The chat was deleted: nothing of it stays here."""
    shutil.rmtree(_folder(data_dir, conversation_id), ignore_errors=True)


class PromptStateStore:
    def __init__(self, data_dir: Path | str):
        self._data_dir = Path(data_dir)

    def _path(self, conversation_id: str, model: str, kind: str) -> Path:
        return _folder(self._data_dir, conversation_id) / f"{_digest(model)}.{kind}.json"

    def _read(self, path: Path) -> dict | None:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, path: Path, value: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            spare = path.with_suffix(f".{os.getpid()}.tmp")
            spare.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            os.replace(spare, path)
        except (OSError, TypeError, ValueError) as exc:     # never breaks a turn: the state is only a saving
            logger.warning("Prompt state not saved: %s", exc)

    def _prune(self) -> None:
        try:
            chats = list((self._data_dir / "prompt_state").iterdir())
            if len(chats) > MAX_CHATS:
                for folder in sorted(chats, key=lambda p: p.stat().st_mtime)[:len(chats) - MAX_CHATS]:
                    shutil.rmtree(folder, ignore_errors=True)
        except OSError as exc:
            logger.debug("Prompt state not pruned: %s", exc)

    def load_snapshot(self, key: tuple) -> dict | None:
        return self._read(self._path(*key, "snapshot"))

    def save_snapshot(self, key: tuple, value: dict) -> None:
        self._write(self._path(*key, "snapshot"), value)
        self._prune()

    def load_window(self, conversation_id: str, model: str) -> WindowState | None:
        """The window decisions saved at the end of the chat's last turn with this model."""
        saved = self._read(self._path(conversation_id, model, "window"))
        if saved is None:
            return None
        known = {item.name for item in fields(WindowState)}
        state = WindowState(**{name: value for name, value in saved.items() if name in known})
        for name in WINDOW_SETS:
            setattr(state, name, set(getattr(state, name)))
        state.last_request_at = 0.0              # a monotonic time of the process that wrote it
        return state

    def save_window(self, conversation_id: str, model: str, state: WindowState) -> None:
        started = time.monotonic()
        self._write(self._path(conversation_id, model, "window"),
                    {**asdict(state), **{name: sorted(getattr(state, name)) for name in WINDOW_SETS}})
        logger.debug("Window of %s saved in %.1f ms", conversation_id, 1000 * (time.monotonic() - started))

    def load_prefix(self, conversation_id: str, key: str) -> dict | None:
        """The digests of the chat's last request for `key` (agent label and model), saved at the end of its turn
        (engine/agents/runs/prefix_memory.py)."""
        return self._read(self._path(conversation_id, key, "prefix"))

    def save_prefix(self, conversation_id: str, key: str, value: dict) -> None:
        self._write(self._path(conversation_id, key, "prefix"), value)

    def load_tools(self, conversation_id: str) -> dict | None:
        """The chat's tool list as it was before a restart (engine/agents/tool_choice/tool_list_state.py)."""
        return self._read(_folder(self._data_dir, conversation_id) / "tools.json")

    def save_tools(self, conversation_id: str, value: dict) -> None:
        self._write(_folder(self._data_dir, conversation_id) / "tools.json", value)
