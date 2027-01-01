"""What a language server can answer: its initialize capabilities plus the methods it registered dynamically."""

from __future__ import annotations

from typing import Any

PROVIDERS = {"definition": "definitionProvider", "references": "referencesProvider", "hover": "hoverProvider",
             "documentSymbol": "documentSymbolProvider", "workspaceSymbol": "workspaceSymbolProvider",
             "rename": "renameProvider", "callHierarchy": "callHierarchyProvider",
             "implementation": "implementationProvider"}


def supports(caps: dict[str, Any], registered: set[str], feature: str) -> bool:
    """definition, references, hover, documentSymbol, workspaceSymbol, rename, prepareRename, callHierarchy,
    diagnostic (pull, also when registered dynamically: basedpyright), willRenameFiles, implementation."""
    if feature == "prepareRename":
        provider = caps.get("renameProvider")
        return isinstance(provider, dict) and bool(provider.get("prepareProvider"))
    if feature == "willRenameFiles":
        return bool(((caps.get("workspace") or {}).get("fileOperations") or {}).get("willRename"))
    if feature == "diagnostic":
        return bool(caps.get("diagnosticProvider")) or "textDocument/diagnostic" in registered
    return bool(caps.get(PROVIDERS.get(feature, feature)))


__all__ = ["PROVIDERS", "supports"]
