"""
LSP documentSymbol as an OPTIONAL precise symbol source of the repository index (engine/coding/lsp).

Used only for files of the regex-extracted languages re-indexed after CarlEgid's own edits, and only when a language
server for the project is ALREADY running (never starts one): a full build never waits on a server. The LSP clients
live on the engine's event loop while the index works in worker threads, so the request is submitted to that loop
with a short timeout. Any failure (no package, no server, timeout) returns None and the regex symbols stay.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from engine.coding.repo_index.extractors import SIGNATURE_CHARS, SymbolFact, _doc_before

LSP_TIMEOUT_S = 3.0
KINDS = {"class": "class", "method": "method", "constructor": "method", "function": "function",
         "interface": "interface", "struct": "struct", "enum": "enum", "module": "module", "namespace": "module",
         "constant": "const"}

Provider = Callable[[Path, str, str], "list[SymbolFact] | None"]


def make_provider(loop: asyncio.AbstractEventLoop) -> Provider | None:
    try:
        from engine.coding import lsp  # noqa: F401  (optional package)
    except Exception:
        return None

    def provider(root: Path, relative: str, text: str) -> list[SymbolFact] | None:
        from engine.coding import lsp
        if loop.is_closed():
            return None
        try:
            if asyncio.get_running_loop() is loop:
                return None                                    # never block the loop that must answer
        except RuntimeError:
            pass
        path = Path(root) / relative

        async def fetch():
            client = await lsp.lsp_for(root, lsp.language_for_path(path), start=False)
            if client is None:
                return None
            return await client.document_symbols(path)

        future = asyncio.run_coroutine_threadsafe(fetch(), loop)
        try:
            infos = future.result(timeout=LSP_TIMEOUT_S)
        except Exception:
            future.cancel()
            return None
        if not infos:
            return None
        lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
        symbols: list[SymbolFact] = []
        for info in infos:
            kind = KINDS.get(str(getattr(info, "kind", "")))
            line = int(getattr(info, "selection_line", 0) or getattr(info, "line", 0) or 0)
            if not kind or not line:
                continue
            source = lines[line - 1].strip() if 0 < line <= len(lines) else ""
            name = str(info.name).split("(")[0].strip()
            symbols.append(SymbolFact(name, kind, int(getattr(info, "line", line) or line),
                                      int(getattr(info, "end_line", 0) or line), str(getattr(info, "container", "") or ""),
                                      (source.split("{")[0].strip() or str(getattr(info, "detail", "") or name))[:SIGNATURE_CHARS],
                                      _doc_before(lines, line - 1) if 0 < line <= len(lines) else "",
                                      not name.startswith("_")))
        return symbols or None

    return provider
