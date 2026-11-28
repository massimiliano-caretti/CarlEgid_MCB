"""
Restore points of a remote workspace: before the first change of a remote file in a turn, its original bytes (or
"did not exist") are kept locally in data/checkpoints/<chat>/remote/<number>/ (deleted with the chat). undo_changes
of a remote chat writes them back over SSH (engine/coding/remote/command_tools.py).

Bounded: remote_workspace.snapshot_points points per chat (the oldest go), and only files up to
remote_workspace.snapshot_file_bytes are changed by the edit tools at all, so every change they make can be undone.
A point remembers the workspace it was taken on: after a move to another host its points are listed but not restored.
"""

from __future__ import annotations

import json
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.service_views import PermissionsSandbox

MANIFEST = "manifest.json"


class RemoteSnapshots:
    def __init__(self, folder: Path, max_points: int = 30):
        self.folder = Path(folder)
        self.max_points = max(1, int(max_points))
        self._lock = threading.RLock()

    def _numbers(self) -> list[int]:
        return sorted(int(p.name) for p in self.folder.iterdir() if p.name.isdigit()) if self.folder.is_dir() else []

    def _manifest(self, number: int) -> dict[str, Any]:
        try:
            data = json.loads((self.folder / str(number) / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_manifest(self, number: int, manifest: dict[str, Any]) -> None:
        (self.folder / str(number) / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    # ------------------------------------------------------------------ saving

    def save(self, token: str, url: str, path: str, original: bytes | None, label: str = "") -> None:
        """Keeps the original of `path` in the point of this turn (`token`); a file already kept there stays."""
        with self._lock:
            numbers = self._numbers()
            number = numbers[-1] if numbers and self._manifest(numbers[-1]).get("token") == token else 0
            if not number:
                number = (numbers[-1] if numbers else 0) + 1
                (self.folder / str(number)).mkdir(parents=True, exist_ok=True)
                self._write_manifest(number, {"token": token, "url": url, "label": label[:120], "files": {},
                                              "created_at": datetime.now().isoformat(timespec="seconds")})
                for old in numbers[:max(0, len(numbers) + 1 - self.max_points)]:
                    shutil.rmtree(self.folder / str(old), ignore_errors=True)
            manifest = self._manifest(number)
            files = manifest.setdefault("files", {})
            if path in files:
                return
            blob = None
            if original is not None:
                blob = f"{len(files)}.bin"
                (self.folder / str(number) / blob).write_bytes(original)
            files[path] = blob
            self._write_manifest(number, manifest)

    # ------------------------------------------------------------------ listing and restoring

    def list(self) -> list[dict[str, Any]]:
        """The points, most recent first: id, created_at, label, url, files (remote paths)."""
        points = []
        for number in reversed(self._numbers()):
            manifest = self._manifest(number)
            points.append({"id": number, "created_at": manifest.get("created_at", ""), "label": manifest.get("label", ""),
                           "url": manifest.get("url", ""), "files": sorted(manifest.get("files") or {})})
        return points

    def plan(self, checkpoint_id: int) -> tuple[list[tuple[str, bytes | None]], set[str]]:
        """
        What going back to BEFORE point `checkpoint_id` writes: (path, original bytes | None = delete it), the earliest
        original of each file over that point and the later ones; and the workspaces (urls) those points belong to.
        """
        originals: dict[str, bytes | None] = {}
        urls: set[str] = set()
        for number in (n for n in self._numbers() if n >= checkpoint_id):
            manifest = self._manifest(number)
            urls.add(str(manifest.get("url", "")))
            for path, blob in (manifest.get("files") or {}).items():
                if path not in originals:
                    originals[path] = (self.folder / str(number) / blob).read_bytes() if blob else None
        return sorted(originals.items()), urls

    def drop_from(self, checkpoint_id: int) -> None:
        """Removes the points undone (that one and the later ones)."""
        with self._lock:
            for number in self._numbers():
                if number >= checkpoint_id:
                    shutil.rmtree(self.folder / str(number), ignore_errors=True)


def for_chat(services: PermissionsSandbox, conversation_id: str) -> RemoteSnapshots:
    """The chat's remote points (in its checkpoint folder, so they go with the chat)."""
    store = getattr(services, "checkpoints", None)
    settings = getattr(services.settings, "remote_workspace", None)
    base = store.chat_folder(conversation_id) if store is not None and hasattr(store, "chat_folder") \
        else Path(services.settings.paths.data_dir) / "checkpoints" / conversation_id
    return RemoteSnapshots(base / "remote", getattr(settings, "snapshot_points", 30))


def turn_token(services: PermissionsSandbox, conversation_id: str) -> str:
    """The token of the chat's current turn (CheckpointStore.begin); "direct" outside a turn."""
    store = getattr(services, "checkpoints", None)
    return (store.turn_token(conversation_id) if store is not None and hasattr(store, "turn_token") else "") or "direct"
