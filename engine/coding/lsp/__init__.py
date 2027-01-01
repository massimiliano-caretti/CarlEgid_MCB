"""
Language Server Protocol integration: precise code navigation and refactors for any language with a server.

Nothing is installed: servers are found on PATH and in the usual folders (servers.py); Settings > Programming shows
which ones are available for the languages of the open projects and how to install the missing ones. When no server
is available (or it fails / times out) callers fall back to jedi (Python) and then to text search.

PUBLIC API (stable; used by the code tools and by engine/coding/repo_index)
---------------------------------------------------------------------------
Coordinates are 1-based lines and 1-based CHARACTER columns; paths are absolute pathlib.Paths.

    from engine.coding.lsp import lsp_for, language_for_path, LspError

    client = await lsp_for(project_root, "python")          # LspClient | None (None: no server / failed / disabled)
    client = await lsp_for(project_root, language_for_path(file))
    client = await lsp_for(project_root, "go", start=False) # only an already running server (never starts one)

    await client.definition(path, line, col)                -> list[Location]
    await client.references(path, line, col, include_declaration=True) -> list[Location]
    await client.hover(path, line, col)                     -> str (type / signature / docs, plain or markdown)
    await client.document_symbols(path)                     -> list[SymbolInfo]   (flattened, .depth / .container)
    await client.workspace_symbols(query)                   -> list[SymbolInfo]
    await client.call_hierarchy(path, line, col, "incoming"|"outgoing") -> list[CallItem]
    await client.diagnostics(path, wait_s=3.0)              -> list[Diagnostic]
    await client.prepare_rename(path, line, col)            -> {"supported": False} | None (not renamable) |
                                                               {"supported": True, "placeholder", "range": Location|None}
    await client.rename(path, line, col, new_name)          -> raw LSP WorkspaceEdit (dict) | None
    await client.will_rename_files(old_path, new_path)      -> raw WorkspaceEdit | None (unsupported)
    await client.sync_file(path)                            -> lines (didOpen/didChange from disk; done automatically)
    await client.files_changed(paths, created=[], deleted=[])  after writing files yourself
    client.supports("references" | "rename" | "prepareRename" | "callHierarchy" | "diagnostic" | "willRenameFiles" ...)
    client.name, client.language, client.root, client.position_encoding

    Location(path, line, column, end_line, end_column)
    SymbolInfo(name, kind, path, line, column, end_line, container, detail, depth, selection_line, selection_column)
    Diagnostic(path, line, column, severity "error"|"warning"|"info"|"hint", message, code, source, end_line)
    CallItem(name, kind, path, line, column, detail, call_lines)
    every result has .to_dict()

    Every request may raise LspError (LspTimeout on timeout; the server crashed or answered an error): catch it and
    fall back. Requests time out after agent.lsp_request_timeout_s (default 15 s).

    language_for_path(path) -> "python" | "typescript" | "go" | "rust" | "c" | "java" | "csharp" | "php" | "ruby" |
                               "lua" | ... | None        (server language: typescript also covers JavaScript, c covers C++)
    detect_languages(root)  -> {language: file count}
    server_status([roots])  -> [{"language", "files", "available", "server", "path", "install": [...], "projects"}]
    get_manager(settings)   -> LspManager (configure(), status(), running(root, language), shutdown_all())
    await shutdown_all()    stops every server (engine shutdown)

Workspace edits (edits.py): plan_from_workspace_edit(edit, client.position_encoding, client.document_version) ->
EditPlan (.diff(root), .files()), apply_plan(plan, record_original=..., record_version=...) atomic across files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.coding.lsp.client import LspClient
from engine.coding.lsp.edits import EditPlan, EditPlanError, apply_plan, plan_from_texts, plan_from_workspace_edit
from engine.coding.lsp.manager import LspManager, get_manager
from engine.coding.lsp.protocol import CallItem, Diagnostic, Location, LspError, LspTimeout, SymbolInfo
from engine.coding.lsp.servers import (KNOWN_SERVERS, LANGUAGES, all_servers, detect_languages, find_server,
                                       language_for_path as _language_for_path, server_status as _server_status)


async def lsp_for(project_root: Path | str, language: str | None, *, start: bool = True,
                  settings: Any = None) -> LspClient | None:
    """Running client for (project, language): started lazily; None when unavailable. Never raises."""
    if not language or project_root is None:
        return None
    manager = get_manager(settings)
    try:
        return await manager.get(project_root, language, start=start)
    except Exception:                                           # a broken server never breaks the caller
        return None


def language_for_path(path: Path | str) -> str | None:
    return _language_for_path(path, get_manager().custom)


def server_status(roots: list[Path | str]) -> list[dict[str, Any]]:
    return _server_status(roots, get_manager().custom)


async def shutdown_all() -> None:
    await get_manager().shutdown_all()


__all__ = [
    "CallItem", "Diagnostic", "EditPlan", "EditPlanError", "KNOWN_SERVERS", "LANGUAGES", "Location", "LspClient",
    "LspError", "LspManager", "LspTimeout", "SymbolInfo", "all_servers", "apply_plan", "detect_languages", "find_server",
    "get_manager", "language_for_path", "lsp_for", "plan_from_texts", "plan_from_workspace_edit", "server_status",
    "shutdown_all",
]
