"""
The ledger of the chats a test script created (smoke_live, the comprehension evaluation): their ids on disk until
they are deleted, so a run cut short is swept by the next one, and the sweep deletes only these, never a chat of
the user that happens to have the same title or folder name. Moved out of smoke_live.py (which re-exports both).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class ChatLedger:
    """
    The chats a test script created, by id, kept on disk until they are deleted. The sweep of leftovers deletes
    only these: never a chat of the user that happens to have the same title or a similar folder name.
    path None: in memory only (a runner built by a test never touches the real ledger).
    """

    def __init__(self, path: Path | None = None):
        self.path = path
        self.memory: list[str] = []

    def ids(self) -> list[str]:
        if self.path is None:
            return list(self.memory)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [item for item in data if isinstance(item, str)] if isinstance(data, list) else []

    def _write(self, ids: list[str]) -> None:
        if self.path is None:
            self.memory = list(ids)
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps(ids), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:
            pass                                   # best effort: the run itself still deletes its chats

    def add(self, chat_id: str) -> None:
        ids = self.ids()
        if chat_id not in ids:
            self._write([*ids, chat_id])

    def forget(self, chat_ids: set[str]) -> None:
        if chat_ids:
            self._write([item for item in self.ids() if item not in chat_ids])


def sweep_ledger(transport: Any, ledger: ChatLedger) -> int:
    """Deletes the chats of the ledger that still exist; returns how many were deleted."""
    removed, gone = 0, set()
    for chat_id in ledger.ids():
        code, _ = transport.call("DELETE", f"/api/conversations/{chat_id}")
        removed += code == 200
        if code in (200, 404):
            gone.add(chat_id)
    ledger.forget(gone)
    return removed
