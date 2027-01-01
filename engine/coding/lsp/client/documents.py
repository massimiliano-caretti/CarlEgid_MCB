"""Documents of the language server client: synchronisation from disk, positions and locations."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path
from typing import Any

from engine.coding.lsp.protocol import (Location, LspError, from_lsp_position, lines_of, path_to_uri, to_lsp_position,
                                        uri_to_path)
from engine.coding.lsp.servers import language_id
from engine.coding.lsp.client.transport import MAX_RESULTS


class DocumentsMixin:
    """didOpen / didChange from disk, file events, and the conversion of positions and locations of LspClient."""

    # ------------------------------------------------------------------ documents
    def _uri(self, path: Path | str) -> str:
        return path_to_uri(Path(path))

    async def sync_file(self, path: Path | str) -> list[str]:
        """Sends the file's current disk content (didOpen the first time, didChange when it changed). Returns its lines."""
        path = Path(path).resolve()
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError as exc:
            raise LspError(f"cannot read {path}: {exc}") from exc
        uri = self._uri(path)
        known = self._documents.get(uri)
        if known is None:
            self._documents[uri] = (1, text)
            await self.notify("textDocument/didOpen", {"textDocument": {
                "uri": uri, "languageId": language_id(path), "version": 1, "text": text}})
            self._synced_at[uri] = time.monotonic()
        elif known[1] != text:
            version = known[0] + 1
            self._documents[uri] = (version, text)
            await self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": version},
                                                         "contentChanges": [{"text": text}]})
            self._synced_at[uri] = time.monotonic()
        return lines_of(text)

    def document_version(self, path: Path | str) -> int | None:
        known = self._documents.get(self._uri(path))
        return known[0] if known else None

    async def files_changed(self, paths: list[Path], created: list[Path] | None = None,
                            deleted: list[Path] | None = None) -> None:
        """Tells the server that files changed on disk (after a refactor): re-sync the open ones, watched-files event."""
        changes = [{"uri": self._uri(p), "type": 2} for p in paths]
        changes += [{"uri": self._uri(p), "type": 1} for p in created or []]
        changes += [{"uri": self._uri(p), "type": 3} for p in deleted or []]
        for path in deleted or []:
            uri = self._uri(path)
            if uri in self._documents:
                self._documents.pop(uri, None)
                with contextlib.suppress(LspError):
                    await self.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
        for path in paths:
            if self._uri(path) in self._documents and Path(path).is_file():
                with contextlib.suppress(LspError):
                    await self.sync_file(path)
        if changes:
            with contextlib.suppress(LspError):
                await self.notify("workspace/didChangeWatchedFiles", {"changes": changes})

    def _lines(self, path: Path, cache: dict[Path, list[str] | None]) -> list[str] | None:
        if path not in cache:
            known = self._documents.get(self._uri(path))
            if known is not None:
                cache[path] = lines_of(known[1])
            else:
                try:
                    cache[path] = lines_of(path.read_bytes().decode("utf-8", errors="replace"))
                except OSError:
                    cache[path] = None
        return cache[path]

    async def _position_params(self, path: Path | str, line: int, column: int) -> dict[str, Any]:
        lines = await self.sync_file(path)
        return {"textDocument": {"uri": self._uri(Path(path).resolve())},
                "position": to_lsp_position(lines, line, column, self.position_encoding)}

    def _location(self, uri: str, lsp_range: dict | None, cache: dict) -> Location:
        path = uri_to_path(uri)
        lsp_range = lsp_range or {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 0}}
        lines = self._lines(path, cache)
        line, column = from_lsp_position(lines, lsp_range.get("start") or {}, self.position_encoding)
        end_line, end_column = from_lsp_position(lines, lsp_range.get("end") or {}, self.position_encoding)
        return Location(path, line, column, end_line, end_column)

    def _locations(self, result: Any) -> list[Location]:
        if not result:
            return []
        items = result if isinstance(result, list) else [result]
        cache: dict[Path, list[str] | None] = {}
        locations = []
        for item in items[:MAX_RESULTS]:
            if not isinstance(item, dict):
                continue
            if "targetUri" in item:                               # LocationLink
                locations.append(self._location(item["targetUri"], item.get("targetSelectionRange") or item.get("targetRange"), cache))
            elif "uri" in item:
                locations.append(self._location(item["uri"], item.get("range"), cache))
        return locations
