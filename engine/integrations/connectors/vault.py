"""
The Obsidian connector: the Markdown notes of a vault folder on this computer (no network, no Obsidian process).

An Obsidian vault is a folder of .md files (https://help.obsidian.md: "Obsidian stores your notes as Markdown-formatted
plain text files in a vault"); links are [[note name]] or [[note name|alias]]. Every path the model gives stays inside
the vault (resolved, symbolic links followed, then checked), the .obsidian settings folder and the trash are skipped,
a note read is cut at MAX_NOTE_CHARS, and a write (only with `writes: true`, confirmed) never replaces an existing
note unless asked (`overwrite`).
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

from engine.integrations.connectors.config import ServiceConfig
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec, Operation

SKIPPED = {".obsidian", ".trash", ".git"}
MAX_NOTE_CHARS = 40_000
MAX_SCAN = 20_000                     # notes read by a search at most
LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


class VaultRunner:
    def __init__(self, spec: ConnectorSpec, config: ServiceConfig):
        self.spec = spec
        self.config = config

    def root(self) -> Path:
        raw = str(self.config.options.get("vault") or self.config.url or "").strip()
        if not raw:
            raise ConnectorError("Obsidian: no vault folder configured (options.vault)", kind="invalid_input")
        root = Path(raw).expanduser().resolve()
        if not root.is_dir():
            raise ConnectorError("Obsidian: the vault folder does not exist", kind="invalid_input")
        return root

    def inside(self, root: Path, relative: str, must_exist: bool = True) -> Path:
        target = (root / str(relative or "").lstrip("/")).resolve()
        if target != root and root not in target.parents:
            raise ConnectorError("Obsidian: the path leaves the vault", kind="invalid_input")
        if SKIPPED & set(target.relative_to(root).parts):
            raise ConnectorError("Obsidian: that folder is not part of the notes", kind="invalid_input")
        if must_exist and not target.exists():
            raise ConnectorError(f"Obsidian: not found: {relative}", kind="invalid_input")
        return target

    def notes(self, root: Path, folder: Path | None = None):
        for directory, folders, files in os.walk(folder or root):
            folders[:] = sorted(name for name in folders if name not in SKIPPED)
            for name in sorted(files):
                if name.endswith(".md"):
                    yield Path(directory) / name

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        return await asyncio.to_thread(self._run, operation.name, arguments)

    def _run(self, name: str, arguments: dict[str, Any]) -> Any:
        root = self.root()
        limit = max(1, min(int(arguments.get("limit") or 100), 500))
        if name == "notes":
            folder = self.inside(root, arguments["folder"]) if arguments.get("folder") else None
            found = []
            for path in self.notes(root, folder):
                found.append(str(path.relative_to(root)))
                if len(found) > limit:
                    break
            return {"notes": found[:limit], "truncated": len(found) > limit}
        if name == "read":
            path = self.inside(root, arguments.get("path", ""))
            if not path.is_file():
                raise ConnectorError("Obsidian: not a note", kind="invalid_input")
            content = path.read_text(encoding="utf-8", errors="replace")
            cut = len(content) > MAX_NOTE_CHARS
            return {"path": str(path.relative_to(root)), "content": content[:MAX_NOTE_CHARS], "cut": cut}
        if name in ("search", "backlinks"):
            return self._search(root, name, arguments, limit)
        if name == "write":
            return self._write(root, arguments)
        raise ConnectorError(f"Obsidian: unknown operation {name}", kind="invalid_input")

    def _search(self, root: Path, name: str, arguments: dict[str, Any], limit: int) -> dict[str, Any]:
        wanted = str(arguments.get("text") or arguments.get("name") or "").strip()
        if not wanted:
            raise ConnectorError("Obsidian: nothing to find", kind="invalid_input")
        target = wanted.lower().removesuffix(".md")
        matches: list[dict[str, Any]] = []
        for index, path in enumerate(self.notes(root)):
            if index >= MAX_SCAN or len(matches) >= limit:
                break
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if name == "backlinks":
                if any(link.strip().lower().rsplit("/", 1)[-1] == target.rsplit("/", 1)[-1]
                       for link in LINK.findall(content)):
                    matches.append({"path": str(path.relative_to(root))})
                continue
            lines = [line.strip()[:200] for line in content.splitlines() if target in line.lower()]
            if lines or target in path.stem.lower():
                matches.append({"path": str(path.relative_to(root)), "lines": lines[:3]})
        return {"matches": matches, "limited": len(matches) >= limit}

    def _write(self, root: Path, arguments: dict[str, Any]) -> dict[str, Any]:
        relative = str(arguments.get("path") or "")
        if not relative.endswith(".md"):
            relative += ".md"
        path = self.inside(root, relative, must_exist=False)
        if path.exists() and not arguments.get("overwrite"):
            raise ConnectorError("Obsidian: the note exists (overwrite: true replaces it)", kind="invalid_input")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(arguments.get("content") or ""), encoding="utf-8")
        return {"written": str(path.relative_to(root))}
